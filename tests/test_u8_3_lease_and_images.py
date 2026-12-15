"""Tests for U8.3 Bridge lease watchdog, /api/health pid, /api/shutdown, and x_inline_images."""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge import server as bridge_server


def _auth_headers() -> Dict[str, str]:
    return {"Authorization": f"Bearer {bridge_server.state.token}"}


def _tiny_png_b64() -> str:
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode("ascii")


def test_health_exposes_real_pid_and_capabilities() -> None:
    client = TestClient(bridge_server.app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["pid"] == os.getpid()
    assert "busy" in data
    snap = bridge_server.state.snapshot()
    assert snap["pid"] == os.getpid()
    assert snap["capabilities"]["inline_images"] is True
    assert snap["capabilities"]["lease_watchdog"] is True
    assert snap["capabilities"]["shutdown_api"] is True


def test_shutdown_requires_auth_and_triggers_callback() -> None:
    client = TestClient(bridge_server.app)
    unauth = client.post("/api/shutdown")
    assert unauth.status_code == 401

    called: List[bool] = []
    old_cb = bridge_server.state.shutdown_callback
    old_req = bridge_server.state.shutdown_requested
    try:
        bridge_server.state.shutdown_callback = lambda: called.append(True)
        resp = client.post("/api/shutdown", headers=_auth_headers(), json={})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["pid"] == os.getpid()
        assert body["shutting_down"] is True
        assert called == [True]
    finally:
        bridge_server.state.shutdown_callback = old_cb
        bridge_server.state.shutdown_requested = old_req


def test_has_active_leases_checks_live_and_dead_pids(tmp_path: Path) -> None:
    lease_file = tmp_path / "bridge_leases.json"
    # Live current process
    lease_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "leases": {
                    f"mcp:{os.getpid()}": {
                        "kind": "mcp",
                        "pid": os.getpid(),
                        "started_at": time.time(),
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    assert bridge_server._has_active_leases(lease_file) is True

    # Dead/non-existent PID only
    lease_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "leases": {
                    "mcp:99999999": {
                        "kind": "mcp",
                        "pid": 99999999,
                        "started_at": time.time() - 120,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    assert bridge_server._has_active_leases(lease_file) is False

    # Wrong creation time for current PID (PID reuse guard on Windows)
    if os.name == "nt":
        lease_file.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "leases": {
                        f"mcp:{os.getpid()}": {
                            "kind": "mcp",
                            "pid": os.getpid(),
                            "creation_time_100ns": 123456789,
                            "started_at": time.time(),
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        assert bridge_server._has_active_leases(lease_file) is False


def test_inline_images_validation_rejects_bad_mime_and_count() -> None:
    client = TestClient(bridge_server.app)
    r_mime = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "messages": [{"role": "user", "content": "describe"}],
            "x_guarded_mcp": True,
            "x_inline_images": [{"mimeType": "image/svg+xml", "dataBase64": _tiny_png_b64()}],
        },
    )
    assert r_mime.status_code == 400
    assert "unsupported mimeType" in r_mime.json()["detail"]

    r_count = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "messages": [{"role": "user", "content": "describe"}],
            "x_guarded_mcp": True,
            "x_inline_images": [
                {"mimeType": "image/png", "dataBase64": _tiny_png_b64()} for _ in range(5)
            ],
        },
    )
    assert r_count.status_code == 400
    assert "at most 4" in r_count.json()["detail"]


def test_inline_images_pass_through_and_saved_images_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: Dict[str, Any] = {}

    class _DummyExt:
        client_id = "ext-1"
        profile_id = "default"
        capabilities = {"guarded_mcp_turn": True}
        url = "https://gemini.google.com/app/test"

    async def _fake_execute_web_turn(ext: Any, prompt_text: str, images: List[Dict[str, Any]], **kwargs: Any):
        captured["prompt_text"] = prompt_text
        captured["images"] = images
        captured["disallow_attachments"] = kwargs.get("disallow_attachments")
        yield {"kind": "delta", "text": "Image looks clean."}
        yield {
            "kind": "done",
            "final_text": "Image looks clean.",
            "tool_cards": 0,
            "in_tokens": 300,
            "out_tokens": 12,
            "source_chips_count": 0,
            "conversation_url": "https://gemini.google.com/app/test",
            "saved_images": [
                {
                    "path": "D:/Gemini网页端work/media/gen_1.png",
                    "filename": "gen_1.png",
                    "mime_type": "image/png",
                    "file_url": "http://127.0.0.1:18765/media/gen_1.png",
                }
            ],
        }

    monkeypatch.setattr(bridge_server.state, "get_active_extension", lambda: _DummyExt())
    monkeypatch.setattr(bridge_server, "execute_web_turn", _fake_execute_web_turn)

    client = TestClient(bridge_server.app)
    resp = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "messages": [{"role": "user", "content": "Review this UI @img:C:/forbidden/secret.png"}],
            "x_guarded_mcp": True,
            "x_allow_local_attachments": False,
            "x_inline_images": [
                {"mimeType": "image/png", "dataBase64": _tiny_png_b64(), "filename": "ui.png"}
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(captured["images"]) == 1
    assert captured["images"][0]["filename"] == "ui.png"
    assert captured["disallow_attachments"] is False
    # @img: text directive was NOT parsed into a second image
    assert "@img:C:/forbidden/secret.png" in captured["prompt_text"]
    meta = body.get("x_bridge_meta") or {}
    assert len(meta.get("saved_images") or []) == 1
    assert meta["saved_images"][0]["filename"] == "gen_1.png"
