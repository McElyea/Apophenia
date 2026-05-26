from __future__ import annotations

import pytest

from apophenia_bff.api_client import ApopheniaApiClient, _page_key
from apophenia_bff.config import ApopheniaConfig, BffConfig, FilterConfig, LlmConfig, LocalFirstOverrideConfig
from apophenia_bff.config import MemoryConfig, NudgeConfig, OrketConfig, OutputConfig, ScheduleConfig
from apophenia_bff.limits import MAX_SUMMARY, trunc
from apophenia_bff.models import ObserveRequest


class FakeRuntime:
    def __init__(self, text: str = "", exc: BaseException | None = None) -> None:
        self.text = text
        self.exc = exc
        self.generated = 0
        self.generate_calls: list[dict[str, object]] = []
        self.writes: list[dict[str, object]] = []

    async def llm_generate(self, **kwargs: object) -> dict[str, object]:
        self.generated += 1
        self.generate_calls.append(dict(kwargs))
        if self.exc is not None:
            raise self.exc
        return {"text": self.text}

    async def models(self, **kwargs: object) -> dict[str, object]:
        return {
            "ok": True,
            "extension_id": "orket.apophenia",
            "requested_provider": kwargs.get("provider"),
            "models": ["qwen2.5-coder:7b"],
            "default_model": "qwen2.5-coder:7b",
        }

    async def memory_write(self, **kwargs: object) -> dict[str, object]:
        self.writes.append(dict(kwargs))
        return {"ok": True, "record": kwargs}

    async def memory_query(self, **_kwargs: object) -> dict[str, object]:
        return {"ok": True, "records": []}


def _config(tmp_path):
    return ApopheniaConfig(
        output=OutputConfig(diagram_dir=tmp_path / "diagrams"),
        orket=OrketConfig(base_url="http://127.0.0.1:8082", extension_id="orket.apophenia", api_key=""),
        bff=BffConfig(host="127.0.0.1", port=8090, allowed_extension_origin="chrome-extension://test"),
        filter=FilterConfig(domain_blocklist=("mychart.com",)),
        schedule=ScheduleConfig(min_browse_hours=6, fixed_local_time="23:00", rollover_behavior="next_open"),
        nudge=NudgeConfig(enabled=True, min_interval_seconds=300, significance_threshold=0.6),
        memory=MemoryConfig(retention_days=7, max_observations_per_day=50),
        llm=LlmConfig(provider="ollama", model="qwen2.5-coder:7b"),
        local_first_override=LocalFirstOverrideConfig(enabled=False),
        config_dir=tmp_path / "config",
    )


@pytest.mark.unit
async def test_observe_blocklist_drops_without_llm(tmp_path) -> None:
    runtime = FakeRuntime('{"classification":"interesting","summary":"summary","significance":0.8,"register":"web"}')
    client = ApopheniaApiClient(runtime=runtime, config=_config(tmp_path))  # type: ignore[arg-type]

    result = await client.observe(
        ObserveRequest(url="https://mychart.com/visit", title="", text="medical", dwell_weight=0.5),
    )

    assert result.stored is False
    assert result.reason == "blocklisted"
    assert runtime.generated == 0
    assert runtime.writes == []


@pytest.mark.unit
async def test_observe_interesting_writes_derived_summary_and_nudges(tmp_path) -> None:
    runtime = FakeRuntime(
        '{"classification":"interesting","summary":"derived constellation summary",'
        '"significance":0.8,"register":"web"}',
    )
    client = ApopheniaApiClient(runtime=runtime, config=_config(tmp_path))  # type: ignore[arg-type]

    result = await client.observe(
        ObserveRequest(url="https://example.com/story", title="Story", text="raw page text", dwell_weight=0.5),
    )

    assert result.stored is True
    assert result.nudge is True
    assert runtime.writes[0]["scope"] == "episodic_memory"
    assert runtime.writes[0]["value"] == "derived constellation summary"
    assert runtime.writes[0]["metadata"]["domain"] == "example.com"  # type: ignore[index]
    assert runtime.writes[0]["metadata"]["page_key"] == "https://example.com/story"  # type: ignore[index]
    assert runtime.writes[0]["metadata"]["content_hash"]  # type: ignore[index]
    assert runtime.writes[0]["metadata"]["title"] == "Story"  # type: ignore[index]
    assert runtime.generate_calls[0]["provider"] == "ollama"
    assert runtime.generate_calls[0]["model"] == "qwen2.5-coder:7b"
    assert "10-18 word observation" in str(runtime.generate_calls[0]["system_prompt"])
    assert "avoid filler openings" in str(runtime.generate_calls[0]["system_prompt"])


@pytest.mark.unit
async def test_models_routes_to_runtime_and_removes_extension_id(tmp_path) -> None:
    runtime = FakeRuntime()
    client = ApopheniaApiClient(runtime=runtime, config=_config(tmp_path))  # type: ignore[arg-type]

    result = await client.models(provider="lmstudio")

    assert result["requested_provider"] == "lmstudio"
    assert result["models"] == ["qwen2.5-coder:7b"]
    assert "extension_id" not in result


@pytest.mark.unit
async def test_observe_classifier_error_fails_closed(tmp_path) -> None:
    runtime = FakeRuntime("not json")
    client = ApopheniaApiClient(runtime=runtime, config=_config(tmp_path))  # type: ignore[arg-type]

    result = await client.observe(
        ObserveRequest(url="https://example.com/story", title="Story", text="raw page text", dwell_weight=0.5),
    )

    assert result.stored is False
    assert result.reason == "classifier_error"
    assert runtime.writes == []


@pytest.mark.unit
async def test_observe_classifier_timeout_fails_closed(tmp_path) -> None:
    runtime = FakeRuntime(exc=TimeoutError("slow classifier"))
    client = ApopheniaApiClient(runtime=runtime, config=_config(tmp_path))  # type: ignore[arg-type]

    result = await client.observe(
        ObserveRequest(url="https://example.com/story", title="Story", text="raw page text", dwell_weight=0.5),
    )

    assert result.stored is False
    assert result.reason == "classifier_error"
    assert runtime.writes == []


@pytest.mark.unit
def test_summary_truncation_limit_contract() -> None:
    assert trunc("a" * MAX_SUMMARY, MAX_SUMMARY) == "a" * MAX_SUMMARY
    truncated = trunc("a" * (MAX_SUMMARY + 1), MAX_SUMMARY)

    assert len(truncated) == MAX_SUMMARY
    assert truncated.endswith("…")


@pytest.mark.unit
def test_page_key_normalizes_tracking_query_and_fragment() -> None:
    assert _page_key("https://www.example.com/story/?utm_source=x&b=2&a=1#section") == "https://example.com/story?a=1&b=2"


@pytest.mark.unit
async def test_diagram_generation_delegates_to_service(tmp_path) -> None:
    client = ApopheniaApiClient(runtime=FakeRuntime(), config=_config(tmp_path))  # type: ignore[arg-type]

    result = await client.generate_daily_diagram()

    assert result["reason"] == "no_observations"
    assert result["diagram_produced"] is False
