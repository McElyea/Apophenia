from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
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
        page_key = _page_key(request.url)
        content_hash = _content_hash(request.text)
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
                "page_key": page_key,
                "content_hash": content_hash,
                "title": request.title,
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

    async def models(self, *, provider: str = "ollama") -> dict[str, Any]:
        payload = await self.runtime.models(provider=provider)
        payload.pop("extension_id", None)
        return payload

    async def _classify(self, request: ObserveRequest) -> dict[str, Any]:
        result = await self.runtime.llm_generate(
            system_prompt=(
                "Classify browsing content for Apophenia. Return strict JSON with keys "
                "classification, summary, significance, and register. classification must be "
                "interesting or administrative. The summary must be LLM-derived and must not "
                "copy raw page text verbatim. Make summary a concrete 10-18 word observation, "
                "and avoid filler openings like 'the content discusses'."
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
            provider=self.config.llm.provider,
            model=self.config.llm.model,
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


def _page_key(url: str) -> str:
    parsed = urlparse(url)
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower().removeprefix("www.")
    port = f":{parsed.port}" if parsed.port else ""
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    allowed_query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_QUERY_KEYS and not key.lower().startswith("utm_")
    ]
    query = urlencode(sorted(allowed_query))
    return urlunparse((scheme, f"{host}{port}", path, "", query, ""))


def _content_hash(text: str) -> str:
    normalized = " ".join(text.split())
    return sha256(normalized.encode("utf-8")).hexdigest()[:16]


_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
}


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
