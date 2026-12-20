"""Unit tests for v1.3.0 update checker, safe /update upgrader, and extension version sync."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from bridge import cli as cli_mod
from bridge import server as srv
from bridge.features.router import FeatureRouter
from bridge.features.updater import (
    APP_VERSION,
    MIN_EXTENSION_VERSION,
    check_for_updates,
    is_extension_outdated,
    is_newer_version,
    parse_semver,
    read_cached_update_status,
    run_safe_update,
)


def test_semver_parsing_and_comparison() -> None:
    assert parse_semver("v1.3.0") == (1, 3, 0)
    assert parse_semver("1.3.7-bridge") == (1, 3, 7)
    assert parse_semver("") == ()
    assert is_newer_version("v1.3.1", "1.3.0") is True
    assert is_newer_version("v1.3.0", "1.3.0") is False
    assert is_newer_version("v1.2.9", "1.3.0") is False
    assert is_newer_version("v2.0.0", "1.9.9") is True

    assert is_extension_outdated("1.3.3-bridge", "1.3.7") is True
    assert is_extension_outdated("1.3.7-bridge", "1.3.7") is False
    assert is_extension_outdated("1.4.0-bridge", "1.3.7") is False
    assert is_extension_outdated("", "1.3.7") is False


def test_update_check_caching_and_opt_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[str] = []
    clock = [1000.0]

    def fake_fetch(url: str, timeout_s: float) -> Dict[str, Any]:
        calls.append(url)
        return {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/Krittof/gemini-web-bridge-cli/releases/tag/v9.9.9",
            "name": "v9.9.9 Test Release",
        }

    # 1. Opt-out via config.json makes zero network calls
    res_cfg_off = check_for_updates(
        tmp_path,
        current_version="1.3.0",
        config={"check_updates": False},
        fetch_fn=fake_fetch,
        now_fn=lambda: clock[0],
    )
    assert res_cfg_off.disabled is True
    assert res_cfg_off.has_update is False
    assert calls == []

    # 2. Opt-out via env var makes zero network calls
    monkeypatch.setenv("GWB_NO_UPDATE_CHECK", "1")
    res_env_off = check_for_updates(
        tmp_path,
        current_version="1.3.0",
        fetch_fn=fake_fetch,
        now_fn=lambda: clock[0],
    )
    assert res_env_off.disabled is True
    assert calls == []
    monkeypatch.delenv("GWB_NO_UPDATE_CHECK", raising=False)

    # 3. Cold fetch caches result in logs/update_check.json
    res1 = check_for_updates(
        tmp_path,
        current_version="1.3.0",
        fetch_fn=fake_fetch,
        now_fn=lambda: clock[0],
    )
    assert res1.has_update is True
    assert res1.latest_version == "9.9.9"
    assert res1.from_cache is False
    assert len(calls) == 1
    assert (tmp_path / "logs" / "update_check.json").exists()

    # 4. Within 24h TTL -> served from cache without calling fetch_fn again
    clock[0] += 3600.0
    res2 = check_for_updates(
        tmp_path,
        current_version="1.3.0",
        fetch_fn=fake_fetch,
        now_fn=lambda: clock[0],
    )
    assert res2.from_cache is True
    assert res2.has_update is True
    assert len(calls) == 1

    # 5. Force refresh bypasses cache
    res3 = check_for_updates(
        tmp_path,
        current_version="1.3.0",
        force=True,
        fetch_fn=fake_fetch,
        now_fn=lambda: clock[0],
    )
    assert res3.from_cache is False
    assert len(calls) == 2

    # 6. Offline / error falls back silently to cached result
    def broken_fetch(_url: str, _timeout: float) -> Dict[str, Any]:
        raise OSError("network offline")

    clock[0] += 100_000.0
    res4 = check_for_updates(
        tmp_path,
        current_version="1.3.0",
        fetch_fn=broken_fetch,
        now_fn=lambda: clock[0],
    )
    assert res4.from_cache is True
    assert res4.latest_version == "9.9.9"


def test_run_safe_update_refuses_dirty_tree_and_handles_clean_ff(tmp_path: Path) -> None:
    # 1. Non-git dir fails gracefully
    r_no_git = run_safe_update(tmp_path)
    assert r_no_git.ok is False
    assert "Git" in r_no_git.message

    (tmp_path / ".git").mkdir()

    # 2. Dirty tracked file refuses to overwrite
    def dirty_runner(cmd: List[str], cwd: Path, timeout: int) -> Tuple[int, str, str]:
        if cmd[:2] == ["git", "status"]:
            return 0, " M bridge/cli.py", ""
        raise AssertionError(f"Should not run further git commands when dirty: {cmd}")

    r_dirty = run_safe_update(tmp_path, runner=dirty_runner)
    assert r_dirty.ok is False
    assert "git stash" in r_dirty.message

    # 3. Clean fast-forward with requirements.txt + extension/ changed
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "update_check.json").write_text(
        json.dumps({"checked_at": 1.0, "latest_version": "9.9.9"}),
        encoding="utf-8",
    )
    cmds_run: List[List[str]] = []
    rev_calls = [0]

    def clean_runner(cmd: List[str], cwd: Path, timeout: int) -> Tuple[int, str, str]:
        cmds_run.append(cmd)
        if cmd[:2] == ["git", "status"]:
            return 0, "", ""
        if cmd[:2] == ["git", "rev-parse"]:
            rev_calls[0] += 1
            return 0, ("aaaa1111aaaa1111" if rev_calls[0] == 1 else "bbbb2222bbbb2222"), ""
        if cmd[:2] == ["git", "fetch"]:
            return 0, "", ""
        if cmd[:2] == ["git", "pull"]:
            return 0, "Fast-forward", ""
        if cmd[:2] == ["git", "diff"]:
            return 0, "requirements.txt\nextension/src/content/bridge-dom.js\nbridge/cli.py\n", ""
        if len(cmd) >= 4 and cmd[1:4] == ["-m", "pip", "install"]:
            return 0, "Successfully installed", ""
        raise AssertionError(f"Unexpected command: {cmd}")

    r_ok = run_safe_update(tmp_path, runner=clean_runner)
    assert r_ok.ok is True
    assert r_ok.updated is True
    assert r_ok.old_commit == "aaaa1111"
    assert r_ok.new_commit == "bbbb2222"
    assert r_ok.requirements_updated is True
    assert r_ok.extension_changed is True
    assert "edge://extensions" in r_ok.message
    assert not (tmp_path / "logs" / "update_check.json").exists()
    assert any(len(c) >= 4 and c[1:4] == ["-m", "pip", "install"] for c in cmds_run)


def test_api_health_state_and_update_check_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("GWB_NO_UPDATE_CHECK", raising=False)
    (tmp_path / "logs").mkdir(parents=True)
    (tmp_path / "logs" / "update_check.json").write_text(
        json.dumps(
            {
                "checked_at": 9999999999.0,
                "latest_version": "2.0.0",
                "release_url": "https://github.com/Krittof/gemini-web-bridge-cli/releases/tag/v2.0.0",
                "release_name": "v2.0.0",
            }
        ),
        encoding="utf-8",
    )

    with TestClient(srv.app) as client:
        h = client.get("/api/health").json()
        assert h["ok"] is True
        assert h["version"] == APP_VERSION
        assert h["min_extension_version"] == MIN_EXTENSION_VERSION

        st = client.get("/api/state").json()
        assert st["bridge_version"] == APP_VERSION
        assert st["min_extension_version"] == MIN_EXTENSION_VERSION
        assert st["update"]["has_update"] is True
        assert st["update"]["latest_version"] == "2.0.0"

        upd = client.get("/api/update/check").json()
        assert upd["has_update"] is True
        assert upd["from_cache"] is True


def test_cli_banner_and_router_update_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("GWB_NO_UPDATE_CHECK", raising=False)
    (tmp_path / "logs").mkdir(parents=True)
    (tmp_path / "logs" / "update_check.json").write_text(
        json.dumps({"checked_at": 9999999999.0, "latest_version": "2.1.0"}),
        encoding="utf-8",
    )
    assert read_cached_update_status(tmp_path, current_version=APP_VERSION).has_update is True

    console = Console(record=True)
    fake_state = {
        "ok": True,
        "active_profile": "default",
        "extension_connected": True,
        "extension": {"active_model": "Pro", "version": "1.3.3-bridge", "chat_mode": "Task"},
        "config": {"gemini_mode": "task", "check_updates": True},
        "session": {"turn_count": 0},
    }
    cli_mod.print_banner(console, "http://127.0.0.1:18765", fake_state)
    rendered = console.export_text()
    assert "v2.1.0" in rendered
    assert "/update" in rendered
    assert "1.3.3-bridge" in rendered
    assert f"v{MIN_EXTENSION_VERSION}" in rendered

    # Test /update --check through FeatureRouter
    router = FeatureRouter(project_root=tmp_path, cwd=tmp_path)
    console2 = Console(record=True)
    handled, prompt = router.handle_command(
        "/update --check",
        console2,
        None,  # type: ignore[arg-type]
        "http://127.0.0.1:18765",
        lambda _p: (0, ""),
        lambda: {"config": {"check_updates": False}},
    )
    assert handled is True
    assert prompt is None
    out2 = console2.export_text().lower()
    assert "disabled" in out2 or "已关闭" in out2


def test_api_extension_reload_and_cli_reload_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    srv.state.extensions.clear()
    token = srv.state.token

    with TestClient(srv.app) as client:
        # 1) Offline returns 503
        r_off = client.post("/api/extension/reload")
        assert r_off.status_code == 503

        # 2) Connected mock extension receives RELOAD_EXTENSION, ACKs, disconnects & reconnects with 1.3.7-bridge
        reloaded_event = threading.Event()
        ws_url = f"/ws/extension?token={token}&profileId={srv.state.active_profile_id()}"

        def mock_ext_lifecycle() -> None:
            with client.websocket_connect(ws_url) as ws1:
                ws1.send_json(
                    {
                        "type": "HELLO",
                        "clientId": "ext_old_1",
                        "version": "1.3.3-bridge",
                        "profileId": srv.state.active_profile_id(),
                    }
                )
                msg = ws1.receive_json()
                assert msg["type"] == "RELOAD_EXTENSION"
                ws1.send_json({"type": "RELOAD_ACK", "requestId": msg["requestId"], "ok": True})
            # Simulate extension restarting and reconnecting with new version
            time.sleep(0.05)
            with client.websocket_connect(ws_url) as ws2:
                ws2.send_json(
                    {
                        "type": "HELLO",
                        "clientId": "ext_new_2",
                        "version": f"{MIN_EXTENSION_VERSION}-bridge",
                        "profileId": srv.state.active_profile_id(),
                    }
                )
                reloaded_event.wait(timeout=5.0)

        t = threading.Thread(target=mock_ext_lifecycle, daemon=True)
        t.start()
        deadline = time.time() + 3.0
        while time.time() < deadline:
            ext = srv.state.get_active_extension()
            if ext and ext.version == "1.3.3-bridge":
                break
            time.sleep(0.05)

        r_rel = client.post("/api/extension/reload")
        reloaded_event.set()
        t.join(timeout=3.0)

        assert r_rel.status_code == 200
        body = r_rel.json()
        assert body["ok"] is True
        assert body["reloaded"] is True
        assert body["reconnected"] is True
        assert body["old_version"] == "1.3.3-bridge"
        assert body["new_version"] == f"{MIN_EXTENSION_VERSION}-bridge"
        assert body["extension_outdated"] is False

    # 3) Test CLI /reload command formatting via FeatureRouter
    class FakeResp:
        status_code = 200

        def json(self) -> Dict[str, Any]:
            return {
                "ok": True,
                "reloaded": True,
                "reconnected": True,
                "old_version": "1.3.3-bridge",
                "new_version": f"{MIN_EXTENSION_VERSION}-bridge",
            }

    class FakeClient:
        def post(self, url: str, timeout: float = 18.0) -> FakeResp:
            assert url.endswith("/api/extension/reload")
            return FakeResp()

    router = FeatureRouter(project_root=tmp_path, cwd=tmp_path)
    console3 = Console(record=True)
    handled, prompt = router.handle_command(
        "/reload",
        console3,
        FakeClient(),  # type: ignore[arg-type]
        "http://127.0.0.1:18765",
        lambda _p: (0, ""),
        lambda: {},
    )
    assert handled is True
    assert prompt is None
    out_txt = console3.export_text()
    assert "1.3.3-bridge" in out_txt
    assert f"{MIN_EXTENSION_VERSION}-bridge" in out_txt

