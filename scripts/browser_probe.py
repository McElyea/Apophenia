from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any


CHROME_CANDIDATES = [
    Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
    Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
    Path("C:/Program Files/Microsoft/Edge/Application/msedge.exe"),
    Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
]


def find_browser() -> Path:
    for path in CHROME_CANDIDATES:
        if path.exists():
            return path
    raise RuntimeError("Chrome or Edge executable not found.")


def run_dump(browser: Path, html_path: Path, *, budget_ms: int) -> str:
    args = [
        str(browser),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        f"--virtual-time-budget={budget_ms}",
        "--dump-dom",
        html_path.as_uri(),
    ]
    completed = subprocess.run(args, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "browser dump failed")
    return completed.stdout


def write_probe_files(tmp: Path, extension_root: Path) -> tuple[Path, Path]:
    extension_uri = extension_root.as_uri()
    newtab = tmp / "newtab_probe.html"
    content = tmp / "content_probe.html"
    newtab.write_text(newtab_html(extension_uri), encoding="utf-8")
    content.write_text(content_html(extension_uri), encoding="utf-8")
    return newtab, content


def newtab_html(extension_uri: str) -> str:
    return f"""<!doctype html><html><body>
<div id="status-dot"></div><div id="status-text"></div><div id="diagram"></div>
<script>
window.chrome = {{ runtime: {{ lastError: null, sendMessage(message, callback) {{
  if (message.type === "APOPHENIA_STATUS") callback({{ ok: true }});
  if (message.type === "APOPHENIA_TODAY_DIAGRAM") {{
    const svg = '<ns0:svg xmlns:ns0="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">' +
      '<ns0:script>alert(1)</' + 'ns0:script><ns0:a xlink:href="javascript:alert(2)" onclick="alert(3)">x</ns0:a>' +
      '<ns0:text>safe</ns0:text></ns0:svg>';
    callback({{ ok: true, payload: {{ svg }} }});
  }}
  if (message.type === "APOPHENIA_GENERATE_DIAGRAM") {{
    return;
  }}
}} }} }};
</script>
<script src="{extension_uri}/newtab.js"></script>
<script>
setTimeout(() => {{
  const diagram = document.getElementById("diagram");
  const rendered = diagram.firstElementChild;
  const html = diagram.innerHTML;
  const ok = html.includes("safe") && !html.toLowerCase().includes("script") &&
    !html.includes("javascript:") && !html.includes("onclick") &&
    !html.includes("ns0:") &&
    rendered && rendered.localName === "svg" && rendered.namespaceURI === "http://www.w3.org/2000/svg";
  document.body.setAttribute("data-newtab-sanitizer", ok ? "pass" : "fail");
}}, 200);
</script>
</body></html>"""


def content_html(extension_uri: str) -> str:
    return f"""<!doctype html><html><head><title>Probe</title></head><body>
<input id="focusTarget"><article><h1>Copper coil resonance</h1>
<p>The copper coil resonance article contains enough readable text for extraction and observation.</p></article>
<script>
const sentMessages = [];
let nudgeListener = null;
window.chrome = {{ runtime: {{ lastError: null, sendMessage(message) {{ sentMessages.push(message); }},
  onMessage: {{ addListener(listener) {{ nudgeListener = listener; }} }} }} }};
</script>
<script src="{extension_uri}/vendor/readability.js"></script>
<script src="{extension_uri}/content.js"></script>
<script>
setTimeout(() => {{
  const input = document.getElementById("focusTarget");
  input.focus();
  nudgeListener({{ type: "NUDGE" }});
  const blockedTransform = document.body.style.transform;
  input.blur();
  nudgeListener({{ type: "NUDGE" }});
  const firedTransform = document.body.style.transform;
  setTimeout(() => {{
    const cleanupTransform = document.body.style.transform;
    const cleanupTransition = document.body.style.transition;
    const observed = sentMessages.some(item => item && item.type === "APOPHENIA_OBSERVATION" &&
      item.payload && item.payload.text.includes("copper coil resonance"));
    const ok = blockedTransform === "" && firedTransform === "translateY(4px)" &&
      cleanupTransform === "" && cleanupTransition === "" && observed;
    document.body.setAttribute("data-content-nudge", ok ? "pass" : "fail");
    document.body.setAttribute("data-observed", observed ? "true" : "false");
    document.body.setAttribute("data-fired-transform", firedTransform);
  }}, 1100);
}}, 2600);
</script>
</body></html>"""


def probe_dom_scripts(browser: Path, extension_root: Path, tmp: Path) -> dict[str, Any]:
    newtab, content = write_probe_files(tmp, extension_root)
    newtab_dom = run_dump(browser, newtab, budget_ms=3000)
    content_dom = run_dump(browser, content, budget_ms=8000)
    return {
        "newtab_svg_sanitizer": 'data-newtab-sanitizer="pass"' in newtab_dom,
        "content_nudge": 'data-content-nudge="pass"' in content_dom,
        "content_observation": 'data-observed="true"' in content_dom,
        "nudge_transform_seen": 'data-fired-transform="translateY(4px)"' in content_dom,
    }


def probe_unpacked_extension(browser: Path, extension_root: Path, tmp: Path) -> dict[str, Any]:
    profile = tmp / "chrome-profile"
    args = [
        str(browser),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        f"--user-data-dir={profile}",
        "--remote-debugging-port=0",
        f"--disable-extensions-except={extension_root}",
        f"--load-extension={extension_root}",
        "about:blank",
    ]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port = wait_for_debug_port(profile)
        targets = read_json(f"http://127.0.0.1:{port}/json/list")
        extension_id = find_extension_id(targets)
        return {"unpacked_extension_loaded": bool(extension_id), "extension_id": extension_id}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def wait_for_debug_port(profile: Path) -> str:
    port_file = profile / "DevToolsActivePort"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if port_file.exists():
            return port_file.read_text(encoding="utf-8").splitlines()[0]
        time.sleep(0.25)
    raise RuntimeError("Chrome did not expose DevToolsActivePort.")


def read_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def find_extension_id(targets: Any) -> str:
    for target in list(targets or []):
        url = str(target.get("url") if isinstance(target, dict) else "")
        if target.get("type") == "service_worker" and url.startswith("chrome-extension://"):
            match = re.match(r"chrome-extension://([^/]+)/", url)
            return match.group(1) if match else ""
    return ""


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    extension_root = root / "extension"
    browser = find_browser()
    with tempfile.TemporaryDirectory(prefix="apophenia-browser-") as tmp_text:
        tmp = Path(tmp_text)
        payload = {
            "browser": str(browser),
            **probe_dom_scripts(browser, extension_root, tmp),
            **probe_unpacked_extension(browser, extension_root, tmp),
        }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
