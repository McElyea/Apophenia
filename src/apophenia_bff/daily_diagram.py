from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
import xml.sax.saxutils as saxutils

import httpx

from .config import ApopheniaConfig
from .diagram import sanitize_svg
from .host_runtime_client import HostRuntimeClient
from .limits import MAX_DOMAIN, MAX_SUMMARY, trunc

MAX_CLAIM = 200
MAX_EXCERPT = 200
MAX_LABEL = 50
MAX_PAGE_KEY = 500
MAX_RATIONALE = 1000
MAX_SOURCE_LABEL = 80
MAX_TITLE = 200
MAX_CONTENT_HASH = 64
DIAGRAM_RENDERER = "network-v3"


@dataclass(frozen=True, slots=True)
class DiagramResult:
    date: str
    reason: str
    diagram_produced: bool
    svg_path: str = ""
    evidence_path: str = ""


class DailyDiagramService:
    def __init__(self, *, runtime: HostRuntimeClient, config: ApopheniaConfig) -> None:
        self.runtime = runtime
        self.config = config
        self.diagram_dir = config.output.diagram_dir

    async def generate_today(self) -> DiagramResult:
        today = datetime.now().date().isoformat()
        session_id = f"apophenia.{today}"
        query = await self.runtime.memory_query(scope="episodic_memory", session_id=session_id, query="", limit=200)
        observations = _collapse_observations(_records_to_observations(query.get("records") or []))
        if not observations:
            return await self._write_evidence(today, "no_observations", False, observations=[])
        if len(observations) < 3:
            return await self._render_observation_digest(today, observations)
        selected = _select_observations(observations)
        if not _has_observation_diversity(selected):
            label = _cluster_label(selected)
            svg = render_cluster_svg(selected, label)
            sanitized = sanitize_svg(svg)
            if sanitized is None:
                return await self._write_evidence(today, "sanitizer_error", False, observations=selected)
            await asyncio.to_thread(self.diagram_dir.mkdir, parents=True, exist_ok=True)
            svg_path = self.diagram_dir / f"{today}.svg"
            await asyncio.to_thread(svg_path.write_text, sanitized, encoding="utf-8")
            latest_path = self.diagram_dir / "latest.json"
            await asyncio.to_thread(latest_path.write_text, json.dumps({"date": today, "file": f"{today}.svg"}), encoding="utf-8")
            result = await self._write_evidence(today, "single_topic_cluster", True, observations=selected, connection_label=label)
            return DiagramResult(today, result.reason, True, str(svg_path), result.evidence_path)
        try:
            proposal = await self._connection_proposal(selected)
        except ValueError:
            return await self._write_evidence(today, "rejected", False, observations=selected)
        support_atoms = _support_atoms(proposal)
        failures = _atom_failures(support_atoms, selected)
        if failures:
            return await self._write_evidence(
                today,
                "deterministic_fail",
                False,
                observations=selected,
                connection_label=proposal.get("label"),
                rationale=proposal.get("rationale"),
                support_atoms=support_atoms,
                atom_check_failures=failures,
            )
        verifier_result = await self._verify_connection(selected, proposal)
        if verifier_result != "supported":
            return await self._write_evidence(
                today,
                verifier_result,
                False,
                observations=selected,
                connection_label=proposal.get("label"),
                rationale=proposal.get("rationale"),
                support_atoms=support_atoms,
                verifier_result=verifier_result,
            )
        svg = render_constellation_svg(selected, str(proposal.get("label") or "Connection"))
        sanitized = sanitize_svg(svg)
        if sanitized is None:
            return await self._write_evidence(today, "sanitizer_error", False, observations=selected)
        await asyncio.to_thread(self.diagram_dir.mkdir, parents=True, exist_ok=True)
        svg_path = self.diagram_dir / f"{today}.svg"
        await asyncio.to_thread(svg_path.write_text, sanitized, encoding="utf-8")
        latest_path = self.diagram_dir / "latest.json"
        await asyncio.to_thread(latest_path.write_text, json.dumps({"date": today, "file": f"{today}.svg"}), encoding="utf-8")
        result = await self._write_evidence(
            today,
            "supported",
            True,
            observations=selected,
            connection_label=proposal.get("label"),
            rationale=proposal.get("rationale"),
            support_atoms=support_atoms,
            verifier_result=verifier_result,
        )
        return DiagramResult(today, result.reason, True, str(svg_path), result.evidence_path)

    async def _render_observation_digest(self, today: str, observations: list[dict[str, Any]]) -> DiagramResult:
        label = _cluster_label(observations)
        eyebrow = "SINGLE SOURCE" if len(observations) == 1 else "LIMITED SOURCES"
        svg = render_cluster_svg(observations, label, eyebrow=eyebrow)
        sanitized = sanitize_svg(svg)
        if sanitized is None:
            return await self._write_evidence(today, "sanitizer_error", False, observations=observations)
        await asyncio.to_thread(self.diagram_dir.mkdir, parents=True, exist_ok=True)
        svg_path = self.diagram_dir / f"{today}.svg"
        await asyncio.to_thread(svg_path.write_text, sanitized, encoding="utf-8")
        latest_path = self.diagram_dir / "latest.json"
        await asyncio.to_thread(latest_path.write_text, json.dumps({"date": today, "file": f"{today}.svg"}), encoding="utf-8")
        result = await self._write_evidence(today, "source_digest", True, observations=observations, connection_label=label)
        return DiagramResult(today, result.reason, True, str(svg_path), result.evidence_path)

    async def _connection_proposal(self, observations: list[dict[str, Any]]) -> dict[str, Any]:
        result = await self.runtime.llm_generate(
            system_prompt=(
                "Find one genuine connection among exactly three observations. Return strict JSON with "
                "label, rationale, and support_atoms. Each support atom must include claim and excerpt. "
                "Each excerpt must be copied exactly from one observation summary."
            ),
            user_message=json.dumps({"observations": observations}, ensure_ascii=False),
            max_tokens=700,
            temperature=0.2,
            provider=self.config.llm.provider,
            model=self.config.llm.model,
        )
        return _json_object(str(result.get("text") or ""))

    async def _verify_connection(self, observations: list[dict[str, Any]], proposal: dict[str, Any]) -> str:
        try:
            result = await self.runtime.llm_generate(
                system_prompt="Return exactly one word: supported, weak, or rejected.",
                user_message=json.dumps({"observations": observations, "proposal": proposal}, ensure_ascii=False),
                max_tokens=8,
                temperature=0.0,
                provider=self.config.llm.provider,
                model=self.config.llm.model,
            )
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError, KeyError):
            return "rejected"
        token = str(result.get("text") or "").strip().lower()
        if token not in {"supported", "weak", "rejected"}:
            return "rejected"
        return token

    async def _write_evidence(self, date: str, reason: str, diagram_produced: bool, **kwargs: Any) -> DiagramResult:
        await asyncio.to_thread(self.diagram_dir.mkdir, parents=True, exist_ok=True)
        observations = [
            {
                **obs,
                "domain": trunc(str(obs.get("domain") or ""), MAX_DOMAIN),
                "summary": trunc(str(obs.get("summary") or ""), MAX_SUMMARY),
                "page_key": trunc(str(obs.get("page_key") or ""), MAX_PAGE_KEY),
                "content_hash": trunc(str(obs.get("content_hash") or ""), MAX_CONTENT_HASH),
                "title": trunc(str(obs.get("title") or ""), MAX_TITLE),
                "source_label": trunc(str(obs.get("source_label") or ""), MAX_SOURCE_LABEL),
            }
            for obs in list(kwargs.get("observations") or [])
        ]
        atoms = [
            {"claim": trunc(str(atom.get("claim") or ""), MAX_CLAIM), "excerpt": trunc(str(atom.get("excerpt") or ""), MAX_EXCERPT)}
            for atom in list(kwargs.get("support_atoms") or [])
        ]
        record = {
            "date": date,
            "reason": reason,
            "diagram_produced": diagram_produced,
            "observations": observations,
            "connection_label": _optional_trunc(kwargs.get("connection_label"), MAX_LABEL),
            "rationale": _optional_trunc(kwargs.get("rationale"), MAX_RATIONALE),
            "support_atoms": atoms,
            "atom_check_failures": int(kwargs.get("atom_check_failures") or 0),
            "verifier_result": kwargs.get("verifier_result"),
        }
        path = self.diagram_dir / f"{date}.evidence.json"
        await asyncio.to_thread(path.write_text, json.dumps(record, indent=2), encoding="utf-8")
        return DiagramResult(date, reason, diagram_produced, evidence_path=str(path))


def is_current_diagram_svg(svg_text: str) -> bool:
    return f'data-apophenia-renderer="{DIAGRAM_RENDERER}"' in svg_text


def upgrade_legacy_diagram_svg(diagram_dir: Path, date: str) -> bool:
    svg_path = diagram_dir / f"{date}.svg"
    evidence_path = diagram_dir / f"{date}.evidence.json"
    try:
        svg_text = svg_path.read_text(encoding="utf-8")
    except OSError:
        return False
    try:
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(evidence, dict):
        return False
    observations = _collapse_observations([item for item in list(evidence.get("observations") or []) if isinstance(item, dict)])
    if not observations:
        return False
    if len(observations) < 3:
        label = _cluster_label(observations)
        eyebrow = "SINGLE SOURCE" if len(observations) == 1 else "LIMITED SOURCES"
        upgraded = sanitize_svg(render_cluster_svg(observations, label, eyebrow=eyebrow))
    else:
        selected = _select_observations(observations)
        if _has_observation_diversity(selected):
            label = str(evidence.get("connection_label") or "Connection")
            upgraded = sanitize_svg(render_constellation_svg(selected, label))
        else:
            label = _cluster_label(selected)
            upgraded = sanitize_svg(render_cluster_svg(selected, label))
    if upgraded is None:
        return False
    if upgraded == svg_text:
        return False
    svg_path.write_text(upgraded, encoding="utf-8")
    (diagram_dir / "latest.json").write_text(json.dumps({"date": date, "file": f"{date}.svg"}), encoding="utf-8")
    return True


def render_constellation_svg(observations: list[dict[str, Any]], label: str) -> str:
    node_labels = _node_labels(observations)
    left_lines = _wrap_text_full(str(observations[0].get("summary") or "") if len(observations) > 0 else "", 42)
    right_lines = _wrap_text_full(str(observations[1].get("summary") or "") if len(observations) > 1 else "", 42)
    bottom_lines = _wrap_text_full(str(observations[2].get("summary") or "") if len(observations) > 2 else "", 58)
    left_card_height = _summary_card_height(left_lines)
    right_card_height = _summary_card_height(right_lines)
    top_card_height = max(left_card_height, right_card_height)
    title_y = 220 + top_card_height + 52
    bottom_y = title_y + 112
    bottom_card_y = bottom_y + 86
    bottom_card_height = _summary_card_height(bottom_lines)
    view_height = bottom_card_y + bottom_card_height + 42
    title_lines = _wrap_text(trunc(label, MAX_LABEL), 44, 2)
    chunks = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 {view_height}" role="img" '
        f'aria-label="Apophenia daily diagram" data-apophenia-renderer="{DIAGRAM_RENDERER}">',
        f'<rect width="760" height="{view_height}" fill="#101114"/>',
        f'<rect x="28" y="28" width="704" height="{view_height - 56}" rx="8" fill="#15171b" stroke="#2d3035"/>',
        f'<path d="M220 132 L540 132 L380 {bottom_y} Z" fill="none" stroke="#d2a84a" '
        'stroke-width="2" opacity="0.72"/>',
        *_node(220, 132, observations[0] if len(observations) > 0 else {}, node_labels[0] if len(node_labels) > 0 else "Observation"),
        *_node(540, 132, observations[1] if len(observations) > 1 else {}, node_labels[1] if len(node_labels) > 1 else "Observation"),
        *_node(380, bottom_y, observations[2] if len(observations) > 2 else {}, node_labels[2] if len(node_labels) > 2 else "Observation"),
        *_text_block(title_lines, 380, title_y, 24, "#f4f4f0", 28, weight="700", anchor="middle"),
        *_summary_card(56, 220, 300, left_lines),
        *_summary_card(404, 220, 300, right_lines),
        *_summary_card(180, bottom_card_y, 400, bottom_lines),
    ]
    chunks.append("</svg>")
    return "".join(chunks)


def render_cluster_svg(observations: list[dict[str, Any]], label: str, *, eyebrow: str = "SINGLE THEME") -> str:
    selected = observations[:3]
    labels = _node_labels(selected)
    card_width = 620
    card_x = 70
    card_y = 240
    chunks = []
    for index, observation in enumerate(selected):
        summary_lines = _wrap_text_full(str(observation.get("summary") or ""), 76)
        height = _cluster_card_height(summary_lines)
        chunks.append((card_y, height, labels[index] if index < len(labels) else "Facet", summary_lines))
        card_y += height + 22
    view_height = card_y + 36
    title_lines = _wrap_text(trunc(label, MAX_RATIONALE), 44, 3)
    result = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 {view_height}" role="img" '
        f'aria-label="Apophenia single-theme diagram" data-apophenia-renderer="{DIAGRAM_RENDERER}" data-apophenia-kind="cluster">',
        f'<rect width="760" height="{view_height}" fill="#101114"/>',
        f'<rect x="28" y="28" width="704" height="{view_height - 56}" rx="8" fill="#15171b" stroke="#2d3035"/>',
        '<text x="380" y="62" text-anchor="middle" fill="#56b47f" font-size="12" font-weight="700" '
        f'font-family="Segoe UI, system-ui, sans-serif">{saxutils.escape(eyebrow)}</text>',
        f'<circle cx="380" cy="142" r="62" fill="#20242a" stroke="#56b47f" stroke-width="3"/>',
        *_text_block(title_lines, 380, 124 if len(title_lines) > 1 else 148, 17, "#f4f4f0", 20, weight="700", anchor="middle"),
        f'<path d="M380 204 V{chunks[-1][0] if chunks else 230}" stroke="#d2a84a" stroke-width="2" opacity="0.55"/>',
    ]
    for y, height, facet_label, summary_lines in chunks:
        result.extend(
            [
                f'<rect x="{card_x}" y="{y}" width="{card_width}" height="{height}" rx="8" fill="#101114" stroke="#343941"/>',
                f'<circle cx="{card_x + 24}" cy="{y + 28}" r="7" fill="#56b47f"/>',
                *_text_block(_wrap_text(facet_label, 42, 1), card_x + 46, y + 34, 15, "#f4f4f0", 18, weight="700"),
                *_text_block(summary_lines, card_x + 46, y + 64, 13, "#b9c0c8", 17),
            ],
        )
    result.append("</svg>")
    return "".join(result)


def _records_to_observations(records: list[Any]) -> list[dict[str, Any]]:
    observations = []
    for record in records:
        if not isinstance(record, dict):
            continue
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        observations.append(
            {
                "domain": str(metadata.get("domain") or ""),
                "summary": str(record.get("value") or ""),
                "dwell_weight": _float(metadata.get("dwell_weight")),
                "page_key": str(metadata.get("page_key") or ""),
                "content_hash": str(metadata.get("content_hash") or ""),
                "title": str(metadata.get("title") or ""),
                "register": str(metadata.get("register") or ""),
                "significance": _float(metadata.get("significance")),
            },
        )
    return observations


def _collapse_observations(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_source: dict[str, list[dict[str, Any]]] = {}
    for observation in observations:
        by_source.setdefault(_source_identity(observation), []).append(observation)
    representatives = []
    for group in by_source.values():
        representative = max(group, key=_observation_score)
        if len(group) > 1:
            representative = dict(representative)
            representative["source_count"] = len(group)
            representative["source_label"] = _cluster_label(group)
        representatives.append(representative)
    return sorted(representatives, key=_observation_score, reverse=True)


def _source_identity(observation: dict[str, Any]) -> str:
    page_key = str(observation.get("page_key") or "").strip().lower()
    if page_key:
        return f"page:{page_key}"
    content_hash = str(observation.get("content_hash") or "").strip().lower()
    if content_hash:
        return f"content:{content_hash}"
    domain = str(observation.get("domain") or "").strip().lower().removeprefix("www.")
    family = _topic_family(str(observation.get("summary") or ""), domain)
    return f"legacy:{domain}:{family}"


def _observation_score(observation: dict[str, Any]) -> tuple[float, float, int]:
    return (
        _float(observation.get("significance")),
        _float(observation.get("dwell_weight")),
        len(str(observation.get("summary") or "")),
    )


def _select_observations(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = sorted(observations, key=lambda obs: (_float(obs.get("significance")), _float(obs.get("dwell_weight"))), reverse=True)
    selected = []
    seen_families = set()
    seen_domains = set()
    for observation in ranked:
        family = _topic_family(str(observation.get("summary") or ""), str(observation.get("domain") or ""))
        domain = str(observation.get("domain") or "").lower()
        if domain in seen_domains or family in seen_families:
            continue
        selected.append(observation)
        seen_domains.add(domain)
        seen_families.add(family)
        if len(selected) == 3:
            return selected
    for observation in ranked:
        if observation in selected:
            continue
        family = _topic_family(str(observation.get("summary") or ""), str(observation.get("domain") or ""))
        if family in seen_families:
            continue
        selected.append(observation)
        seen_families.add(family)
        if len(selected) == 3:
            return selected
    for observation in ranked:
        if observation in selected:
            continue
        domain = str(observation.get("domain") or "").lower()
        if domain in seen_domains:
            continue
        selected.append(observation)
        seen_domains.add(domain)
        if len(selected) == 3:
            return selected
    for observation in ranked:
        if observation in selected:
            continue
        selected.append(observation)
        if len(selected) == 3:
            break
    return selected


def _has_observation_diversity(observations: list[dict[str, Any]]) -> bool:
    if len(observations) < 3:
        return False
    domains = {str(obs.get("domain") or "").lower() for obs in observations}
    families = {_topic_family(str(obs.get("summary") or ""), str(obs.get("domain") or "")) for obs in observations}
    if len(families) < 2:
        return False
    return len(domains) >= 2 or len(families) >= 3


def _support_atoms(proposal: dict[str, Any]) -> list[dict[str, Any]]:
    raw = proposal.get("support_atoms")
    if not isinstance(raw, list):
        return []
    return [atom for atom in raw if isinstance(atom, dict)]


def _atom_failures(atoms: list[dict[str, Any]], observations: list[dict[str, Any]]) -> int:
    summaries = [str(obs.get("summary") or "").lower() for obs in observations]
    failures = 0
    for atom in atoms:
        excerpt = str(atom.get("excerpt") or "").strip().lower()
        if not excerpt or not any(excerpt in summary for summary in summaries):
            failures += 1
    return failures


def _json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError("expected JSON object") from exc
    if not isinstance(payload, dict):
        raise ValueError("expected JSON object")
    return payload


def _optional_trunc(value: object, max_len: int) -> str | None:
    truncated = trunc(str(value or ""), max_len)
    return truncated or None


def _text_block(
    lines: list[str],
    x: int,
    y: int,
    font_size: int,
    fill: str,
    line_height: int,
    *,
    weight: str = "400",
    anchor: str = "start",
) -> list[str]:
    if not lines:
        return []
    spans = []
    for index, line in enumerate(lines):
        dy = 0 if index == 0 else line_height
        spans.append(f'<tspan x="{x}" dy="{dy}">{saxutils.escape(line)}</tspan>')
    return [
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{fill}" font-size="{font_size}" font-weight="{weight}" '
        f'font-family="Segoe UI, system-ui, sans-serif">{"".join(spans)}</text>',
    ]


def _node(x: int, y: int, observation: dict[str, Any], label: str) -> list[str]:
    label_lines = _wrap_text(trunc(label, 42), 18, 2)
    return [
        f'<circle cx="{x}" cy="{y}" r="74" fill="#20242a" stroke="#56b47f" stroke-width="3"/>',
        *_text_block(label_lines, x, y - 4 if len(label_lines) == 1 else y - 14, 16, "#f4f4f0", 20, weight="700", anchor="middle"),
    ]


def _node_labels(observations: list[dict[str, Any]]) -> list[str]:
    labels = [
        str(obs.get("source_label") or "").strip() or _topic_label(str(obs.get("summary") or ""), str(obs.get("domain") or "unknown"))
        for obs in observations[:3]
    ]
    seen: dict[str, int] = {}
    unique = []
    for index, label in enumerate(labels):
        key = label.lower()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] == 1:
            unique.append(label)
            continue
        domain = str(observations[index].get("domain") or "source").removeprefix("www.")
        unique.append(trunc(f"{label} {domain}", 42))
    return unique


def _cluster_label(observations: list[dict[str, Any]]) -> str:
    labels = _node_labels(observations)
    if any("MTGA" in label for label in labels):
        if any("Coach" in label for label in labels):
            return "MTGA Coach Development"
        return "MTGA Work"
    if labels:
        return labels[0]
    return "Today’s Theme"


def _topic_label(summary: str, domain: str) -> str:
    text = " ".join(summary.split())
    lower = text.lower()
    if "pupil" in lower:
        return "Pupil UI Tool"
    if ("magic: the gathering arena" in lower or "mtga" in lower) and ("agentic behavior" in lower or "watcher/agent" in lower):
        return "Agent Watcher Loop"
    if ("magic: the gathering arena" in lower or "mtga" in lower) and "shadow coach" in lower:
        return "Shadow Coach Mode"
    if ("magic: the gathering arena" in lower or "mtga" in lower) and "coach" in lower and ("architecture" in lower or "phased approach" in lower):
        return "MTGA Coach Architecture"
    if ("magic: the gathering arena" in lower or "mtga" in lower) and "parser" in lower:
        return "MTGA Log Parser"
    if "magic: the gathering arena" in lower or "mtga" in lower:
        if "metagame" in lower:
            return "MTGA Metagame"
        if "gameplay" in lower or "card selection" in lower:
            return "MTGA Gameplay"
        return "MTGA Analysis"
    if "tool development" in lower:
        return "Tool Development"
    if "dense continuation" in lower:
        return "Dense Continuation"
    if "open-source project" in lower:
        return "Open Source Project"
    called = _called_name(text)
    if called:
        return trunc(called, 42)
    cleaned = _strip_topic_prefix(text)
    words = [word.strip(".,:;()[]{}\"'") for word in cleaned.split()]
    filtered = [word for word in words if word and word.lower() not in _TOPIC_STOPWORDS]
    if filtered:
        return trunc(" ".join(filtered[:4]).title(), 42)
    return trunc(domain.removeprefix("www.") or "Observation", 42)


def _topic_family(summary: str, domain: str) -> str:
    text = " ".join(summary.lower().split())
    if "pupil" in text:
        return "pupil"
    if "magic: the gathering arena" in text or "mtga" in text:
        coach_terms = (
            "coach",
            "coaching",
            "live in-game recommendation",
            "live, immersive assistance",
            "agentic behavior",
            "watcher/agent",
            "phased approach",
            "architecture",
            "shadow coach",
        )
        if any(term in text for term in coach_terms):
            return "mtga_coach"
        if "metagame" in text:
            return "mtga_metagame"
        if "parser" in text or "log" in text:
            return "mtga_logs"
        return "mtga"
    if "tool development" in text:
        return "tool_development"
    if "open-source project" in text:
        return "open_source_project"
    words = [
        word.strip(".,:;()[]{}\"'")
        for word in _strip_topic_prefix(summary).lower().split()
        if word.strip(".,:;()[]{}\"'") and word.strip(".,:;()[]{}\"'") not in _TOPIC_STOPWORDS
    ]
    if words:
        return "_".join(words[:3])
    return domain.lower().removeprefix("www.") or "unknown"


def _called_name(text: str) -> str:
    marker = " called "
    index = text.lower().find(marker)
    if index < 0:
        return ""
    words = text[index + len(marker) :].split()
    if not words:
        return ""
    return words[0].strip(".,:;()[]{}\"'")


def _strip_topic_prefix(text: str) -> str:
    prefixes = (
        "The content discusses the importance of ",
        "The content appears to be ",
        "The user has developed ",
        "The user developed ",
        "This content discusses ",
        "This appears to be ",
    )
    for prefix in prefixes:
        if text.lower().startswith(prefix.lower()):
            return text[len(prefix) :]
    return text


_TOPIC_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "be",
    "by",
    "for",
    "from",
    "in",
    "into",
    "is",
    "of",
    "on",
    "or",
    "related",
    "specific",
    "that",
    "the",
    "to",
    "with",
}


def _summary_card(x: int, y: int, width: int, lines: list[str]) -> list[str]:
    height = _summary_card_height(lines)
    chunks = [
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="8" fill="#101114" stroke="#343941"/>',
    ]
    chunks.extend(_text_block(lines, x + 18, y + 30, 13, "#b9c0c8", 17))
    return chunks


def _summary_card_height(lines: list[str]) -> int:
    return 34 + max(1, len(lines)) * 17


def _cluster_card_height(lines: list[str]) -> int:
    return 76 + max(1, len(lines)) * 17


def _wrap_text(value: str, max_chars: int, max_lines: int) -> list[str]:
    words = " ".join(value.split()).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for raw_word in words:
        word = _clip_word(raw_word, max_chars)
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
    consumed = " ".join(lines).replace("...", "")
    original = " ".join(words)
    if len(lines) == max_lines and len(consumed) < len(original):
        lines[-1] = _ellipsize(lines[-1], max_chars)
    return lines or [""]


def _wrap_text_full(value: str, max_chars: int) -> list[str]:
    words = " ".join(value.split()).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for raw_word in words:
        word = _clip_word(raw_word, max_chars)
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
    if current:
        lines.append(current)
    return lines or [""]


def _clip_word(value: str, max_chars: int) -> str:
    if len(value) <= max_chars:
        return value
    return _ellipsize(value, max_chars)


def _ellipsize(value: str, max_chars: int) -> str:
    if max_chars <= 3:
        return "." * max_chars
    return value[: max_chars - 3].rstrip() + "..."


def _float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
