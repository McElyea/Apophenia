from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apophenia_bff.config import load_config
from apophenia_bff.models import ObserveResponse
from apophenia_bff.server import create_app


class FakeApiClient:
    def __init__(self) -> None:
        self.requests = []
        self.generated = 0

    async def observe(self, req):
        self.requests.append(req)
        return ObserveResponse(stored=True, reason="stored", nudge=False)

    async def generate_daily_diagram(self):
        self.generated += 1
        return {"date": "2026-05-08", "reason": "no_observations", "diagram_produced": False}

    async def models(self, *, provider: str = "ollama"):
        return {"ok": True, "requested_provider": provider, "models": ["qwen2.5-coder:7b"]}


def _config(tmp_path: Path):
    config_path = tmp_path / "config.toml"
    diagram_dir = str(tmp_path / "diagrams").replace("\\", "/")
    config_path.write_text(
        f"""
[output]
diagram_dir = "{diagram_dir}"

[orket]
base_url = "http://127.0.0.1:8082"
extension_id = "orket.apophenia"
api_key = ""

[bff]
host = "127.0.0.1"
port = 8090
allowed_extension_origin = "chrome-extension://test-extension"
""",
        encoding="utf-8",
    )
    return load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})


@pytest.mark.unit
def test_bootstrap_token_loopback_only(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path), token="secret", host_status={"ok": True})

    loopback = TestClient(app, client=("127.0.0.1", 50000))
    non_loopback = TestClient(app, client=("10.0.0.4", 50000))

    assert loopback.get("/bootstrap/token").json() == {"token": "secret"}
    assert non_loopback.get("/bootstrap/token").status_code == 403


@pytest.mark.unit
def test_status_requires_token(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path), token="secret", host_status={"ok": True})
    client = TestClient(app, client=("127.0.0.1", 50000))

    assert client.get("/status").status_code == 401
    response = client.get("/status", headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 200
    assert response.json()["ok"] is True


@pytest.mark.unit
def test_config_contains_nudge_and_memory(tmp_path: Path) -> None:
    config = _config(tmp_path)
    app = create_app(config=config, token="secret", host_status={"ok": True})
    client = TestClient(app, client=("127.0.0.1", 50000))

    response = client.get(
        "/config",
        headers={
            "X-Apophenia-Token": "secret",
            "Origin": config.bff.allowed_extension_origin,
        },
    )

    assert response.status_code == 200
    assert set(response.json()) == {"nudge", "memory", "llm"}
    assert response.json()["llm"] == {"provider": "", "model": ""}
    assert response.headers["access-control-allow-origin"] == config.bff.allowed_extension_origin


@pytest.mark.unit
def test_models_requires_token_and_routes_to_api_client(tmp_path: Path) -> None:
    fake = FakeApiClient()
    app = create_app(config=_config(tmp_path), token="secret", host_status={"ok": True}, api_client=fake)  # type: ignore[arg-type]
    client = TestClient(app, client=("127.0.0.1", 50000))

    assert client.get("/models", params={"provider": "lmstudio"}).status_code == 401
    response = client.get("/models", params={"provider": "lmstudio"}, headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 200
    assert response.json()["requested_provider"] == "lmstudio"
    assert response.json()["models"] == ["qwen2.5-coder:7b"]


@pytest.mark.unit
def test_observe_requires_token_and_routes_to_api_client(tmp_path: Path) -> None:
    fake = FakeApiClient()
    app = create_app(config=_config(tmp_path), token="secret", host_status={"ok": True}, api_client=fake)  # type: ignore[arg-type]
    client = TestClient(app, client=("127.0.0.1", 50000))
    payload = {
        "url": "https://example.com",
        "title": "Example",
        "text": "Some page text.",
        "timestamp_utc": "2026-05-08T00:00:00Z",
        "dwell_weight": 0.5,
        "register": "web",
    }

    assert client.post("/observe", json=payload).status_code == 401
    response = client.post("/observe", json=payload, headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 200
    assert response.json()["stored"] is True
    assert fake.requests[0].url == "https://example.com"


@pytest.mark.unit
def test_diagram_generate_requires_token_and_routes_to_api_client(tmp_path: Path) -> None:
    fake = FakeApiClient()
    app = create_app(config=_config(tmp_path), token="secret", host_status={"ok": True}, api_client=fake)  # type: ignore[arg-type]
    client = TestClient(app, client=("127.0.0.1", 50000))

    assert client.post("/diagram/generate").status_code == 401
    response = client.post("/diagram/generate", headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 200
    assert response.json()["reason"] == "no_observations"
    assert fake.generated == 1


@pytest.mark.unit
def test_diagram_today_returns_404_without_svg(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path), token="secret", host_status={"ok": True})
    client = TestClient(app, client=("127.0.0.1", 50000))

    response = client.get("/diagram/today", headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 404


@pytest.mark.unit
def test_diagram_today_upgrades_legacy_svg_from_evidence(tmp_path: Path) -> None:
    config = _config(tmp_path)
    today = datetime.now().date().isoformat()
    config.output.diagram_dir.mkdir(parents=True, exist_ok=True)
    (config.output.diagram_dir / f"{today}.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 420">'
        '<circle cx="180" cy="130" r="54"/><text>The content discusses the importance of</text></svg>',
        encoding="utf-8",
    )
    (config.output.diagram_dir / f"{today}.evidence.json").write_text(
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
    app = create_app(config=config, token="secret", host_status={"ok": True})
    client = TestClient(app, client=("127.0.0.1", 50000))

    response = client.get("/diagram/today", headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 200
    assert 'data-apophenia-renderer="network-v3"' in response.text
    assert "for specific domains." in response.text


@pytest.mark.unit
def test_diagram_today_upgrades_single_topic_cluster_svg(tmp_path: Path) -> None:
    config = _config(tmp_path)
    today = datetime.now().date().isoformat()
    config.output.diagram_dir.mkdir(parents=True, exist_ok=True)
    svg_path = config.output.diagram_dir / f"{today}.svg"
    svg_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" data-apophenia-renderer="network-v3">'
        '<text>MTGA Coach Architecture</text></svg>',
        encoding="utf-8",
    )
    (config.output.diagram_dir / f"{today}.evidence.json").write_text(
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
    app = create_app(config=config, token="secret", host_status={"ok": True})
    client = TestClient(app, client=("127.0.0.1", 50000))

    response = client.get("/diagram/today", headers={"X-Apophenia-Token": "secret"})

    assert response.status_code == 200
    assert svg_path.exists()
    assert 'data-apophenia-kind="cluster"' in response.text
    assert "SINGLE SOURCE" in response.text
    assert "MTGA Coach Development" in response.text
