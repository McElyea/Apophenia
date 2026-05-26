from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from apophenia_bff.config import ApopheniaConfig, BffConfig, FilterConfig, LlmConfig, LocalFirstOverrideConfig
from apophenia_bff.config import MemoryConfig, NudgeConfig, OrketConfig, OutputConfig, ScheduleConfig
from apophenia_bff.daily_diagram import DailyDiagramService, _collapse_observations, _has_observation_diversity, _json_object, _select_observations, render_cluster_svg, render_constellation_svg, upgrade_legacy_diagram_svg
from apophenia_bff.diagram import sanitize_svg


class FakeRuntime:
    def __init__(self, records=None, generations=None) -> None:
        self.records = list(records or [])
        self.generations = list(generations or [])
        self.generate_calls = []

    async def memory_query(self, **_kwargs):
        return {"ok": True, "records": self.records}

    async def llm_generate(self, **kwargs):
        self.generate_calls.append(dict(kwargs))
        if not self.generations:
            return {"text": "rejected"}
        return {"text": self.generations.pop(0)}


def _config(tmp_path: Path) -> ApopheniaConfig:
    return ApopheniaConfig(
        output=OutputConfig(diagram_dir=tmp_path / "diagrams"),
        orket=OrketConfig(base_url="http://127.0.0.1:8082", extension_id="orket.apophenia", api_key=""),
        bff=BffConfig(host="127.0.0.1", port=8090, allowed_extension_origin="chrome-extension://test"),
        filter=FilterConfig(domain_blocklist=()),
        schedule=ScheduleConfig(min_browse_hours=6, fixed_local_time="23:00", rollover_behavior="next_open"),
        nudge=NudgeConfig(enabled=True, min_interval_seconds=300, significance_threshold=0.6),
        memory=MemoryConfig(retention_days=7, max_observations_per_day=50),
        llm=LlmConfig(provider="lmstudio", model="qwen3-14b"),
        local_first_override=LocalFirstOverrideConfig(enabled=False),
        config_dir=tmp_path / "config",
    )


def _record(domain: str, summary: str, significance: float, *, page_key: str = "", content_hash: str = "", title: str = ""):
    return {
        "key": f"obs.{domain}",
        "value": summary,
        "metadata": {
            "domain": domain,
            "register": "web",
            "dwell_weight": 0.5,
            "significance": significance,
            "page_key": page_key,
            "content_hash": content_hash,
            "title": title,
        },
    }


@pytest.mark.integration
async def test_daily_diagram_no_observations_writes_evidence(tmp_path: Path) -> None:
    service = DailyDiagramService(runtime=FakeRuntime(), config=_config(tmp_path))  # type: ignore[arg-type]

    result = await service.generate_today()

    evidence = json.loads(Path(result.evidence_path).read_text(encoding="utf-8"))
    assert result.diagram_produced is False
    assert evidence["reason"] == "no_observations"
    assert evidence["diagram_produced"] is False


@pytest.mark.integration
async def test_daily_diagram_supported_writes_svg_latest_and_evidence(tmp_path: Path) -> None:
    records = [
        _record("a.example", "fermentation notes mention a copper coil", 0.9),
        _record("b.example", "garden irrigation also used a copper coil", 0.8),
        _record("c.example", "synth repair diagrams centered on a copper coil", 0.7),
    ]
    proposal = json.dumps(
        {
            "label": "Copper coil recurrence",
            "rationale": "All three observations converge on copper coils.",
            "support_atoms": [
                {"claim": "First", "excerpt": "copper coil"},
                {"claim": "Second", "excerpt": "copper coil"},
                {"claim": "Third", "excerpt": "copper coil"},
            ],
        },
    )
    runtime = FakeRuntime(records, [proposal, "supported"])
    service = DailyDiagramService(runtime=runtime, config=_config(tmp_path))  # type: ignore[arg-type]

    result = await service.generate_today()

    today = datetime.now().date().isoformat()
    assert result.diagram_produced is True
    svg_text = (tmp_path / "diagrams" / f"{today}.svg").read_text(encoding="utf-8")
    assert svg_text.startswith("<svg")
    assert "<ns0:" not in svg_text
    assert json.loads((tmp_path / "diagrams" / "latest.json").read_text(encoding="utf-8"))["date"] == today
    evidence = json.loads((tmp_path / "diagrams" / f"{today}.evidence.json").read_text(encoding="utf-8"))
    assert evidence["reason"] == "supported"
    assert evidence["diagram_produced"] is True
    assert runtime.generate_calls[0]["provider"] == "lmstudio"
    assert runtime.generate_calls[0]["model"] == "qwen3-14b"
    assert runtime.generate_calls[1]["provider"] == "lmstudio"
    assert runtime.generate_calls[1]["model"] == "qwen3-14b"


@pytest.mark.integration
async def test_daily_diagram_fabricated_excerpt_rejects_without_svg(tmp_path: Path) -> None:
    records = [
        _record("a.example", "alpha evidence", 0.9),
        _record("b.example", "beta evidence", 0.8),
        _record("c.example", "gamma evidence", 0.7),
    ]
    proposal = json.dumps(
        {
            "label": "Fabricated",
            "rationale": "Bad support.",
            "support_atoms": [{"claim": "Nope", "excerpt": "not present"}],
        },
    )
    service = DailyDiagramService(runtime=FakeRuntime(records, [proposal]), config=_config(tmp_path))  # type: ignore[arg-type]

    result = await service.generate_today()

    assert result.reason == "deterministic_fail"
    assert result.diagram_produced is False
    assert not any((tmp_path / "diagrams").glob("*.svg"))


@pytest.mark.integration
async def test_daily_diagram_collapses_same_page_into_source_digest(tmp_path: Path) -> None:
    records = [
        _record(
            "chatgpt.com",
            "The content discusses designing an architecture for an AI-powered Magic: The Gathering Arena (MTGA) coach with a phased approach.",
            0.9,
            page_key="https://chatgpt.com/c/mtga-coach",
        ),
        _record(
            "chatgpt.com",
            "The content discusses adding visual input via screenshots and implementing a shadow coach mode for MTGA post-game review.",
            0.8,
            page_key="https://chatgpt.com/c/mtga-coach",
        ),
        _record(
            "chatgpt.com",
            "The conversation revolves around implementing an agentic behavior system and watcher/agent loop for Magic: The Gathering Arena.",
            0.7,
            page_key="https://chatgpt.com/c/mtga-coach",
        ),
    ]
    service = DailyDiagramService(runtime=FakeRuntime(records), config=_config(tmp_path))  # type: ignore[arg-type]

    result = await service.generate_today()

    assert result.reason == "source_digest"
    assert result.diagram_produced is True
    svg_text = Path(result.svg_path).read_text(encoding="utf-8")
    assert 'data-apophenia-kind="cluster"' in svg_text
    assert "SINGLE SOURCE" in svg_text
    assert "MTGA Coach" in svg_text
    evidence = json.loads(Path(result.evidence_path).read_text(encoding="utf-8"))
    assert len(evidence["observations"]) == 1
    assert evidence["observations"][0]["page_key"] == "https://chatgpt.com/c/mtga-coach"


@pytest.mark.unit
def test_sanitize_svg_removes_script_and_namespaced_href() -> None:
    sanitized = sanitize_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<script>alert(1)</script><a xlink:href="javascript:alert(2)" onclick="alert(3)">x</a></svg>',
    )

    assert sanitized is not None
    assert "script" not in sanitized.lower()
    assert "javascript:" not in sanitized
    assert "onclick" not in sanitized


@pytest.mark.unit
def test_sanitize_svg_rejects_non_svg_root() -> None:
    assert sanitize_svg("<text>not a diagram</text>") is None


@pytest.mark.unit
def test_constellation_svg_wraps_text_into_readable_blocks() -> None:
    svg = render_constellation_svg(
        [
            {"domain": "chatgpt.com", "summary": "The content discusses the importance of tool development for specific domains."},
            {"domain": "chatgpt.com", "summary": "The content appears to be a dense continuation that should not run together."},
            {"domain": "reddit.com", "summary": "The user has developed an open-source project with several practical details."},
        ],
        "Tool Development for Specific Domains",
    )

    assert "<tspan" in svg
    assert "chatgpt.comThe content" not in svg
    assert 'data-apophenia-renderer="network-v3"' in svg
    assert "for specific domains." in svg
    assert "should not run together." in svg
    assert "Tool Development" in svg
    assert "Dense Continuation" in svg
    assert "Open Source" in svg
    assert "Project" in svg


@pytest.mark.unit
def test_legacy_diagram_upgrade_uses_evidence_summaries(tmp_path: Path) -> None:
    diagram_dir = tmp_path / "diagrams"
    diagram_dir.mkdir()
    date = "2026-05-10"
    (diagram_dir / f"{date}.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 420">'
        '<circle cx="180" cy="130" r="54"/><text>The content discusses the importance of</text></svg>',
        encoding="utf-8",
    )
    (diagram_dir / f"{date}.evidence.json").write_text(
        json.dumps(
            {
                "diagram_produced": True,
                "connection_label": "Tool Development for Specific Domains",
                "observations": [
                    {"domain": "chatgpt.com", "summary": "The content discusses the importance of tool development for specific domains."},
                    {"domain": "chatgpt.com", "summary": "The content appears to be a dense continuation that should not run together."},
                    {"domain": "reddit.com", "summary": "The user has developed an open-source project with several practical details."},
                ],
            },
        ),
        encoding="utf-8",
    )

    assert upgrade_legacy_diagram_svg(diagram_dir, date) is True

    upgraded = (diagram_dir / f"{date}.svg").read_text(encoding="utf-8")
    assert 'data-apophenia-renderer="network-v3"' in upgraded
    assert "for specific domains." in upgraded
    assert "not run together." in upgraded


@pytest.mark.unit
def test_legacy_diagram_upgrade_collapses_same_source_cluster(tmp_path: Path) -> None:
    diagram_dir = tmp_path / "diagrams"
    diagram_dir.mkdir()
    date = "2026-05-10"
    svg_path = diagram_dir / f"{date}.svg"
    svg_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" data-apophenia-renderer="network-v3">'
        '<text>MTGA Coach Architecture</text></svg>',
        encoding="utf-8",
    )
    (diagram_dir / f"{date}.evidence.json").write_text(
        json.dumps(
            {
                "diagram_produced": False,
                "connection_label": "Phased Development Approach for AI-Powered MTGA Coach",
                "observations": [
                    {"domain": "chatgpt.com", "summary": "The content discusses designing an architecture for an AI-powered Magic: The Gathering Arena (MTGA) coach with a phased approach."},
                    {"domain": "chatgpt.com", "summary": "The content discusses adding visual input via screenshots and implementing a shadow coach mode for MTGA post-game review."},
                    {"domain": "chatgpt.com", "summary": "The conversation revolves around implementing an agentic behavior system and watcher/agent loop for Magic: The Gathering Arena."},
                ],
            },
        ),
        encoding="utf-8",
    )

    assert upgrade_legacy_diagram_svg(diagram_dir, date) is True
    upgraded = svg_path.read_text(encoding="utf-8")
    assert 'data-apophenia-kind="cluster"' in upgraded
    assert "SINGLE SOURCE" in upgraded
    assert "MTGA Coach Development" in upgraded
    assert upgraded.count('<rect x="70"') == 1


@pytest.mark.unit
def test_constellation_svg_uses_topic_labels_for_duplicate_domains() -> None:
    svg = render_constellation_svg(
        [
            {"domain": "chatgpt.com", "summary": "The content discusses the importance of creating a durable and reusable log parser for Magic: The Gathering Arena (MTGA) match logs."},
            {"domain": "chatgpt.com", "summary": "The content appears to be a discussion related to Magic: The Gathering Arena (MTGA), focusing on metagame strategies and individual gameplay decisions."},
            {"domain": "reddit.com", "summary": "The user has developed an open-source tool called Pupil to address screenshot sharing for UI interaction guidance."},
        ],
        "Tool Development for Specific Domains",
    )

    assert "MTGA Log Parser" in svg
    assert "MTGA Metagame" in svg
    assert "Pupil UI Tool" in svg
    assert svg.count(">chatgpt.com<") == 0


@pytest.mark.unit
def test_constellation_svg_labels_same_domain_mtga_nodes_by_topic() -> None:
    svg = render_constellation_svg(
        [
            {"domain": "chatgpt.com", "summary": "The content discusses designing an architecture for an AI-powered Magic: The Gathering Arena (MTGA) coach with a phased approach."},
            {"domain": "chatgpt.com", "summary": "The content discusses adding visual input via screenshots and implementing a shadow coach mode for MTGA post-game review."},
            {"domain": "chatgpt.com", "summary": "The conversation revolves around implementing an agentic behavior system and watcher/agent loop for Magic: The Gathering Arena."},
        ],
        "Phased Development Approach for AI-Powered MTGA Coach",
    )

    assert "MTGA Coach" in svg
    assert "Architecture" in svg
    assert "Shadow Coach Mode" in svg
    assert "Agent Watcher Loop" in svg
    assert svg.count(">chatgpt.com<") == 0


@pytest.mark.unit
def test_cluster_svg_presents_single_theme_without_fake_triangle() -> None:
    svg = render_cluster_svg(
        [
            {"domain": "chatgpt.com", "summary": "The content discusses designing an architecture for an AI-powered Magic: The Gathering Arena (MTGA) coach with a phased approach."},
            {"domain": "chatgpt.com", "summary": "The content discusses adding visual input via screenshots and implementing a shadow coach mode for MTGA post-game review."},
            {"domain": "chatgpt.com", "summary": "The conversation revolves around implementing an agentic behavior system and watcher/agent loop for Magic: The Gathering Arena."},
        ],
        "MTGA Coach Development",
    )

    assert 'data-apophenia-kind="cluster"' in svg
    assert "SINGLE THEME" in svg
    assert "MTGA Coach Development" in svg
    assert "Shadow Coach Mode" in svg
    assert "Agent Watcher Loop" in svg
    assert " L540 " not in svg


@pytest.mark.unit
def test_collapse_observations_uses_page_key_and_keeps_best_source_label() -> None:
    collapsed = _collapse_observations(
        [
            {
                "domain": "chatgpt.com",
                "summary": "The content discusses designing an architecture for an AI-powered Magic: The Gathering Arena (MTGA) coach with a phased approach.",
                "page_key": "https://chatgpt.com/c/mtga-coach",
                "significance": 0.8,
                "dwell_weight": 0.5,
            },
            {
                "domain": "chatgpt.com",
                "summary": "The content discusses adding visual input via screenshots and implementing a shadow coach mode for MTGA post-game review.",
                "page_key": "https://chatgpt.com/c/mtga-coach",
                "significance": 0.9,
                "dwell_weight": 0.5,
            },
            {
                "domain": "reddit.com",
                "summary": "The user has developed an open-source project with several practical details.",
                "page_key": "https://reddit.com/r/example/post",
                "significance": 0.7,
                "dwell_weight": 0.5,
            },
        ],
    )

    assert len(collapsed) == 2
    assert collapsed[0]["summary"].startswith("The content discusses adding visual input")
    assert collapsed[0]["source_count"] == 2
    assert collapsed[0]["source_label"] == "MTGA Coach Development"


@pytest.mark.unit
def test_select_observations_prefers_distinct_domains_when_available() -> None:
    selected = _select_observations(
        [
            {"domain": "a.example", "summary": "a1", "significance": 1.0, "dwell_weight": 1.0},
            {"domain": "a.example", "summary": "a2", "significance": 0.9, "dwell_weight": 1.0},
            {"domain": "b.example", "summary": "b", "significance": 0.8, "dwell_weight": 1.0},
            {"domain": "c.example", "summary": "c", "significance": 0.7, "dwell_weight": 1.0},
        ],
    )

    assert [item["domain"] for item in selected] == ["a.example", "b.example", "c.example"]


@pytest.mark.unit
def test_observation_diversity_rejects_same_topic_same_domain_cluster() -> None:
    observations = [
        {"domain": "chatgpt.com", "summary": "The content discusses designing an architecture for an AI-powered Magic: The Gathering Arena (MTGA) coach with a phased approach."},
        {"domain": "chatgpt.com", "summary": "The content discusses adding visual input via screenshots and implementing a shadow coach mode for MTGA post-game review."},
        {"domain": "chatgpt.com", "summary": "The conversation revolves around implementing an agentic behavior system and watcher/agent loop for Magic: The Gathering Arena."},
    ]

    assert _has_observation_diversity(observations) is False


@pytest.mark.unit
def test_diagram_json_parser_accepts_json_code_fence() -> None:
    assert _json_object('```json\n{"label":"ok","support_atoms":[]}\n```')["label"] == "ok"
