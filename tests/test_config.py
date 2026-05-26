from __future__ import annotations

from pathlib import Path

import pytest

from apophenia_bff.config import ConfigError, load_config, with_bff_overrides


def _write_config(path: Path, *, extra: str = "") -> None:
    path.write_text(
        """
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

[local_first_override]
enabled = false
""".format(diagram_dir=str(path.parent / "diagrams").replace("\\", "/"))
        + extra,
        encoding="utf-8",
    )


@pytest.mark.unit
def test_load_config_accepts_loopback_defaults(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    _write_config(config_path)

    config = load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})

    assert config.bff.host == "127.0.0.1"
    assert config.bff.port == 8090
    assert config.orket.base_url == "http://127.0.0.1:8082"
    assert config.llm.provider == ""
    assert config.llm.model == ""
    assert config.config_dir == tmp_path / "config_dir"


@pytest.mark.unit
def test_load_config_accepts_llm_provider_and_model(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    _write_config(
        config_path,
        extra="""

[llm]
provider = "lmstudio"
model = "qwen3-14b"
""",
    )

    config = load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})

    assert config.llm.provider == "lmstudio"
    assert config.llm.model == "qwen3-14b"


@pytest.mark.unit
def test_load_config_rejects_unknown_llm_provider(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    _write_config(
        config_path,
        extra="""

[llm]
provider = "remote-cloud"
model = "demo"
""",
    )

    with pytest.raises(ConfigError, match="llm.provider"):
        load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})


@pytest.mark.unit
def test_bff_host_must_be_loopback(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    _write_config(config_path)
    config = load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})

    with pytest.raises(ConfigError, match="bff.host"):
        with_bff_overrides(config, host="0.0.0.0")


@pytest.mark.unit
def test_localhost_orket_url_rejected_without_override(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[output]
diagram_dir = "{diagram_dir}"

[orket]
base_url = "http://localhost:8082"
extension_id = "orket.apophenia"
api_key = ""

[bff]
host = "127.0.0.1"
port = 8090
allowed_extension_origin = "chrome-extension://test-extension"

[local_first_override]
enabled = false
""".format(diagram_dir=str(tmp_path / "diagrams").replace("\\", "/")),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="orket.base_url"):
        load_config(config_path, environ={"APOPHENIA_CONFIG_DIR": str(tmp_path / "config_dir")})
