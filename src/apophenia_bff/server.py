from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from .api_client import ApopheniaApiClient
from .config import ApopheniaConfig, load_config
from .daily_diagram import upgrade_legacy_diagram_svg
from .host_runtime_client import HostRuntimeClient
from .models import ObserveRequest, ObserveResponse
from .runtime import PreparedRuntime

LOOPBACK_CLIENTS = {"127.0.0.1", "::1"}


@dataclass(frozen=True, slots=True)
class AppState:
    config: ApopheniaConfig
    token: str
    host_status: dict[str, Any]
    api_client: ApopheniaApiClient


def create_app(
    *,
    config: ApopheniaConfig | None = None,
    token: str = "",
    host_status: dict[str, Any] | None = None,
    api_client: ApopheniaApiClient | None = None,
) -> FastAPI:
    resolved_config = config or load_config()
    resolved_api_client = api_client or ApopheniaApiClient(
        runtime=HostRuntimeClient(
            resolved_config.orket.base_url,
            extension_id=resolved_config.orket.extension_id,
            api_key=resolved_config.orket.api_key,
        ),
        config=resolved_config,
    )
    state = AppState(
        config=resolved_config,
        token=str(token or ""),
        host_status=dict(host_status or {}),
        api_client=resolved_api_client,
    )
    app = FastAPI(title="Apophenia BFF", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[resolved_config.bff.allowed_extension_origin],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Apophenia-Token"],
    )
    app.state.apophenia = state
    _register_auth(app, state)
    _register_config_routes(app, state)
    _register_observe_routes(app, state)
    _register_diagram_routes(app, state)
    _register_model_routes(app, state)
    _register_status_route(app, state)
    return app


def _register_auth(app: FastAPI, state: AppState) -> None:
    @app.middleware("http")
    async def token_auth(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.url.path == "/bootstrap/token":
            return await call_next(request)
        provided = request.headers.get("X-Apophenia-Token", "")
        if not state.token or not secrets.compare_digest(provided, state.token):
            return JSONResponse(status_code=401, content={"ok": False, "error": "unauthorized"})
        return await call_next(request)

    @app.get("/bootstrap/token")
    async def bootstrap_token(request: Request) -> dict[str, str]:
        if _client_host(request) not in LOOPBACK_CLIENTS:
            raise HTTPException(status_code=403, detail={"ok": False, "error": "loopback_required"})
        return {"token": state.token}


def _register_config_routes(app: FastAPI, state: AppState) -> None:
    @app.get("/config")
    async def config_endpoint() -> dict[str, Any]:
        return {
            "nudge": {
                "enabled": state.config.nudge.enabled,
                "min_interval_seconds": state.config.nudge.min_interval_seconds,
                "significance_threshold": state.config.nudge.significance_threshold,
            },
            "memory": {
                "retention_days": state.config.memory.retention_days,
                "max_observations_per_day": state.config.memory.max_observations_per_day,
            },
            "llm": {
                "provider": state.config.llm.provider,
                "model": state.config.llm.model,
            },
        }


def _register_observe_routes(app: FastAPI, state: AppState) -> None:
    @app.post("/observe")
    async def observe(req: ObserveRequest) -> dict[str, Any]:
        result: ObserveResponse = await state.api_client.observe(req)
        return result.model_dump()


def _register_diagram_routes(app: FastAPI, state: AppState) -> None:
    @app.post("/diagram/generate")
    async def diagram_generate() -> dict[str, Any]:
        return await state.api_client.generate_daily_diagram()

    @app.get("/diagram/today")
    async def diagram_today() -> FileResponse:
        path = state.config.output.diagram_dir / f"{datetime.now().date().isoformat()}.svg"
        if not await asyncio.to_thread(path.exists):
            raise HTTPException(status_code=404, detail={"ok": False, "error": "diagram_not_found"})
        await asyncio.to_thread(upgrade_legacy_diagram_svg, state.config.output.diagram_dir, path.stem)
        if not await asyncio.to_thread(path.exists):
            raise HTTPException(status_code=404, detail={"ok": False, "error": "diagram_not_found"})
        return FileResponse(path, media_type="image/svg+xml")


def _register_model_routes(app: FastAPI, state: AppState) -> None:
    @app.get("/models")
    async def models(provider: str = "ollama") -> dict[str, Any]:
        return await state.api_client.models(provider=provider)


def _register_status_route(app: FastAPI, state: AppState) -> None:
    @app.get("/status")
    async def status() -> dict[str, Any]:
        return {
            "ok": True,
            "extension_id": state.config.orket.extension_id,
            "bff": {
                "host": state.config.bff.host,
                "port": state.config.bff.port,
            },
            "orket": state.host_status,
        }


def create_app_from_runtime(runtime: PreparedRuntime) -> FastAPI:
    return create_app(config=runtime.config, token=runtime.token, host_status=runtime.host_status)


def _client_host(request: Request) -> str:
    if request.client is None:
        return ""
    return str(request.client.host or "").strip()
