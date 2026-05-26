from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LOOPBACK_HOSTS = {"127.0.0.1", "::1"}
LLM_PROVIDERS = {"", "ollama", "lmstudio", "openai_compat"}


class ConfigError(ValueError):
    """Raised when Apophenia configuration is invalid."""


@dataclass(frozen=True, slots=True)
class OutputConfig:
    diagram_dir: Path


@dataclass(frozen=True, slots=True)
class OrketConfig:
    base_url: str
    extension_id: str
    api_key: str


@dataclass(frozen=True, slots=True)
class BffConfig:
    host: str
    port: int
    allowed_extension_origin: str


@dataclass(frozen=True, slots=True)
class FilterConfig:
    domain_blocklist: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ScheduleConfig:
    min_browse_hours: int
    fixed_local_time: str
    rollover_behavior: str


@dataclass(frozen=True, slots=True)
class NudgeConfig:
    enabled: bool
    min_interval_seconds: int
    significance_threshold: float


@dataclass(frozen=True, slots=True)
class MemoryConfig:
    retention_days: int
    max_observations_per_day: int


@dataclass(frozen=True, slots=True)
class LlmConfig:
    provider: str = ""
    model: str = ""


@dataclass(frozen=True, slots=True)
class LocalFirstOverrideConfig:
    enabled: bool


@dataclass(frozen=True, slots=True)
class ApopheniaConfig:
    output: OutputConfig
    orket: OrketConfig
    bff: BffConfig
    filter: FilterConfig
    schedule: ScheduleConfig
    nudge: NudgeConfig
    memory: MemoryConfig
    local_first_override: LocalFirstOverrideConfig
    config_dir: Path
    llm: LlmConfig = field(default_factory=LlmConfig)


def load_config(path: str | Path | None = None, *, environ: Mapping[str, str] | None = None) -> ApopheniaConfig:
    env = environ if environ is not None else os.environ
    payload: dict[str, Any] = {}
    if path is not None and str(path).strip():
        config_path = Path(path).expanduser().resolve()
        if not config_path.exists():
            raise ConfigError(f"config file not found: {config_path}")
        try:
            payload = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"config file is not valid TOML: {config_path}") from exc
        if not isinstance(payload, dict):
            raise ConfigError("config root must be a table")

    config = ApopheniaConfig(
        output=OutputConfig(diagram_dir=_path(_section(payload, "output").get("diagram_dir"), "C:/source/DailyDiagram")),
        orket=OrketConfig(
            base_url=_text(_section(payload, "orket").get("base_url"), "http://127.0.0.1:8082"),
            extension_id=_text(_section(payload, "orket").get("extension_id"), "orket.apophenia"),
            api_key=_text(_section(payload, "orket").get("api_key"), ""),
        ),
        bff=BffConfig(
            host=_text(_section(payload, "bff").get("host"), "127.0.0.1"),
            port=_int(_section(payload, "bff").get("port"), 8090, field="bff.port"),
            allowed_extension_origin=_text(
                _section(payload, "bff").get("allowed_extension_origin"),
                "chrome-extension://YOUR_EXTENSION_ID",
            ),
        ),
        filter=FilterConfig(
            domain_blocklist=tuple(
                str(item).strip()
                for item in list(_section(payload, "filter").get("domain_blocklist") or ["mychart.com", "paylocity.com"])
                if str(item).strip()
            ),
        ),
        schedule=ScheduleConfig(
            min_browse_hours=_int(_section(payload, "schedule").get("min_browse_hours"), 6, field="schedule.min_browse_hours"),
            fixed_local_time=_text(_section(payload, "schedule").get("fixed_local_time"), "23:00"),
            rollover_behavior=_text(_section(payload, "schedule").get("rollover_behavior"), "next_open"),
        ),
        nudge=NudgeConfig(
            enabled=_bool(_section(payload, "nudge").get("enabled"), True),
            min_interval_seconds=_int(
                _section(payload, "nudge").get("min_interval_seconds"),
                300,
                field="nudge.min_interval_seconds",
            ),
            significance_threshold=_float(
                _section(payload, "nudge").get("significance_threshold"),
                0.6,
                field="nudge.significance_threshold",
            ),
        ),
        memory=MemoryConfig(
            retention_days=_int(_section(payload, "memory").get("retention_days"), 7, field="memory.retention_days"),
            max_observations_per_day=_int(
                _section(payload, "memory").get("max_observations_per_day"),
                50,
                field="memory.max_observations_per_day",
            ),
        ),
        llm=LlmConfig(
            provider=_text(_section(payload, "llm").get("provider"), ""),
            model=_text(_section(payload, "llm").get("model"), ""),
        ),
        local_first_override=LocalFirstOverrideConfig(
            enabled=_bool(_section(payload, "local_first_override").get("enabled"), False),
        ),
        config_dir=_resolve_config_dir(env),
    )
    validate_config(config)
    return config


def with_bff_overrides(config: ApopheniaConfig, *, host: str | None = None, port: int | None = None) -> ApopheniaConfig:
    bff = config.bff
    if host is not None and str(host).strip():
        bff = replace(bff, host=str(host).strip())
    if port is not None:
        bff = replace(bff, port=_validate_port(port, field="--port"))
    updated = replace(config, bff=bff)
    validate_config(updated)
    return updated


def validate_config(config: ApopheniaConfig) -> None:
    if config.bff.host not in LOOPBACK_HOSTS:
        raise ConfigError("bff.host must be 127.0.0.1 or ::1.")
    _validate_port(config.bff.port, field="bff.port")
    if not config.local_first_override.enabled:
        host = str(urlparse(config.orket.base_url).hostname or "").strip()
        if host not in LOOPBACK_HOSTS:
            raise ConfigError("orket.base_url host must be 127.0.0.1 or ::1 when local_first_override is disabled.")
    if not str(config.orket.extension_id or "").strip():
        raise ConfigError("orket.extension_id must be non-empty.")
    provider = str(config.llm.provider or "").strip().lower()
    if provider not in LLM_PROVIDERS:
        raise ConfigError("llm.provider must be empty, ollama, lmstudio, or openai_compat.")


def _section(payload: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = payload.get(name)
    if section is None:
        return {}
    if not isinstance(section, Mapping):
        raise ConfigError(f"{name} must be a table")
    return section


def _text(value: Any, default: str) -> str:
    if value is None:
        return default
    return str(value).strip()


def _int(value: Any, default: int, *, field: str) -> int:
    raw = default if value is None else value
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field} must be an integer") from exc


def _float(value: Any, default: float, *, field: str) -> float:
    raw = default if value is None else value
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field} must be a number") from exc


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    token = str(value).strip().lower()
    if token in {"1", "true", "yes", "on"}:
        return True
    if token in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"boolean value expected, got {value!r}")


def _path(value: Any, default: str) -> Path:
    return Path(_text(value, default)).expanduser()


def _validate_port(value: Any, *, field: str) -> int:
    port = _int(value, 0, field=field)
    if port < 1 or port > 65535:
        raise ConfigError(f"{field} must be between 1 and 65535")
    return port


def _resolve_config_dir(environ: Mapping[str, str]) -> Path:
    configured = str(environ.get("APOPHENIA_CONFIG_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser()
    local_app_data = str(environ.get("LOCALAPPDATA") or "").strip()
    if local_app_data:
        return Path(local_app_data) / "Apophenia"
    return Path.home() / ".apophenia"
