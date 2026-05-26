from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.mark.unit
def test_extension_manifest_phase0_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "extension" / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert manifest["background"]["service_worker"] == "background.js"
    assert manifest["content_scripts"][0]["js"] == ["vendor/readability.js", "content.js"]
    assert "chrome_url_overrides" not in manifest
    assert manifest["action"]["default_title"] == "Open Apophenia"
    assert manifest["content_security_policy"]["extension_pages"] == (
        "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
        "connect-src http://127.0.0.1:8090 http://[::1]:8090"
    )


@pytest.mark.unit
def test_extension_dependency_pinned() -> None:
    root = Path(__file__).resolve().parents[1]
    package_json = json.loads((root / "extension" / "package.json").read_text(encoding="utf-8"))

    assert package_json["dependencies"]["@mozilla/readability"] == "0.6.0"
    assert package_json["scripts"]["bundle"] == "node scripts/bundle.js"


@pytest.mark.unit
def test_extension_alarm_hooks_are_wired() -> None:
    root = Path(__file__).resolve().parents[1]
    background = (root / "extension" / "background.js").read_text(encoding="utf-8")

    assert 'const DAILY_JOB_ALARM = "apophenia.daily_job"' in background
    assert 'const RETENTION_PURGE_ALARM = "apophenia.retention_purge"' in background
    assert "chrome.action.onClicked.addListener" in background
    assert 'chrome.runtime.getURL("newtab.html")' in background
    assert '"APOPHENIA_GENERATE_DIAGRAM"' in background
    assert "chrome.alarms.onAlarm.addListener" in background
    assert 'alarm.name === DAILY_JOB_ALARM' in background
    assert 'alarm.name === RETENTION_PURGE_ALARM' in background
