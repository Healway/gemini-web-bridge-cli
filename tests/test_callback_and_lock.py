"""Tests for directed conversation callback (/api/callback) & anti-collision lock."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from bridge.features.callback import (
    acquire_lock_with_wait,
    format_callback_message,
    normalize_callback_target,
    urls_match_target,
)
from bridge import server as srv


def test_normalize_callback_target():
    assert normalize_callback_target("ed2f4aaa6d0ea598") == "https://gemini.google.com/app/ed2f4aaa6d0ea598"
    assert normalize_callback_target("c_ED2F4AAA6D0EA598") == "https://gemini.google.com/app/ed2f4aaa6d0ea598"
    assert (
        normalize_callback_target("https://gemini.google.com/app/abc123def456")
        == "https://gemini.google.com/app/abc123def456"
    )
    assert normalize_callback_target("Project Review") == "Project Review"
    assert normalize_callback_target("  ") == ""


def test_format_callback_message():
    assert format_callback_message("Task done", "Worker") == "[CLI·Worker] Task done"
    assert format_callback_message("[CLI·Worker] Already tagged", "Worker") == "[CLI·Worker] Already tagged"
    assert format_callback_message("Plain text", "") == "Plain text"
    assert format_callback_message("Task done", "Worker", caller_prefix="") == "[Worker] Task done"
    assert format_callback_message("Task done", "Worker", caller_prefix="BOT") == "[BOT·Worker] Task done"


def test_urls_match_target():
    assert urls_match_target(
        "https://gemini.google.com/app/ed2f4aaa6d0ea598?hl=zh",
        "https://gemini.google.com/app/ed2f4aaa6d0ea598",
    )
    assert not urls_match_target(
        "https://gemini.google.com/app/1111111111111111",
        "https://gemini.google.com/app/2222222222222222",
    )


def test_acquire_lock_with_wait():
    async def _run():
        lock = asyncio.Lock()
        assert await acquire_lock_with_wait(lock, 0.0) is True
        assert await acquire_lock_with_wait(lock, 0.0) is False
        assert await acquire_lock_with_wait(lock, 0.05) is False

        async def _release_soon():
            await asyncio.sleep(0.05)
            lock.release()

        t = asyncio.create_task(_release_soon())
        assert await acquire_lock_with_wait(lock, 1.0) is True
        await t
        lock.release()

    asyncio.run(_run())


def test_api_callback_busy_returns_409_and_success_flow():
    client = TestClient(srv.app)
    headers = {"x-goog-api-key": srv.state.token}

    # 1. Missing auth -> 401
    r0 = client.post("/api/callback", json={"target": "ed2f4aaa6d0ea598", "message": "hi"})
    assert r0.status_code == 401

    # 2. Simulate busy lock -> 409 Conflict
    async def _lock_and_test():
        await srv.state.turn_lock.acquire()
        srv.state.turn_lock_owner = {"kind": "callback", "caller": "other", "target": "x"}

    asyncio.run(_lock_and_test())
    try:
        r_busy = client.post(
            "/api/callback",
            headers=headers,
            json={"target": "ed2f4aaa6d0ea598", "message": "done", "caller": "Worker", "wait_lock_sec": 0},
        )
        assert r_busy.status_code == 409
        body = r_busy.json()
        assert body["ok"] is False
        assert body["error"] == "busy"
        assert body["lock_owner"]["caller"] == "other"
    finally:
        srv.state.turn_lock_owner = None
        srv.state.turn_lock.release()

    # 3. Normal directed callback + restore_url=True
    fake_ext = srv.ExtensionConnection(
        ws=AsyncMock(),
        client_id="ext_test",
        profile_id=srv.state.active_profile_id(),
        url="https://gemini.google.com/app/aaaaaaaaaaaaaaaa",
        editor_ready=True,
    )

    open_calls = []

    async def fake_send_ext_request(ext, payload, timeout_s=25.0):
        open_calls.append(payload)
        return {"ok": True, "item": {"title": "Target Chat", "url": payload.get("target")}}

    async def fake_execute_web_turn(ext, prompt_text, images, **kwargs):
        assert prompt_text == "[CLI·Worker] Background job finished"
        assert kwargs.get("apply_prefix") is False
        yield {"kind": "delta", "text": "Ack, "}
        yield {"kind": "done", "final_text": "Ack, confirmed!"}

    with (
        patch.object(srv.state, "get_active_extension", return_value=fake_ext),
        patch.object(srv.state, "send_ext_request", side_effect=fake_send_ext_request),
        patch.object(srv, "execute_web_turn", side_effect=fake_execute_web_turn),
    ):
        r_ok = client.post(
            "/api/callback",
            headers=headers,
            json={
                "target": "ed2f4aaa6d0ea598",
                "message": "Background job finished",
                "caller": "Worker",
                "restore_url": True,
            },
        )
        assert r_ok.status_code == 200
        data = r_ok.json()
        assert data["ok"] is True
        assert data["reply"] == "Ack, confirmed!"
        assert data["restored"] is True
        assert len(open_calls) == 2
        assert open_calls[0]["target"] == "https://gemini.google.com/app/ed2f4aaa6d0ea598"
        assert open_calls[1]["target"] == "https://gemini.google.com/app/aaaaaaaaaaaaaaaa"
        assert srv.state.turn_lock.locked() is False
        assert srv.state.turn_lock_owner is None


def test_api_callback_error_and_validation_cases():
    client = TestClient(srv.app)
    headers = {"x-goog-api-key": srv.state.token}

    # Missing target / message / invalid wait_lock_sec -> 400
    assert client.post("/api/callback", headers=headers, json={"message": "hi"}).status_code == 400
    assert client.post("/api/callback", headers=headers, json={"target": "ed2f4aaa6d0ea598"}).status_code == 400
    assert client.post(
        "/api/callback",
        headers=headers,
        json={"target": "ed2f4aaa6d0ea598", "message": "hi", "wait_lock_sec": "bad"},
    ).status_code == 400

    # Offline extension -> 503
    with patch.object(srv.state, "get_active_extension", return_value=None):
        r_off = client.post(
            "/api/callback",
            headers=headers,
            json={"target": "ed2f4aaa6d0ea598", "message": "hi"},
        )
        assert r_off.status_code == 503

    # Turn error (real schema: kind="error") -> 502 with ok=False
    fake_ext = srv.ExtensionConnection(
        ws=AsyncMock(),
        client_id="ext_err",
        profile_id=srv.state.active_profile_id(),
        url="https://gemini.google.com/app/ed2f4aaa6d0ea598",
        editor_ready=True,
    )

    async def fake_turn_error(ext, prompt_text, images, **kwargs):
        yield {"kind": "error", "code": "TIMEOUT", "error": "turn timed out"}

    with (
        patch.object(srv.state, "get_active_extension", return_value=fake_ext),
        patch.object(srv, "execute_web_turn", side_effect=fake_turn_error),
    ):
        r_err = client.post(
            "/api/callback",
            headers=headers,
            json={"target": "ed2f4aaa6d0ea598", "message": "ping", "restore_url": "false"},
        )
        assert r_err.status_code == 502
        body = r_err.json()
        assert body["ok"] is False
        assert "turn timed out" in body["error"]
        assert srv.state.turn_lock.locked() is False


def test_callback_rejects_unhealthy_signed_out_page():
    from types import SimpleNamespace
    import asyncio
    from bridge.features.callback import run_directed_callback

    called = False
    async def fake_turn(*args, **kwargs):
        nonlocal called
        called = True
        yield {"kind": "done", "final_text": "should not run"}

    ext = SimpleNamespace(
        url="https://gemini.google.com/app",
        page_healthy=False,
        page_issue="signed_out",
        page_issue_detail="登录",
    )
    st = SimpleNamespace(
        turn_lock=asyncio.Lock(),
        turn_lock_owner=None,
        get_active_extension=lambda: ext,
    )
    resp = asyncio.run(run_directed_callback(st, fake_turn, {
        "target": "https://gemini.google.com/app/abc123def456",
        "message": "ping",
        "caller": "DSH",
    }))
    assert resp.status_code == 503
    assert not called


def test_api_health_exposes_page_health_fields(monkeypatch):
    from types import SimpleNamespace
    import bridge.server as srv

    fake_ext = SimpleNamespace(
        editor_ready=True,
        page_healthy=False,
        page_issue="signed_out",
        page_issue_detail="No conversation items in sidebar",
    )
    monkeypatch.setattr(srv.state, "get_active_extension", lambda: fake_ext)

    with TestClient(srv.app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["extension_connected"] is True
        assert body["editor_ready"] is True
        assert body["page_healthy"] is False
        assert body["page_issue"] == "signed_out"
        assert "No conversation items" in body["page_issue_detail"]


def test_stream_turn_chunks_preflight_blocks_and_rechecks_unhealthy_page(monkeypatch):
    from types import SimpleNamespace
    import asyncio
    import bridge.server as srv

    called_turn = False

    async def fake_execute_web_turn(*args, **kwargs):
        nonlocal called_turn
        called_turn = True
        yield {"kind": "done", "final_text": "ok", "in_tokens": 1, "out_tokens": 1}

    async def fake_broadcast(*args, **kwargs):
        return None

    # Case 1: unhealthy & live re-check still unhealthy -> fast reject with relogin_required
    ext_bad = SimpleNamespace(
        url="https://gemini.google.com/app",
        editor_ready=True,
        page_healthy=False,
        page_issue="signed_out",
        page_issue_detail="No conversation items in sidebar",
        profile_id="default",
        capabilities={"guarded_mcp_turn": True},
    )

    async def fake_probe_bad(ext, payload, timeout_s=3.5):
        return {"type": "DOM_INSPECT_RESULT", "data": {"pageHealthy": False, "pageIssue": "signed_out", "pageIssueDetail": "still empty", "editorFound": True}}

    monkeypatch.setattr(srv, "execute_web_turn", fake_execute_web_turn)
    monkeypatch.setattr(srv.state, "get_active_extension", lambda: ext_bad)
    monkeypatch.setattr(srv.state, "send_ext_request", fake_probe_bad)
    monkeypatch.setattr(srv.state, "broadcast_companion", fake_broadcast)
    monkeypatch.setattr(srv.state, "snapshot", lambda: {})

    async def collect():
        out = []
        async for ch in srv.stream_turn_chunks({"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}, "gemini-web"):
            out.append(ch)
        return out

    chunks = asyncio.run(collect())
    assert not called_turn
    text = "".join(
        p.get("text", "")
        for c in chunks
        for cand in (c.get("candidates") or [])
        for p in ((cand.get("content") or {}).get("parts") or [])
    )
    assert "relogin_required" in text

    # Case 2: unhealthy cache, but live re-check recovers pageHealthy=True -> allowed to proceed
    ext_recover = SimpleNamespace(
        url="https://gemini.google.com/app",
        editor_ready=True,
        page_healthy=False,
        page_issue="signed_out",
        page_issue_detail="stale",
        profile_id="default",
        capabilities={"guarded_mcp_turn": True},
    )

    async def fake_probe_ok(ext, payload, timeout_s=3.5):
        return {"type": "DOM_INSPECT_RESULT", "data": {"pageHealthy": True, "pageIssue": "", "pageIssueDetail": "", "editorFound": True}}

    monkeypatch.setattr(srv.state, "get_active_extension", lambda: ext_recover)
    monkeypatch.setattr(srv.state, "send_ext_request", fake_probe_ok)

    chunks2 = asyncio.run(collect())
    assert called_turn
    assert ext_recover.page_healthy is True


def test_cli_json_reports_error_for_bridge_error_markdown(capsys):
    import json
    from bridge import cli

    class FakeResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            frame = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "**Gemini Web Error (`relogin_required`):** disconnected"}
                            ]
                        }
                    }
                ]
            }
            yield "data: " + json.dumps(frame)

    class FakeClient:
        def stream(self, *args, **kwargs):
            return FakeResp()

    rc = cli.stream_plain(FakeClient(), "http://127.0.0.1:18765", "tok", "hi", json_output=True)
    out = json.loads(capsys.readouterr().out.strip())
    assert rc == 1
    assert out["ok"] is False
    assert "relogin_required" in out["error"]
