from __future__ import annotations

MAX_SUMMARY = 2000
MAX_DOMAIN = 100
MAX_REGISTER = 20


def trunc(value: str, max_len: int) -> str:
    if len(value) > max_len:
        return value[: max_len - 1] + "…"
    return value

