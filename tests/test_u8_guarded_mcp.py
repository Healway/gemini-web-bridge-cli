"""Tests for U8.1a Bridge Guarded MCP Turn Contract."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge import server as bridge_server
from bridge.gemini_sse import extract_latest_user_turn


def _auth_headers() -> Dict[str, str]:
    tok = bridge_server.state.token
    return {"Authorization": f"Bearer {tok}"}


def test_extract_latest_user_turn_blocks_local_img_when_disallowed(tmp_path: Path) -> None:
    img = tmp_path / "secret.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": f"Analyze this @img:{img}"}],
            }
        ]
    }
    parsed_blocked = extract_latest_user_turn(body, allow_local_attachments=False)
    assert parsed_blocked.images == []
    assert parsed_blocked.image_errors == []
    assert f"@img:{img}" in parsed_blocked.text

    parsed_allowed = extract_latest_user_turn(body, allow_local_attachments=True)
    assert len(parsed_allowed.images) == 1
    assert parsed_allowed.image_errors == []


def test_snapshot_advertises_guarded_mcp_capability() -> None:
    snap = bridge_server.state.snapshot()
    assert snap["capabilities"]["guarded_mcp_turn"] is True


def test_guarded_mcp_strict_validation_rejects_bad_types_and_enums() -> None:
    client = TestClient(bridge_server.app)
    r1 = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "messages": [{"role": "user", "content": "hi"}],
            "x_allow_local_attachments": "false",
        },
    )
    assert r1.status_code == 400
    assert "must be a boolean" in r1.json()["detail"]

    r2 = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "messages": [{"role": "user", "content": "hi"}],
            "x_mcp_prefix": "invalid_val",
        },
    )
    assert r2.status_code == 400
    assert "x_mcp_prefix" in r2.json()["detail"]

    r3 = client.post(
        "/api/session/new",
        headers=_auth_headers(),
        json={"require_existing_tab": "true"},
    )
    assert r3.status_code == 400


def test_guarded_mcp_offline_returns_structured_json_and_sse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bridge_server.state, "get_active_extension", lambda: None)
    client = TestClient(bridge_server.app)

    # Non-streaming
    r = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "stream": False,
            "messages": [{"role": "user", "content": "Search latest specs"}],
            "x_guarded_mcp": True,
            "x_mcp_prefix": "off",
            "x_request_id": "req_offline_1",
        },
    )
    assert r.status_code == 503
    data = r.json()
    assert data["ok"] is False
    assert data["error_code"] == "offline"
    assert data["dispatch_outcome"] == "preflight_rejected"
    assert data["request_id"] == "req_offline_1"

    # Streaming
    r_sse = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "stream": True,
            "messages": [{"role": "user", "content": "Search latest specs"}],
            "x_guarded_mcp": True,
            "x_mcp_prefix": "off",
            "x_request_id": "req_offline_2",
        },
    )
    assert r_sse.status_code == 200
    frames = [
        json.loads(line[5:].strip())
        for line in r_sse.text.splitlines()
        if line.startswith("data:") and line[5:].strip() != "[DONE]"
    ]
    assert len(frames) == 1
    assert frames[0]["ok"] is False
    assert frames[0]["error_code"] == "offline"
    assert frames[0]["dispatch_outcome"] == "preflight_rejected"
    assert frames[0]["request_id"] == "req_offline_2"


def test_guarded_mcp_prefix_override_citations_and_no_slash_hijack(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeExt:
        client_id = "ext_test"
        profile_id = "default"
        url = "https://gemini.google.com/app/abc123"
        active_model = "Neon"
        capabilities = {"guarded_mcp_turn": True}

    captured: List[Dict[str, Any]] = []

    async def _fake_exec(ext: Any, prompt_text: str, images: Any, **kwargs: Any):
        captured.append({"prompt": prompt_text, "images": images, **kwargs})
        yield {"kind": "delta", "text": "Found result [Doc](https://example.com)"}
        yield {
            "kind": "done",
            "final_text": "Found result [Doc](https://example.com)",
            "tool_cards": 0,
            "in_tokens": 12,
            "out_tokens": 20,
            "source_chips_count": 3,
            "conversation_url": "https://gemini.google.com/app/abc123",
        }

    monkeypatch.setattr(bridge_server.state, "get_active_extension", lambda: _FakeExt())
    monkeypatch.setattr(bridge_server, "execute_web_turn", _fake_exec)
    client = TestClient(bridge_server.app)

    r = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "stream": False,
            "messages": [{"role": "user", "content": "/status do not hijack @img:C:\\nope.png"}],
            "x_guarded_mcp": True,
            "x_mcp_prefix": "off",
            "x_allow_local_attachments": False,
            "x_require_existing_tab": True,
            "x_request_id": "req_web_1",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["choices"][0]["message"]["content"] == "Found result [Doc](https://example.com)"
    meta = data["x_bridge_meta"]
    assert meta["request_id"] == "req_web_1"
    assert meta["source_chips_count"] == 3
    assert meta["citations_observed"] is True
    assert meta["mcp_prefix_applied"] is False

    assert len(captured) == 1
    assert captured[0]["apply_prefix"] is False
    assert captured[0]["require_existing_tab"] is True
    assert captured[0]["disallow_attachments"] is True
    assert captured[0]["images"] == []
    assert captured[0]["prompt"].startswith("/status do not hijack")


def test_guarded_mcp_new_chat_no_tab_returns_structured_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeExt:
        client_id = "ext_test"
        profile_id = "default"
        url = ""
        active_model = "Neon"
        capabilities = {"guarded_mcp_turn": True}

    sent_reqs: List[Dict[str, Any]] = []

    async def _fake_send_ext(ext: Any, payload: Dict[str, Any], timeout_s: float = 20.0):
        sent_reqs.append(payload)
        return {"type": "COMMAND_ERROR", "code": "no_tab", "error": "No https://gemini.google.com tab found."}

    monkeypatch.setattr(bridge_server.state, "get_active_extension", lambda: _FakeExt())
    monkeypatch.setattr(bridge_server.state, "send_ext_request", _fake_send_ext)
    client = TestClient(bridge_server.app)

    r = client.post(
        "/v1/chat/completions",
        headers=_auth_headers(),
        json={
            "model": "gemini-web",
            "stream": False,
            "messages": [{"role": "user", "content": "hi"}],
            "x_guarded_mcp": True,
            "x_new_chat": True,
            "x_require_existing_tab": True,
            "x_request_id": "req_notab_1",
        },
    )
    assert r.status_code == 503
    data = r.json()
    assert data["error_code"] == "no_tab"
    assert data["dispatch_outcome"] == "preflight_rejected"
    assert sent_reqs == [{"type": "NEW_CHAT", "requireExistingTab": True}]

    # Also test /api/session/new with require_existing_tab=True
    r2 = client.post("/api/session/new", headers=_auth_headers(), json={"require_existing_tab": True})
    assert r2.status_code == 503
    assert r2.json()["error_code"] == "no_tab"


def test_guarded_mcp_preserves_user_request_tags_without_unwrapping() -> None:
    from bridge.gemini_sse import extract_latest_user_turn

    raw_doc = (
        "Header context before tag.\n"
        "<USER_REQUEST>example</USER_REQUEST>\n"
        "Footer context after tag."
    )
    body = {"contents": [{"role": "user", "parts": [{"text": raw_doc}]}]}

    unwrapped = extract_latest_user_turn(body, unwrap_agy_envelope=True)
    assert unwrapped.text == "example"

    preserved = extract_latest_user_turn(body, unwrap_agy_envelope=False)
    assert preserved.text == raw_doc

