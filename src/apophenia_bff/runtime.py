from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from .config import ApopheniaConfig
from .host_runtime_client import HostRuntimeClient
from .token_store import load_or_create_token


class HostRuntimeUnavailable(RuntimeError):
    """Raised when Orket host runtime cannot be reached."""


@dataclass(frozen=True, slots=True)
class PreparedRuntime:
    config: ApopheniaConfig
    token: str
    host_status: dict[str, Any]


StatusProbe = Callable[[HostRuntimeClient], Awaitable[dict[str, Any]]]


async def prepare_runtime(config: ApopheniaConfig, *, status_probe: StatusProbe | None = None) -> PreparedRuntime:
    await asyncio.to_thread(config.output.diagram_dir.mkdir, parents=True, exist_ok=True)
    token = await load_or_create_token(config.config_dir)
    client = HostRuntimeClient(
        config.orket.base_url,
        extension_id=config.orket.extension_id,
        api_key=config.orket.api_key,
        timeout_seconds=8.0,
    )
    probe = status_probe or _default_status_probe
    try:
        host_status = await probe(client)
    except httpx.HTTPError as exc:
        raise HostRuntimeUnavailable(f"Orket host runtime unreachable at {config.orket.base_url}: {exc}") from exc
    return PreparedRuntime(config=config, token=token, host_status=host_status)


async def _default_status_probe(client: HostRuntimeClient) -> dict[str, Any]:
    return await client.status()

