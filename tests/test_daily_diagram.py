from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from apophenia_bff.config import ApopheniaConfig, BffConfig, FilterConfig, LocalFirstOverrideConfig
from apophenia_bff.config import MemoryConfig, NudgeConfig, OrketConfig, OutputConfig, ScheduleConfig
from apophenia_bff.daily_diagram import DailyDiagramService, _json_object
from apophenia_bff.diagram import sanitize_svg


class FakeRuntime:
    def __init__(self, records=None, generations=None) -> None:
        self.records = list(records or [])
        self.generations = list(generations or [])

    async def memory_query(self, **_kwargs):
        return {"ok": True, "records": self.records}

    async def llm_generate(self, **_kwargs):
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
        local_first_override=LocalFirstOverrideConfig(enabled=False),
        config_dir=tmp_path / "config",
    )


def _record(domain: str, summary: str, significance: float):
    return {
        "key": f"obs.{domain}",
        "value": summary,
        "metadata": {"domain": domain, "register": "web", "dwell_weight": 0.5, "significance": significance},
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
    service = DailyDiagramService(runtime=FakeRuntime(records, [proposal, "supported"]), config=_config(tmp_path))  # type: ignore[arg-type]

    result = await service.generate_today()

    today = datetime.now().date().isoformat()
    assert result.diagram_produced is True
    assert (tmp_path / "diagrams" / f"{today}.svg").exists()
    assert json.loads((tmp_path / "diagrams" / "latest.json").read_text(encoding="utf-8"))["date"] == today
    evidence = json.loads((tmp_path / "diagrams" / f"{today}.evidence.json").read_text(encoding="utf-8"))
    assert evidence["reason"] == "supported"
    assert evidence["diagram_produced"] is True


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
def test_diagram_json_parser_accepts_json_code_fence() -> None:
    assert _json_object('```json\n{"label":"ok","support_atoms":[]}\n```')["label"] == "ok"
