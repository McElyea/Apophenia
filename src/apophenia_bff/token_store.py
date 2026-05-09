from __future__ import annotations

import asyncio
import secrets
from pathlib import Path


async def load_or_create_token(config_dir: Path) -> str:
    token_path = config_dir / "bff.token"
    await asyncio.to_thread(token_path.parent.mkdir, parents=True, exist_ok=True)
    if await asyncio.to_thread(token_path.exists):
        token = await asyncio.to_thread(token_path.read_text, encoding="utf-8")
        normalized = token.strip()
        if normalized:
            return normalized
    token = secrets.token_urlsafe(32)
    await asyncio.to_thread(token_path.write_text, token, encoding="utf-8")
    return token
