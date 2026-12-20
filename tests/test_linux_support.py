"""Unit tests for Linux cross-platform support in bridge/server.py, bridge/cli.py, and scripts/linux/."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from bridge import cli as cli_mod
from bridge import mac_proc
from bridge import server as srv


# ---------------------------------------------------------------------------
# 1. bridge/mac_proc.py: find_browser_pids_from_ps on Linux commands
# ---------------------------------------------------------------------------


def test_find_browser_pids_from_ps_linux_browsers(tmp_path: Path) -> None:
    profiles_root = tmp_path / "profiles"
    target_profile = profiles_root / "default"
    other_profile = profiles_root / "work"
    target_profile.mkdir(parents=True)
    other_profile.mkdir(parents=True)

    ps_output = "\n".join(
        [
            f"1001 /usr/bin/google-chrome --user-data-dir={target_profile} --no-first-run",
            f"1002 /usr/bin/google-chrome --type=renderer --user-data-dir={target_profile}",
            f"1003 /usr/bin/chromium --user-data-dir={target_profile} --window-size=1280,900",
            f"1004 /opt/microsoft/msedge/msedge --user-data-dir={target_profile} --no-first-run",
            f"1005 /usr/bin/google-chrome --user-data-dir={other_profile}",
            "1006 /usr/bin/google-chrome --no-first-run",
            f"1007 /usr/bin/python3 -m bridge.server --user-data-dir={target_profile}",
            f"1008 /usr/bin/microsoft-edge --user-data-dir={target_profile} --no-first-run",
            f"1009 /usr/bin/brave-browser --user-data-dir={target_profile} --no-first-run",
            f"1010 /opt/brave.com/brave/brave --user-data-dir={target_profile} --no-first-run",
            f"1011 /usr/bin/firefox --profile {target_profile} --no-remote https://gemini.google.com/app",
            f"1012 /usr/bin/firefox --profile={target_profile} --no-remote",
            f"1013 /usr/bin/firefox -contentproc -childID 1 --profile {target_profile}",
            "1014 /usr/bin/firefox --no-remote",
            f"1015 /usr/bin/firefox --profile {other_profile} --no-remote",
        ]
    )

    pids_default = mac_proc.find_browser_pids_from_ps(ps_output, profile_dir=target_profile)
    assert pids_default == [1001, 1003, 1004, 1008, 1009, 1010, 1011, 1012]

    pids_all = mac_proc.find_browser_pids_from_ps(ps_output, profiles_root=profiles_root)
    assert pids_all == [1001, 1003, 1004, 1005, 1008, 1009, 1010, 1011, 1012, 1015]


def test_extract_user_data_dir_firefox_profile_spaces(tmp_path: Path) -> None:
    spaced = tmp_path / "my profiles" / "default"
    assert mac_proc.extract_user_data_dir(f'/usr/bin/firefox --profile "{spaced}" --no-remote') == str(spaced)
    assert mac_proc.extract_user_data_dir(f"/usr/bin/firefox --profile={spaced} https://gemini.google.com/app") == str(spaced)
    assert mac_proc.extract_user_data_dir("/usr/bin/google-chrome --profile-directory=Default") is None


# ---------------------------------------------------------------------------
# 2. bridge/server.py: /api/profiles/switch on Linux
# ---------------------------------------------------------------------------


def test_api_profiles_switch_linux_dispatches_shell_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_root = tmp_path / "repo"
    script = fake_root / "scripts" / "linux" / "switch-profile.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(srv, "PROJECT_ROOT", fake_root)
    monkeypatch.setattr(srv, "PROFILES_DIR", fake_root / "profiles")
    monkeypatch.setattr(srv, "CONFIG_PATH", fake_root / "config.json")
    monkeypatch.setattr(srv.sys, "platform", "linux")

    orig_cfg = dict(srv.state.config)
    monkeypatch.setattr(
        srv.state,
        "config",
        {
            **orig_cfg,
            "profiles": {
                "root_dir": str(fake_root / "profiles"),
                "active": "default",
                "items": {
                    "default": {"label": "Main"},
                    "work": {"label": "Work"},
                },
            },
        },
    )

    popen_calls: List[Dict[str, Any]] = []

    def fake_popen(cmd, **kwargs):
        popen_calls.append({"cmd": cmd, "kwargs": kwargs})
        return object()

    monkeypatch.setattr(srv.subprocess, "Popen", fake_popen)

    with TestClient(srv.app) as client:
        resp = client.post("/api/profiles/switch", json={"id": "work", "launch": True})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["launched"] is True

    assert len(popen_calls) == 1
    assert popen_calls[0]["cmd"] == ["bash", str(script), "--profile", "work", "--skip-config-write"]
    assert popen_calls[0]["kwargs"].get("start_new_session") is True
    assert "creationflags" not in popen_calls[0]["kwargs"]


# ---------------------------------------------------------------------------
# 3. bridge/server.py: /api/browser/visibility on Linux
# ---------------------------------------------------------------------------


def _setup_linux_visibility_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    profiles_root = tmp_path / "profiles"
    (profiles_root / "default").mkdir(parents=True)
    orig_cfg = dict(srv.state.config)
    monkeypatch.setattr(
        srv.state,
        "config",
        {
            **orig_cfg,
            "profiles": {
                "root_dir": str(profiles_root),
                "active": "default",
                "items": {"default": {"label": "Main"}},
            },
        },
    )
    monkeypatch.setattr(srv.sys, "platform", "linux")
    return profiles_root / "default"


def test_api_browser_visibility_linux_x11_xdotool_hide_and_show(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_linux_visibility_state(tmp_path, monkeypatch)
    monkeypatch.setattr(mac_proc, "list_macos_browser_pids", lambda **kw: [4321])
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(srv.shutil, "which", lambda name: "/usr/bin/xdotool" if name == "xdotool" else None)

    run_calls: List[List[str]] = []

    def fake_run(cmd, **kwargs):
        run_calls.append(list(cmd))
        if cmd[:3] == ["/usr/bin/xdotool", "search", "--pid"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="123456\n789012\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)

    with TestClient(srv.app) as client:
        resp_hide = client.post("/api/browser/visibility", json={"action": "hide"})
        assert resp_hide.status_code == 200
        assert resp_hide.json() == {"ok": True, "windows": 2, "hidden": True, "error": ""}

        resp_show = client.post("/api/browser/visibility", json={"action": "show"})
        assert resp_show.status_code == 200
        assert resp_show.json() == {"ok": True, "windows": 2, "hidden": False, "error": ""}

    assert ["/usr/bin/xdotool", "windowminimize", "123456"] in run_calls
    assert ["/usr/bin/xdotool", "windowminimize", "789012"] in run_calls
    assert ["/usr/bin/xdotool", "windowactivate", "123456"] in run_calls
    assert ["/usr/bin/xdotool", "windowactivate", "789012"] in run_calls


def test_api_browser_visibility_linux_wayland_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_linux_visibility_state(tmp_path, monkeypatch)
    monkeypatch.setattr(mac_proc, "list_macos_browser_pids", lambda **kw: [4321])
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.delenv("DISPLAY", raising=False)

    with TestClient(srv.app) as client:
        resp = client.post("/api/browser/visibility", json={"action": "hide"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert data["windows"] == 0
        assert data["hidden"] is False
        assert "Wayland" in data["error"]


def test_api_browser_visibility_linux_missing_tool_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_linux_visibility_state(tmp_path, monkeypatch)
    monkeypatch.setattr(mac_proc, "list_macos_browser_pids", lambda **kw: [4321])
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(srv.shutil, "which", lambda name: None)

    with TestClient(srv.app) as client:
        resp = client.post("/api/browser/visibility", json={"action": "hide"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert data["windows"] == 0
        assert data["hidden"] is False
        assert "xdotool" in data["error"] and "wmctrl" in data["error"]


# ---------------------------------------------------------------------------
# 4. bridge/cli.py: shutdown_all_processes & launch_companion_ui on Linux
# ---------------------------------------------------------------------------


def test_shutdown_all_processes_linux_runs_stop_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_root = tmp_path / "repo"
    stop_script = fake_root / "scripts" / "linux" / "stop-all.sh"
    stop_script.parent.mkdir(parents=True)
    stop_script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", fake_root)
    monkeypatch.setattr(cli_mod, "_SHUTDOWN_DONE", False)
    monkeypatch.setattr(cli_mod.sys, "platform", "linux")

    run_calls: List[Dict[str, Any]] = []

    def fake_run(cmd, **kwargs):
        run_calls.append({"cmd": cmd, "kwargs": kwargs})
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli_mod.subprocess, "run", fake_run)

    cli_mod.shutdown_all_processes()
    assert len(run_calls) == 1
    assert run_calls[0]["cmd"] == ["bash", str(stop_script)]
    assert run_calls[0]["kwargs"]["timeout"] == 6


def test_launch_companion_ui_linux_script_and_xdg_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_root = tmp_path / "repo"
    comp_script = fake_root / "scripts" / "linux" / "open-companion.sh"
    comp_script.parent.mkdir(parents=True)
    comp_script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", fake_root)
    monkeypatch.setattr(cli_mod.sys, "platform", "linux")

    popen_calls: List[List[str]] = []
    monkeypatch.setattr(cli_mod.subprocess, "Popen", lambda cmd, **kw: popen_calls.append(list(cmd)) or object())

    console = Console(record=True)
    cli_mod.launch_companion_ui(console, base_url="http://127.0.0.1:18765")
    assert popen_calls == [["bash", str(comp_script)]]

    comp_script.unlink()
    popen_calls.clear()
    cli_mod.launch_companion_ui(console, base_url="http://127.0.0.1:18765")
    assert popen_calls == [["xdg-open", "http://127.0.0.1:18765"]]


# ---------------------------------------------------------------------------
# 5. Shell syntax check (bash -n) on install.sh and scripts/linux/*.sh
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX bash path test")
def test_linux_shell_scripts_bash_syntax() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    scripts = [repo_root / "install.sh", *sorted((repo_root / "scripts" / "linux").glob("*.sh"))]
    assert len(scripts) == 9
    for script in scripts:
        proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, timeout=5)
        assert proc.returncode == 0, f"bash -n failed for {script}: {proc.stderr}"
