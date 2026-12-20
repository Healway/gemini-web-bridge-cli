"""Unit tests for macOS cross-platform support in bridge/server.py and bridge/cli.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from bridge import cli as cli_mod
from bridge import server as srv


# ---------------------------------------------------------------------------
# 1. bridge/server.py: open_local_path & /api/media/open on macOS
# ---------------------------------------------------------------------------


def test_open_local_path_macos_calls_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sample = tmp_path / "pic.png"
    sample.write_bytes(b"png")

    calls: List[Dict[str, Any]] = []

    def fake_popen(cmd, **kwargs):
        calls.append({"cmd": cmd, "kwargs": kwargs})
        return object()

    monkeypatch.setattr(srv.sys, "platform", "darwin")
    monkeypatch.setattr(srv.subprocess, "Popen", fake_popen)

    ok, err = srv.open_local_path(sample)
    assert ok is True
    assert err == ""
    assert len(calls) == 1
    assert calls[0]["cmd"] == ["open", str(sample)]
    assert calls[0]["kwargs"]["stdout"] == subprocess.DEVNULL
    assert calls[0]["kwargs"]["stderr"] == subprocess.DEVNULL


def test_api_media_open_uses_open_local_path_on_macos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = srv.MediaStore(tmp_path / "media")
    rec = store.save_bytes(b"\x89PNG\r\n\x1a\n", mime_type="image/png", source="gemini", alt="test")
    monkeypatch.setattr(srv.state, "media_store", store)
    monkeypatch.setattr(srv.sys, "platform", "darwin")

    opened: List[List[str]] = []
    monkeypatch.setattr(srv.subprocess, "Popen", lambda cmd, **kw: opened.append(cmd) or object())

    with TestClient(srv.app) as client:
        resp = client.post("/api/media/open", json={"filename": rec["filename"]})
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}
        assert opened == [["open", rec["path"]]]


# ---------------------------------------------------------------------------
# 2. bridge/server.py: /api/profiles/switch on macOS
# ---------------------------------------------------------------------------


def test_api_profiles_switch_macos_dispatches_shell_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_root = tmp_path / "repo"
    script = fake_root / "scripts" / "mac" / "switch-profile.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(srv, "PROJECT_ROOT", fake_root)
    monkeypatch.setattr(srv, "PROFILES_DIR", fake_root / "profiles")
    monkeypatch.setattr(srv, "CONFIG_PATH", fake_root / "config.json")
    monkeypatch.setattr(srv.sys, "platform", "darwin")

    # Ensure profile exists in state.config without mutating real repo config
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
# 3. bridge/server.py: /api/browser/visibility on macOS
# ---------------------------------------------------------------------------


def test_macos_browser_pid_filtering_strict_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    profile_dir = "/Users/alice/gemini-web-bridge-cli/profiles/default"
    ps_stdout = "\n".join(
        [
            "  101 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/Users/alice/Library/Application Support/Google/Chrome",
            f"  202 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --user-data-dir={profile_dir} --load-extension=/ext",
            f"  203 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --type=renderer --user-data-dir={profile_dir}",
            "  303 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --user-data-dir=/Users/alice/gemini-web-bridge-cli/profiles/work",
        ]
    )

    def fake_run(cmd, **kwargs):
        assert cmd == ["ps", "-ax", "-o", "pid=,command="]
        return subprocess.CompletedProcess(cmd, 0, stdout=ps_stdout, stderr="")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    assert srv._find_macos_browser_pids(profile_dir) == [202]


def test_api_browser_visibility_macos_success_and_accessibility_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles_dir = tmp_path / "profiles"
    (profiles_dir / "default").mkdir(parents=True)
    profile_dir = str((profiles_dir / "default").resolve())

    monkeypatch.setattr(srv, "PROFILES_DIR", profiles_dir)
    monkeypatch.setattr(srv.sys, "platform", "darwin")
    monkeypatch.setattr(srv.state, "config", {**srv.state.config, "profiles": {"active": "default", "items": {"default": {}}}})

    ps_stdout = f"  4242 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --user-data-dir={profile_dir} https://gemini.google.com/app\n"

    # Case A: Hide succeeds via osascript
    osascript_calls: List[List[str]] = []

    def fake_run_ok(cmd, **kwargs):
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, stdout=ps_stdout, stderr="")
        if cmd[0] == "osascript":
            osascript_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="COUNT=1;HIDDEN=true\n", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(srv.subprocess, "run", fake_run_ok)

    with TestClient(srv.app) as client:
        r_hide = client.post("/api/browser/visibility", json={"action": "hide"})
        assert r_hide.status_code == 200
        assert r_hide.json() == {"ok": True, "windows": 1, "hidden": True, "error": ""}
        assert len(osascript_calls) == 1
        assert "4242" in osascript_calls[0][2]

    # Case B: macOS Accessibility permission denied (-1719)
    def fake_run_denied(cmd, **kwargs):
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, stdout=ps_stdout, stderr="")
        if cmd[0] == "osascript":
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="execution error: System Events got an error: osascript is not allowed assistive access. (-1719)",
            )
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(srv.subprocess, "run", fake_run_denied)

    with TestClient(srv.app) as client:
        r_err = client.post("/api/browser/visibility", json={"action": "toggle"})
        assert r_err.status_code == 200
        body = r_err.json()
        assert body["ok"] is False
        assert body["windows"] == 0
        assert body["hidden"] is False
        assert "Accessibility" in body["error"] or "辅助功能" in body["error"]


# ---------------------------------------------------------------------------
# 4. bridge/cli.py: macOS shutdown_all_processes, launch_companion_ui & POSIX keys
# ---------------------------------------------------------------------------


def test_cli_shutdown_all_processes_macos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stop_sh = tmp_path / "scripts" / "mac" / "stop-all.sh"
    stop_sh.parent.mkdir(parents=True)
    stop_sh.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(cli_mod, "_SHUTDOWN_DONE", False)
    monkeypatch.setattr(cli_mod.sys, "platform", "darwin")

    calls: List[Dict[str, Any]] = []

    def fake_run(cmd, **kwargs):
        calls.append({"cmd": cmd, "kwargs": kwargs})
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli_mod.subprocess, "run", fake_run)

    cli_mod.shutdown_all_processes()
    assert len(calls) == 1
    assert calls[0]["cmd"] == ["bash", str(stop_sh)]
    assert "creationflags" not in calls[0]["kwargs"]


def test_cli_launch_companion_ui_macos_script_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    console = Console(record=True)
    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(cli_mod.sys, "platform", "darwin")

    calls: List[Dict[str, Any]] = []

    def fake_popen(cmd, **kwargs):
        calls.append({"cmd": cmd, "kwargs": kwargs})
        return object()

    monkeypatch.setattr(cli_mod.subprocess, "Popen", fake_popen)

    # 1) When open-companion.sh does not exist -> fallback to `open <base_url>`
    cli_mod.launch_companion_ui(console, base_url="http://127.0.0.1:18765")
    assert calls[-1]["cmd"] == ["open", "http://127.0.0.1:18765"]
    assert calls[-1]["kwargs"].get("start_new_session") is True

    # 2) When open-companion.sh exists -> dispatch bash script
    comp_sh = tmp_path / "scripts" / "mac" / "open-companion.sh"
    comp_sh.parent.mkdir(parents=True)
    comp_sh.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    cli_mod.launch_companion_ui(console, base_url="http://127.0.0.1:18765")
    assert calls[-1]["cmd"] == ["bash", str(comp_sh)]
    assert calls[-1]["kwargs"].get("start_new_session") is True


@pytest.mark.parametrize(
    ("seq_bytes", "expected"),
    [
        (b"\x1b[D", "prev"),
        (b"\x1b[A", "prev"),
        (b"\x1bOD", "prev"),
        (b"\x1bOA", "prev"),
        (b"\x1b[C", "next"),
        (b"\x1b[B", "next"),
        (b"\x1bOC", "next"),
        (b"\x1bOB", "next"),
        (b"\x1b", "exit"),  # Standalone Esc
        (b"\x14", "exit"),  # Ctrl+T
        (b"\r", "exit"),
        (b"\n", "exit"),
        (b"q", "exit"),
        (b"Q", "exit"),
        (b" ", "exit"),
        (b"x", "noop"),
    ],
)
def test_posix_trace_overlay_key_parsing(seq_bytes: bytes, expected: str) -> None:
    buf = bytearray(seq_bytes)

    def fake_read(_fd: int, n: int) -> bytes:
        chunk = bytes(buf[:n])
        del buf[:n]
        return chunk

    def fake_select(rlist, _wlist, _xlist, _timeout):
        return (rlist if len(buf) > 0 else [], [], [])

    action = cli_mod._parse_posix_trace_key(0, read_fn=fake_read, select_fn=fake_select)
    assert action == expected


# ---------------------------------------------------------------------------
# 5. Regression tests: strict process identity, stale PID reuse, port conflict,
#    spaces/prefix collisions, and AppleScript zero-window / -1743 feedback
# ---------------------------------------------------------------------------


def test_mac_proc_browser_matching_spaces_prefix_and_non_browser(tmp_path: Path) -> None:
    from bridge import mac_proc

    spaced_root = tmp_path / "my project" / "profiles"
    p_default = spaced_root / "default"
    p_default2 = spaced_root / "default2"
    p_work = spaced_root / "work"
    p_default.mkdir(parents=True)
    p_default2.mkdir(parents=True)
    p_work.mkdir(parents=True)

    ps_out = "\n".join(
        [
            "  100 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/Users/alice/Library/Application Support/Google/Chrome",
            f"  201 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --user-data-dir={p_default} --load-extension=/ext https://gemini.google.com/app",
            f"  202 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --user-data-dir={p_default2} --no-first-run",
            f"  203 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge --type=renderer --user-data-dir={p_default}",
            f"  204 /usr/bin/grep --user-data-dir={p_default}",
            f"  205 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir={p_work}",
        ]
    )

    assert mac_proc.find_browser_pids_from_ps(ps_out, profile_dir=p_default) == [201]
    assert mac_proc.find_browser_pids_from_ps(ps_out, profile_dir=p_default2) == [202]
    assert mac_proc.find_browser_pids_from_ps(ps_out, profiles_root=spaced_root) == [201, 202, 205]


def test_mac_proc_bridge_identity_rejects_unrelated_and_other_clone(tmp_path: Path) -> None:
    from bridge import mac_proc

    proj_a = tmp_path / "proj A"
    proj_b = tmp_path / "proj B"
    proj_a.mkdir()
    proj_b.mkdir()

    assert (
        mac_proc.is_project_bridge_process(
            9999,
            proj_a,
            cmdline="/usr/local/bin/python3 -m http.server 18765",
            cwd=str(proj_a),
            env_cmd="",
        )
        is False
    )

    assert (
        mac_proc.is_project_bridge_process(
            9998,
            proj_a,
            cmdline=f"{proj_b}/venv/bin/python -m bridge.server",
            cwd=str(proj_b),
            env_cmd=f"GEMINI_BRIDGE_ROOT={proj_b}",
        )
        is False
    )

    assert (
        mac_proc.is_project_bridge_process(
            9997,
            proj_a,
            cmdline=f"{proj_a}/venv/bin/python -m bridge.server",
            cwd="/tmp",
            env_cmd="",
        )
        is True
    )

    assert (
        mac_proc.is_project_bridge_process(
            9996,
            proj_a,
            cmdline="/usr/local/bin/python3 -m bridge.server",
            cwd="/tmp",
            env_cmd=f"PATH=/usr/bin GEMINI_BRIDGE_ROOT={proj_a.resolve()} HOME=/Users/test",
        )
        is True
    )


def test_api_browser_visibility_macos_zero_windows_and_automation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_root = tmp_path / "custom profiles"
    (custom_root / "default").mkdir(parents=True)
    profile_dir = str((custom_root / "default").resolve())

    monkeypatch.setattr(srv.sys, "platform", "darwin")
    monkeypatch.setattr(
        srv.state,
        "config",
        {
            **srv.state.config,
            "profiles": {
                "root_dir": str(custom_root),
                "active": "default",
                "items": {"default": {}},
            },
        },
    )

    ps_stdout = (
        f"  5151 /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge "
        f"--user-data-dir={profile_dir} https://gemini.google.com/app\n"
    )

    def fake_run_zero_win(cmd, **kwargs):
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, stdout=ps_stdout, stderr="")
        if cmd[0] == "osascript":
            return subprocess.CompletedProcess(cmd, 0, stdout="PROCS=1;COUNT=0;HIDDEN=false\n", stderr="")
        raise AssertionError(cmd)

    monkeypatch.setattr(srv.subprocess, "run", fake_run_zero_win)
    with TestClient(srv.app) as client:
        r0 = client.post("/api/browser/visibility", json={"action": "show"})
        assert r0.status_code == 200
        b0 = r0.json()
        assert b0["ok"] is False
        assert b0["windows"] == 0
        assert "window" in b0["error"].lower()

    def fake_run_1743(cmd, **kwargs):
        if cmd[0] == "ps":
            return subprocess.CompletedProcess(cmd, 0, stdout=ps_stdout, stderr="")
        if cmd[0] == "osascript":
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="execution error: Not authorized to send Apple events to System Events. (-1743)",
            )
        raise AssertionError(cmd)

    monkeypatch.setattr(srv.subprocess, "run", fake_run_1743)
    with TestClient(srv.app) as client:
        r1 = client.post("/api/browser/visibility", json={"action": "hide"})
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["ok"] is False
        assert "Automation" in b1["error"] or "自动化" in b1["error"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Real macOS shell script integration test")
def test_stop_bridge_sh_preserves_unrelated_pid_and_port_occupant(tmp_path: Path) -> None:
    """Real subprocess test on macOS: stale PID reuse + unrelated port occupant are NEVER killed."""
    import json
    import os
    import shutil

    fake_root = tmp_path / "bridge space test"
    (fake_root / "scripts" / "mac").mkdir(parents=True)
    (fake_root / "logs").mkdir(parents=True)
    (fake_root / "bridge").mkdir(parents=True)

    repo_root = Path(__file__).resolve().parent.parent
    shutil.copy(repo_root / "scripts" / "mac" / "stop-bridge.sh", fake_root / "scripts" / "mac" / "stop-bridge.sh")
    shutil.copy(repo_root / "bridge" / "mac_proc.py", fake_root / "bridge" / "mac_proc.py")
    (fake_root / "bridge" / "__init__.py").write_text("", encoding="utf-8")

    port = 19876
    (fake_root / "config.json").write_text(json.dumps({"host": "127.0.0.1", "port": port}), encoding="utf-8")

    unrelated_proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Also create a fake lsof shim in a temp bin dir to simulate port conflict without binding sockets
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    fake_lsof = fake_bin / "lsof"
    fake_lsof.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$*" == *"-tiTCP:' + str(port) + '"* ]]; then\n'
        f"  echo {unrelated_proc.pid}\n"
        "  exit 0\n"
        "fi\n"
        'exec /usr/sbin/lsof "$@"\n',
        encoding="utf-8",
    )
    fake_lsof.chmod(0o755)

    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')}"

    try:
        pid_file = fake_root / "logs" / "bridge.pid"
        pid_file.write_text(f"{unrelated_proc.pid}\n", encoding="utf-8")

        res = subprocess.run(
            ["bash", str(fake_root / "scripts" / "mac" / "stop-bridge.sh")],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert res.returncode == 0
        # Unrelated live Python process MUST stay alive!
        assert unrelated_proc.poll() is None
        # Stale pid file was cleaned up, and clear warnings were emitted
        assert not pid_file.exists()
        assert "does not belong to this project's bridge.server" in res.stderr
        assert f"Port {port} is occupied by an unrelated process" in res.stderr

        # Idempotent second run (no bridge.pid, still leaves port occupant untouched)
        res2 = subprocess.run(
            ["bash", str(fake_root / "scripts" / "mac" / "stop-bridge.sh")],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert res2.returncode == 0
        assert unrelated_proc.poll() is None
    finally:
        unrelated_proc.terminate()
        try:
            unrelated_proc.wait(timeout=3)
        except Exception:
            unrelated_proc.kill()


# ---------------------------------------------------------------------------
# 6. Regression tests: macOS drag-and-drop escaped paths & Unicode/Emoji widths
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX bash shell script test")
@pytest.mark.parametrize("script", ["stop-bridge.sh", "stop-all.sh"])
def test_macos_stop_timeout_never_forces_kill(tmp_path: Path, script: str) -> None:
    import os
    import shutil

    repo_root = Path(__file__).resolve().parent.parent
    scripts = tmp_path / "scripts" / "mac"
    scripts.mkdir(parents=True)
    for name in ("stop-bridge.sh", "stop-all.sh"):
        shutil.copy(repo_root / "scripts" / "mac" / name, scripts / name)
    (tmp_path / "bridge").mkdir()
    (tmp_path / "bridge" / "mac_proc.py").write_text(
        "import os, sys\n"
        "if os.environ.get('SIMULATED_EXIT'):\n    sys.exit(1)\n"
        "if sys.argv[1] == 'find-browser-pids':\n    print(12345, 23456)\n",
        encoding="utf-8",
    )
    (tmp_path / "logs").mkdir()
    pid_file = tmp_path / "logs" / "bridge.pid"
    if script == "stop-bridge.sh":
        pid_file.write_text("12345\n", encoding="utf-8")

    shell_env = tmp_path / "mock-shell.sh"
    shell_env.write_text(
        'kill() { printf "%s\\n" "$*" >> "$SIGNAL_LOG"; [[ "$*" != "-0 23456" ]]; }\n'
        'sleep() { return 0; }\n'
        'lsof() { return 0; }\n',
        encoding="utf-8",
    )
    signal_log = tmp_path / "signals.log"
    env = dict(os.environ, BASH_ENV=str(shell_env), SIGNAL_LOG=str(signal_log))
    result = subprocess.run(
        ["bash", str(scripts / script)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )

    delivered_signals = signal_log.read_text(encoding="utf-8").splitlines()
    expected_signals = ["-TERM 12345"]
    if script == "stop-all.sh":
        expected_signals.append("-TERM 23456")
        assert "Closed dedicated Gemini browser (PID 23456)." in result.stdout
    assert [sig for sig in delivered_signals if not sig.startswith("-0 ")] == expected_signals
    assert result.returncode == 1
    assert "Could not confirm" in result.stderr
    assert pid_file.exists() == (script == "stop-bridge.sh")
    if script == "stop-bridge.sh":
        retry = subprocess.run(
            ["bash", str(scripts / script)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env=dict(env, SIMULATED_EXIT="1"),
            timeout=10,
        )
        assert retry.returncode == 0
        assert not pid_file.exists()
        assert signal_log.read_text(encoding="utf-8").splitlines() == delivered_signals


def test_macos_drag_and_drop_escaped_paths_for_img_and_file(tmp_path: Path) -> None:
    from bridge.features.context_inject import expand_prompt_mentions
    from bridge.gemini_sse import parse_img_directives

    folder = tmp_path / "My Folder (1)"
    folder.mkdir()
    img_path = folder / "shot 1.png"
    img_path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    )
    txt_path = folder / "note (final).txt"
    txt_path.write_text("macOS drag drop ok\n", encoding="utf-8")

    # Simulate macOS Terminal drag-and-drop backslash escaping for spaces and parentheses
    esc_img = str(img_path).replace(" ", r"\ ").replace("(", r"\(").replace(")", r"\)")
    cleaned, imgs, errs = parse_img_directives(f"Check @img:{esc_img} now")
    assert not errs
    assert len(imgs) == 1
    assert imgs[0]["filename"] == "shot 1.png"
    assert cleaned == "Check now"

    esc_file = str(txt_path).replace(" ", r"\ ").replace("(", r"\(").replace(")", r"\)")
    res = expand_prompt_mentions(f"Read @file:{esc_file} please", cwd=tmp_path)
    assert not res.warnings
    assert len(res.injected_files) == 1
    assert "macOS drag drop ok" in res.prompt


def test_cli_unicode_emoji_and_box_drawing_cell_width() -> None:
    # Box-drawing '─' (U+2500) and '✦' (U+2726) are 1-cell wide, NOT 2-cell!
    assert cli_mod._visual_rows_for_line("─" * 40, cols=40) == 1
    assert cli_mod._visual_rows_for_line("✦ Thinking · 12s", cols=20) == 1

    # CJK (2 cells each) + Emoji (2 cells) should wrap accurately
    assert cli_mod._visual_rows_for_line("你好世界🚀", cols=10) == 1
    assert cli_mod._visual_rows_for_line("你好世界🚀!", cols=10) == 2

    # Truncation with Emoji + CJK should never exceed max_cols
    from rich.cells import cell_len

    truncated = cli_mod._truncate_for_cols("正在分析 🚀 macOS 窗口显隐逻辑与路径解析", max_cols=16)
    assert truncated.endswith("…")
    assert cell_len(truncated) <= 16
