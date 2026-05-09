from __future__ import annotations

import argparse
import asyncio
import sys
import traceback

import uvicorn

from .config import ConfigError, load_config, with_bff_overrides
from .runtime import HostRuntimeUnavailable, prepare_runtime
from .server import create_app_from_runtime


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Start the Apophenia BFF.")
    parser.add_argument("--config", default="", help="Path to config TOML.")
    parser.add_argument("--host", default="", help="Override BFF bind host.")
    parser.add_argument("--port", type=int, default=0, help="Override BFF port.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config or None)
        config = with_bff_overrides(config, host=args.host or None, port=(args.port if args.port else None))
        runtime = asyncio.run(prepare_runtime(config))
        app = create_app_from_runtime(runtime)
        uvicorn.run(app, host=config.bff.host, port=config.bff.port)
        return 0
    except (ConfigError, HostRuntimeUnavailable) as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[CRITICAL ERROR] Apophenia BFF failed to start: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

