from __future__ import annotations

from pathlib import Path

import pytest

from apophenia_bff.config import load_config
from apophenia_bff.host_runtime_client import HostRuntimeClient
from apophenia_bff.runtime import prepare_runtime


@pytest.mark.integration
async def test_prepare_runtime_creates_output_and_persists_token(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    output_dir = tmp_path / "diagrams"
    output_dir_text = str(output_dir).replace("\\", "/")
    config_path.write_text(
        f"""
[output]
diagram_dir = "{output_dir_text}"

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
    config = load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})

    async def fake_status(_client: HostRuntimeClient) -> dict[str, object]:
        return {"ok": True}

    first = await prepare_runtime(config, status_probe=fake_status)
    second = await prepare_runtime(config, status_probe=fake_status)

    assert output_dir.exists()
    assert first.token == second.token
    assert (tmp_path / "config_dir" / "bff.token").exists()
