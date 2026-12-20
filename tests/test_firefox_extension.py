"""Tests for Firefox MV3 extension manifest, background script guards, and build script."""

import json
import os
import pytest
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "extension"
MANIFEST_CHROME = EXT_DIR / "manifest.json"
MANIFEST_FIREFOX = EXT_DIR / "manifest.firefox.json"
SERVICE_WORKER = EXT_DIR / "src" / "background" / "service-worker.js"
BRIDGE_WS = EXT_DIR / "src" / "background" / "bridge-ws.js"
BUILD_SCRIPT = ROOT / "scripts" / "build-firefox-ext.sh"
GITIGNORE = ROOT / ".gitignore"


def test_firefox_manifest_structure():
    assert MANIFEST_FIREFOX.is_file(), "extension/manifest.firefox.json must exist"
    chrome_data = json.loads(MANIFEST_CHROME.read_text(encoding="utf-8"))
    ff_data = json.loads(MANIFEST_FIREFOX.read_text(encoding="utf-8"))

    assert ff_data.get("manifest_version") == 3
    assert "minimum_chrome_version" not in ff_data

    gecko = ff_data.get("browser_specific_settings", {}).get("gecko", {})
    assert gecko.get("id") == "gemini-web-bridge@local"
    assert gecko.get("strict_min_version") == "128.0"

    bg = ff_data.get("background", {})
    assert "service_worker" not in bg
    assert bg.get("scripts") == [
        "src/shared/config.js",
        "src/shared/bridge-bootstrap.js",
        "src/background/service-worker.js",
        "src/background/bridge-ws.js",
    ]

    for key in (
        "name",
        "version",
        "description",
        "permissions",
        "host_permissions",
        "optional_host_permissions",
        "content_scripts",
        "action",
        "options_ui",
        "icons",
        "commands",
    ):
        assert ff_data.get(key) == chrome_data.get(key), f"Mismatch for {key}"


def test_import_scripts_are_guarded():
    for js_path in (SERVICE_WORKER, BRIDGE_WS):
        text = js_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        for idx, line in enumerate(lines):
            if "importScripts(" in line:
                context = "\n".join(lines[max(0, idx - 2) : idx + 1])
                assert re.search(
                    r"typeof\s+importScripts\s*===\s*['\"]function['\"]", context
                ), f"Unguarded importScripts in {js_path.name}:{idx + 1}"


def test_background_js_syntax():
    for js_path in (SERVICE_WORKER, BRIDGE_WS):
        res = subprocess.run(
            ["node", "--check", str(js_path)],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"Syntax error in {js_path}: {res.stderr}"


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell script execution test")
def test_build_firefox_ext_script():
    assert BUILD_SCRIPT.is_file(), "scripts/build-firefox-ext.sh must exist"
    assert os.access(BUILD_SCRIPT, os.X_OK), "scripts/build-firefox-ext.sh must be executable"

    with tempfile.TemporaryDirectory() as tmpdir:
        out_dir = Path(tmpdir) / "extension-firefox"
        res = subprocess.run(
            [str(BUILD_SCRIPT), str(out_dir)],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"build-firefox-ext.sh failed: {res.stderr}"
        assert out_dir.is_dir()
        assert not (out_dir / "manifest.firefox.json").exists()

        built_manifest = out_dir / "manifest.json"
        assert built_manifest.is_file()
        data = json.loads(built_manifest.read_text(encoding="utf-8"))
        assert data.get("manifest_version") == 3
        assert "minimum_chrome_version" not in data
        assert "gecko" in data.get("browser_specific_settings", {})
        assert "scripts" in data.get("background", {})
        assert "service_worker" not in data.get("background", {})

        for script_rel in data["background"]["scripts"]:
            assert (out_dir / script_rel).is_file(), f"Missing built background script: {script_rel}"


def test_gitignore_ignores_firefox_build():
    content = GITIGNORE.read_text(encoding="utf-8")
    assert "extension-firefox/" in content
