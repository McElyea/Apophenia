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
MAX_RATIONALE = 1000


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
        observations = _records_to_observations(query.get("records") or [])
        if not observations:
            return await self._write_evidence(today, "no_observations", False, observations=[])
        if len(observations) < 3:
            return await self._write_evidence(today, "insufficient_observations", False, observations=observations)
        selected = _select_observations(observations)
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
        )
        return _json_object(str(result.get("text") or ""))

    async def _verify_connection(self, observations: list[dict[str, Any]], proposal: dict[str, Any]) -> str:
        try:
            result = await self.runtime.llm_generate(
                system_prompt="Return exactly one word: supported, weak, or rejected.",
                user_message=json.dumps({"observations": observations, "proposal": proposal}, ensure_ascii=False),
                max_tokens=8,
                temperature=0.0,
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


def render_constellation_svg(observations: list[dict[str, Any]], label: str) -> str:
    points = [(180, 130), (420, 130), (300, 340)]
    escaped_label = saxutils.escape(trunc(label, MAX_LABEL))
    chunks = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 420" role="img">',
        '<rect width="600" height="420" fill="#101114"/>',
        '<path d="M180 130 L420 130 L300 340 Z" fill="none" stroke="#d2a84a" stroke-width="2" opacity="0.75"/>',
        f'<text x="300" y="228" text-anchor="middle" fill="#f4f4f0" font-size="20">{escaped_label}</text>',
    ]
    for index, observation in enumerate(observations[:3]):
        x, y = points[index]
        domain = saxutils.escape(trunc(str(observation.get("domain") or "unknown"), 28))
        excerpt = saxutils.escape(trunc(_six_word_excerpt(str(observation.get("summary") or "")), 52))
        chunks.extend(
            [
                f'<circle cx="{x}" cy="{y}" r="54" fill="#20242a" stroke="#56b47f" stroke-width="2"/>',
                f'<text x="{x}" y="{y - 8}" text-anchor="middle" fill="#f4f4f0" font-size="14">{domain}</text>',
                f'<text x="{x}" y="{y + 14}" text-anchor="middle" fill="#b9c0c8" font-size="11">{excerpt}</text>',
            ],
        )
    chunks.append("</svg>")
    return "".join(chunks)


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
                "register": str(metadata.get("register") or ""),
                "significance": _float(metadata.get("significance")),
            },
        )
    return observations


def _select_observations(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(observations, key=lambda obs: (_float(obs.get("significance")), _float(obs.get("dwell_weight"))), reverse=True)[:3]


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


def _six_word_excerpt(summary: str) -> str:
    return " ".join(summary.split()[:6])


def _float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
