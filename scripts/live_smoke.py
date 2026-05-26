from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx


OBSERVATIONS = [
    {
        "url": "https://fermentation-lab.example/copper-coil-resonance",
        "title": "Fermentation chamber resonance",
        "text": (
            "A maker note explores copper coil resonance inside a sourdough fermentation chamber. "
            "The phrase copper coil resonance bridges thermal control and microbial timing."
        ),
        "timestamp_utc": "2026-05-08T18:00:00Z",
        "dwell_weight": 0.9,
        "register": "web",
    },
    {
        "url": "https://garden-systems.example/irrigation-copper-coil-resonance",
        "title": "Irrigation sensor repair",
        "text": (
            "A garden irrigation repair article describes copper coil resonance as a way to sense "
            "water flow changes without adding powered electronics at the valve."
        ),
        "timestamp_utc": "2026-05-08T19:00:00Z",
        "dwell_weight": 0.8,
        "register": "web",
    },
    {
        "url": "https://synth-archive.example/service-notes-copper-coil-resonance",
        "title": "Vintage synth service note",
        "text": (
            "A vintage synthesizer service note explains copper coil resonance around an oscillator "
            "board and uses copper coil resonance for tuning drift."
        ),
        "timestamp_utc": "2026-05-08T20:00:00Z",
        "dwell_weight": 0.85,
        "register": "web",
    },
]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Apophenia live Orket/BFF smoke proof.")
    parser.add_argument("--orket-root", default="C:/Source/Orket")
    parser.add_argument("--orket-port", type=int, default=18082)
    parser.add_argument("--bff-port", type=int, default=18090)
    parser.add_argument("--api-key", default="apophenia-live-key")
    parser.add_argument("--provider", default="", help="Optional LLM provider override: ollama, lmstudio, or openai_compat.")
    parser.add_argument("--model", default="", help="Optional LLM model override.")
    return parser


def start_process(args: list[str], *, cwd: Path, env: dict[str, str], stdout: Path, stderr: Path) -> subprocess.Popen[str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        args,
        cwd=str(cwd),
        env=env,
        stdout=stdout.open("w", encoding="utf-8"),
        stderr=stderr.open("w", encoding="utf-8"),
        text=True,
        creationflags=creationflags,
    )


def wait_json(client: httpx.Client, url: str, *, headers: dict[str, str] | None = None, timeout_s: float = 40.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last_error = ""
    while time.monotonic() < deadline:
        try:
            response = client.get(url, headers=headers)
            response.raise_for_status()
            payload = response.json()
            return payload if isinstance(payload, dict) else {"payload": payload}
        except (httpx.HTTPError, ValueError) as exc:
            last_error = str(exc)
            time.sleep(0.5)
    raise RuntimeError(f"timed out waiting for {url}: {last_error}")


def write_config(
    path: Path,
    *,
    diagram_dir: Path,
    extension_id: str,
    api_key: str,
    orket_port: int,
    bff_port: int,
    provider: str,
    model: str,
) -> None:
    provider_value = json.dumps(str(provider or ""))
    model_value = json.dumps(str(model or ""))
    path.write_text(
        f"""
[output]
diagram_dir = "{diagram_dir.as_posix()}"

[orket]
base_url = "http://127.0.0.1:{orket_port}"
extension_id = "{extension_id}"
api_key = "{api_key}"

[bff]
host = "127.0.0.1"
port = {bff_port}
allowed_extension_origin = "chrome-extension://test-extension"

[filter]
domain_blocklist = ["mychart.com", "paylocity.com"]

[nudge]
enabled = true
min_interval_seconds = 300
significance_threshold = 0.6

[memory]
retention_days = 7
max_observations_per_day = 50

[llm]
provider = {provider_value}
model = {model_value}

[local_first_override]
enabled = false
""".strip(),
        encoding="utf-8",
    )


def run_smoke(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    orket_root = Path(args.orket_root).resolve()
    extension_id = f"orket.apophenia.live_smoke.{int(time.time())}"
    with tempfile.TemporaryDirectory(prefix="apophenia-live-") as tmp_text:
        tmp = Path(tmp_text)
        config_dir = tmp / "config"
        diagram_dir = tmp / "diagrams"
        config_dir.mkdir()
        diagram_dir.mkdir()
        config_path = tmp / "config.toml"
        write_config(
            config_path,
            diagram_dir=diagram_dir,
            extension_id=extension_id,
            api_key=args.api_key,
            orket_port=args.orket_port,
            bff_port=args.bff_port,
            provider=str(args.provider or ""),
            model=str(args.model or ""),
        )
        return run_process_smoke(args, root, orket_root, config_path, config_dir, tmp, extension_id)


def run_process_smoke(
    args: argparse.Namespace,
    root: Path,
    orket_root: Path,
    config_path: Path,
    config_dir: Path,
    tmp: Path,
    extension_id: str,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["ORKET_DISABLE_SANDBOX"] = "1"
    env["ORKET_API_KEY"] = args.api_key
    orket = start_process(
        [sys.executable, "server.py", "--host", "127.0.0.1", "--port", str(args.orket_port), "--profile", "safe"],
        cwd=orket_root,
        env=env,
        stdout=tmp / "orket.out.log",
        stderr=tmp / "orket.err.log",
    )
    bff: subprocess.Popen[str] | None = None
    try:
        with httpx.Client(timeout=90.0) as client:
            headers_orket = {"X-API-Key": args.api_key}
            runtime_status = wait_json(
                client,
                f"http://127.0.0.1:{args.orket_port}/v1/extensions/{extension_id}/runtime/status",
                headers=headers_orket,
            )
            bff_env = env | {"APOPHENIA_CONFIG_DIR": str(config_dir)}
            bff = start_process(
                [sys.executable, "-m", "apophenia_bff", "--config", str(config_path), "--port", str(args.bff_port)],
                cwd=root,
                env=bff_env,
                stdout=tmp / "bff.out.log",
                stderr=tmp / "bff.err.log",
            )
            bootstrap = wait_json(client, f"http://127.0.0.1:{args.bff_port}/bootstrap/token")
            return exercise_bff(client, args, extension_id, runtime_status, bootstrap)
    finally:
        stop_process(bff)
        stop_process(orket)


def exercise_bff(
    client: httpx.Client,
    args: argparse.Namespace,
    extension_id: str,
    runtime_status: dict[str, Any],
    bootstrap: dict[str, Any],
) -> dict[str, Any]:
    headers_bff = {"X-Apophenia-Token": str(bootstrap.get("token") or "")}
    observe_results = [
        client.post(
            f"http://127.0.0.1:{args.bff_port}/observe",
            headers=headers_bff,
            json=observation,
        ).json()
        for observation in OBSERVATIONS
    ]
    today = datetime.now().date().isoformat()
    headers_orket = {"X-API-Key": args.api_key}
    memory = client.post(
        f"http://127.0.0.1:{args.orket_port}/v1/extensions/{extension_id}/runtime/memory/query",
        headers=headers_orket,
        json={"scope": "episodic_memory", "session_id": f"apophenia.{today}", "query": "", "limit": 10},
    ).json()
    diagram = client.post(f"http://127.0.0.1:{args.bff_port}/diagram/generate", headers=headers_bff, json={}).json()
    evidence_path = Path(str(diagram.get("evidence_path") or ""))
    evidence = json.loads(evidence_path.read_text(encoding="utf-8")) if evidence_path.exists() else {}
    return {
        "runtime_model_available": bool(runtime_status.get("model_available")),
        "configured_provider": str(args.provider or ""),
        "configured_model": str(args.model or ""),
        "observe_reasons": [item.get("reason") for item in observe_results],
        "observe_stored_count": sum(1 for item in observe_results if item.get("stored") is True),
        "memory_records": len(memory.get("records") or []),
        "diagram_reason": diagram.get("reason"),
        "diagram_produced": bool(diagram.get("diagram_produced")),
        "svg_exists": Path(str(diagram.get("svg_path") or "")).exists(),
        "evidence_exists": bool(evidence),
        "evidence_reason": evidence.get("reason"),
        "atom_check_failures": evidence.get("atom_check_failures"),
        "verifier_result": evidence.get("verifier_result"),
    }


def stop_process(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def main() -> int:
    payload = run_smoke(build_parser().parse_args())
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
