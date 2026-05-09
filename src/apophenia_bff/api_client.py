from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from .config import ApopheniaConfig
from .daily_diagram import DailyDiagramService
from .host_runtime_client import HostRuntimeClient
from .limits import MAX_DOMAIN, MAX_REGISTER, MAX_SUMMARY, trunc
from .models import ObserveRequest, ObserveResponse


@dataclass(slots=True)
class ApopheniaApiClient:
    runtime: HostRuntimeClient
    config: ApopheniaConfig

    async def observe(self, request: ObserveRequest) -> ObserveResponse:
        domain = _domain_from_url(request.url)
        if _is_blocklisted(domain, self.config.filter.domain_blocklist):
            return ObserveResponse(stored=False, reason="blocklisted", nudge=False)
        try:
            classification = await self._classify(request)
        except (httpx.HTTPError, TimeoutError, RuntimeError, ValueError, TypeError, KeyError):
            return ObserveResponse(stored=False, reason="classifier_error", nudge=False)
        if classification["classification"] != "interesting":
            return ObserveResponse(stored=False, reason="administrative", nudge=False)

        summary = str(classification.get("summary") or "").strip()
        if not summary:
            return ObserveResponse(stored=False, reason="classifier_error", nudge=False)
        significance = _bounded_float(classification.get("significance"), default=0.0)
        register = str(classification.get("register") or request.content_register or "web").strip()[:MAX_REGISTER] or "web"
        await self.runtime.memory_write(
            scope="episodic_memory",
            session_id=f"apophenia.{_bff_local_date()}",
            key=f"obs.{uuid4()}",
            value=trunc(summary, MAX_SUMMARY),
            metadata={
                "domain": trunc(domain, MAX_DOMAIN),
                "register": register,
                "timestamp_utc": str(request.timestamp_utc or ""),
                "dwell_weight": float(request.dwell_weight),
                "significance": significance,
            },
        )
        nudge = bool(self.config.nudge.enabled and significance >= self.config.nudge.significance_threshold)
        return ObserveResponse(stored=True, reason="stored", nudge=nudge)

    async def generate_daily_diagram(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        result = await DailyDiagramService(runtime=self.runtime, config=self.config).generate_today()
        return {
            "date": result.date,
            "reason": result.reason,
            "diagram_produced": result.diagram_produced,
            "svg_path": result.svg_path,
            "evidence_path": result.evidence_path,
        }

    async def _classify(self, request: ObserveRequest) -> dict[str, Any]:
        result = await self.runtime.llm_generate(
            system_prompt=(
                "Classify browsing content for Apophenia. Return strict JSON with keys "
                "classification, summary, significance, and register. classification must be "
                "interesting or administrative. The summary must be LLM-derived and must not "
                "copy raw page text verbatim."
            ),
            user_message=json.dumps(
                {
                    "url": request.url,
                    "title": request.title,
                    "text": request.text[:10000],
                    "dwell_weight": request.dwell_weight,
                },
                ensure_ascii=False,
            ),
            max_tokens=512,
            temperature=0.0,
        )
        payload = _parse_classifier_payload(str(result.get("text") or ""))
        classification = str(payload.get("classification") or "").strip().lower()
        if classification not in {"interesting", "administrative"}:
            raise ValueError("classifier did not return an admitted classification")
        payload["classification"] = classification
        return payload


def _parse_classifier_payload(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError("classifier output was not JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("classifier output was not an object")
    return payload


def _domain_from_url(url: str) -> str:
    host = str(urlparse(url).hostname or "").strip().lower()
    return host.removeprefix("www.")


def _is_blocklisted(domain: str, blocklist: tuple[str, ...]) -> bool:
    normalized = domain.lower().strip()
    for blocked in blocklist:
        token = blocked.lower().strip().removeprefix("www.")
        if normalized == token or normalized.endswith(f".{token}"):
            return True
    return False


def _bounded_float(value: object, *, default: float) -> float:
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, parsed))


def _bff_local_date() -> str:
    from datetime import datetime

    return datetime.now().date().isoformat()
