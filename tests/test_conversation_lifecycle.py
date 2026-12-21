"""Tests for conversation lifecycle controls: auto-prefix rename & ephemeral auto-delete."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from bridge import server as srv


def _reset_bridge_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", tmp_path / "usage.jsonl")
    (tmp_path / "handoffs").mkdir(exist_ok=True)
    monkeypatch.setattr(srv.state, "media_store", srv.MediaStore(tmp_path / "media"))
    srv.state.session.reset()
    srv.state.session.pending_handoff_brief = ""
    srv.state.extensions.clear()


def test_format_title_prefix_and_extract_conv_id() -> None:
    assert srv._format_title_prefix("", "DSH") == "[CLI-DSH]"
    assert srv._format_title_prefix("", "[CLI-Custom]") == "[CLI-Custom]"
    assert srv._format_title_prefix("[Custom]", "DSH") == "[Custom]"
    assert srv._format_title_prefix("", "Antigravity\n\tAgent") == "[CLI-Antigravity Agent]"
    assert srv._format_title_prefix("", "") == ""
    assert len(srv._format_title_prefix("X" * 80, "")) <= 48

    assert srv._extract_conv_id("https://gemini.google.com/app/abc1234567") == "abc1234567"
    assert srv._extract_conv_id("https://gemini.google.com/app/abc1234567?hl=en") == "abc1234567"
    assert srv._extract_conv_id("https://gemini.google.com/app/settings") == ""
    assert srv._extract_conv_id("https://gemini.google.com/app") == ""


def test_parse_lifecycle_options_and_non_guarded_isolation() -> None:
    # Body fields must NOT trigger guarded MCP mode
    body = {"model": "gemini-web", "messages": [], "x_caller": "DSH", "x_ephemeral": True}
    guarded = srv._parse_guarded_mcp_options(body)
    assert guarded is None

    # When ephemeral=True, title_prefix is intentionally cleared (no point renaming a chat about to be deleted)
    opts = srv._parse_conversation_lifecycle_options(body, headers={})
    assert opts["caller"] == "DSH"
    assert opts["title_prefix"] == ""
    assert opts["ephemeral"] is True

    # Non-ephemeral caller produces [CLI-<caller>]
    opts_rename = srv._parse_conversation_lifecycle_options({"x_caller": "DSH"}, headers={})
    assert opts_rename["caller"] == "DSH"
    assert opts_rename["title_prefix"] == "[CLI-DSH]"
    assert opts_rename["ephemeral"] is False

    # Headers fallback when body fields absent
    hdr_opts = srv._parse_conversation_lifecycle_options(
        {"model": "gemini-web", "messages": []},
        headers={"X-Bridge-Caller": "CherryStudio"},
    )
    assert hdr_opts["caller"] == "CherryStudio"
    assert hdr_opts["title_prefix"] == "[CLI-CherryStudio]"
    assert hdr_opts["ephemeral"] is False

    hdr_eph = srv._parse_conversation_lifecycle_options(
        {"model": "gemini-web", "messages": []},
        headers={"X-Bridge-Caller": "CherryStudio", "X-Bridge-Ephemeral": "true"},
    )
    assert hdr_eph["ephemeral"] is True
    assert hdr_eph["title_prefix"] == ""

    # Body overrides header
    both = srv._parse_conversation_lifecycle_options(
        {"x_title_prefix": "[Override]", "x_ephemeral": False},
        headers={"X-Bridge-Caller": "DSH", "X-Bridge-Ephemeral": "1"},
    )
    assert both["title_prefix"] == "[Override]"
    assert both["ephemeral"] is False

    # Type validation errors
    with pytest.raises(HTTPException) as exc1:
        srv._parse_conversation_lifecycle_options({"x_caller": 123})
    assert exc1.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        srv._parse_conversation_lifecycle_options({"x_ephemeral": "yes"})
    assert exc2.value.status_code == 400


def test_openai_post_turn_auto_rename_and_non_fatal_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reset_bridge_state(tmp_path, monkeypatch)
    token = srv.state.token
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(srv.app) as client:
        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.1-bridge",
                    "clientId": "mock_rename",
                    "profileId": "default",
                    "tabId": 88,
                    "url": "https://gemini.google.com/app",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            def responder() -> None:
                # Turn 1: SEND_PROMPT -> TURN_DONE -> RENAME_CONVERSATION (ok)
                cmd1 = ws.receive_json()
                assert cmd1["type"] == "SEND_PROMPT"
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": cmd1["turnId"],
                        "finalText": "Answer one",
                        "url": "https://gemini.google.com/app/conv111111",
                    }
                )
                cmd_ren1 = ws.receive_json()
                assert cmd_ren1["type"] == "RENAME_CONVERSATION"
                assert cmd_ren1["prefix"] == "[CLI-DSH]"
                assert cmd_ren1["conversationId"] == "conv111111"
                ws.send_json(
                    {
                        "type": "CONVERSATION_RENAMED",
                        "requestId": cmd_ren1["requestId"],
                        "ok": True,
                        "renamed": True,
                        "title": "[CLI-DSH] Answer one",
                    }
                )

                # Turn 2: rename fails -> HTTP response must still succeed with answer
                cmd2 = ws.receive_json()
                assert cmd2["type"] == "SEND_PROMPT"
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": cmd2["turnId"],
                        "finalText": "Answer two",
                        "url": "https://gemini.google.com/app/conv222222",
                    }
                )
                cmd_ren2 = ws.receive_json()
                assert cmd_ren2["type"] == "RENAME_CONVERSATION"
                assert cmd_ren2["prefix"] == "[CLI-Antigravity]"
                ws.send_json(
                    {
                        "type": "CONVERSATION_RENAMED",
                        "requestId": cmd_ren2["requestId"],
                        "ok": False,
                        "error": "Menu item not found",
                    }
                )

            t = threading.Thread(target=responder, daemon=True)
            t.start()

            r1 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_caller": "DSH",
                    "messages": [{"role": "user", "content": "Hello 1"}],
                },
            )
            assert r1.status_code == 200
            assert r1.json()["choices"][0]["message"]["content"] == "Answer one"

            r2 = client.post(
                "/v1/chat/completions",
                headers={**headers, "X-Bridge-Caller": "Antigravity"},
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "messages": [{"role": "user", "content": "Hello 2"}],
                },
            )
            assert r2.status_code == 200
            assert r2.json()["choices"][0]["message"]["content"] == "Answer two"
            t.join(timeout=5)
            assert not t.is_alive()


def test_openai_ephemeral_flow_and_existing_chat_safety_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reset_bridge_state(tmp_path, monkeypatch)
    token = srv.state.token
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(srv.app) as client:
        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.1-bridge",
                    "clientId": "mock_ephemeral",
                    "profileId": "default",
                    "tabId": 89,
                    "url": "https://gemini.google.com/app/preexisting999",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            cmds_seen: List[str] = []

            def responder() -> None:
                # Scenario A: Happy ephemeral -> NEW_CHAT succeeds -> SEND_PROMPT -> DELETE_CONVERSATION
                c_new = ws.receive_json()
                cmds_seen.append(c_new["type"])
                assert c_new["type"] == "NEW_CHAT"
                ws.send_json(
                    {
                        "type": "NEW_CHAT_DONE",
                        "requestId": c_new["requestId"],
                        "ok": True,
                        "url": "https://gemini.google.com/app",
                    }
                )
                c_send = ws.receive_json()
                cmds_seen.append(c_send["type"])
                assert c_send["type"] == "SEND_PROMPT"
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c_send["turnId"],
                        "finalText": "Ephemeral answer",
                        "url": "https://gemini.google.com/app/tempchat777",
                    }
                )
                c_del = ws.receive_json()
                cmds_seen.append(c_del["type"])
                assert c_del["type"] == "DELETE_CONVERSATION"
                assert c_del["conversationId"] == "tempchat777"
                ws.send_json(
                    {
                        "type": "CONVERSATION_DELETED",
                        "requestId": c_del["requestId"],
                        "ok": True,
                        "deleted": True,
                        "url": "https://gemini.google.com/app",
                    }
                )

                # Scenario B: Safety guard — NEW_CHAT fails -> must abort BEFORE SEND_PROMPT & NEVER delete
                c_new2 = ws.receive_json()
                cmds_seen.append(c_new2["type"])
                assert c_new2["type"] == "NEW_CHAT"
                ws.send_json(
                    {
                        "type": "NEW_CHAT_DONE",
                        "requestId": c_new2["requestId"],
                        "ok": False,
                        "error": "button missing",
                        "url": "https://gemini.google.com/app/preexisting999",
                    }
                )

            t = threading.Thread(target=responder, daemon=True)
            t.start()

            r1 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_caller": "DSH",
                    "x_ephemeral": True,
                    "messages": [{"role": "user", "content": "Quick check"}],
                },
            )
            assert r1.status_code == 200
            assert r1.json()["choices"][0]["message"]["content"] == "Ephemeral answer"
            assert srv.state.session.turn_count == 0

            r2 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_ephemeral": True,
                    "messages": [{"role": "user", "content": "Quick check 2"}],
                },
            )
            assert r2.status_code == 200
            assert "ephemeral_new_chat_failed" in r2.json()["choices"][0]["message"]["content"]
            t.join(timeout=5)
            assert not t.is_alive()
            assert cmds_seen == ["NEW_CHAT", "SEND_PROMPT", "DELETE_CONVERSATION", "NEW_CHAT"]


def test_standalone_rename_and_delete_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reset_bridge_state(tmp_path, monkeypatch)
    token = srv.state.token

    with TestClient(srv.app) as client:
        # Missing required fields -> 400
        assert client.post("/api/conversation/rename", json={}).status_code == 400
        # Extension offline -> 503
        assert client.post("/api/conversation/rename", json={"caller": "DSH"}).status_code == 503
        assert client.post("/api/conversation/delete", json={"conversation_id": "abc123456"}).status_code == 503

        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.1-bridge",
                    "clientId": "mock_api",
                    "profileId": "default",
                    "tabId": 90,
                    "url": "https://gemini.google.com/app/activeconv123",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            def responder() -> None:
                c1 = ws.receive_json()
                assert c1["type"] == "RENAME_CONVERSATION"
                assert c1["prefix"] == "[CLI-DSH]"
                ws.send_json(
                    {
                        "type": "CONVERSATION_RENAMED",
                        "requestId": c1["requestId"],
                        "ok": True,
                        "renamed": True,
                        "title": "[CLI-DSH] My Chat",
                    }
                )
                c2 = ws.receive_json()
                assert c2["type"] == "DELETE_CONVERSATION"
                assert "conversationId" not in c2
                ws.send_json(
                    {
                        "type": "CONVERSATION_DELETED",
                        "requestId": c2["requestId"],
                        "ok": True,
                        "deleted": True,
                        "conversationId": "activeconv123",
                        "url": "https://gemini.google.com/app",
                    }
                )

            t = threading.Thread(target=responder, daemon=True)
            t.start()

            r_ren = client.post("/api/conversation/rename", json={"caller": "DSH"})
            assert r_ren.status_code == 200
            assert r_ren.json()["ok"] is True

            srv.state.session.turn_count = 3
            r_del = client.post("/api/conversation/delete", json={})
            assert r_del.status_code == 200
            assert r_del.json()["ok"] is True
            assert srv.state.session.turn_count == 0
            t.join(timeout=5)
            assert not t.is_alive()


def test_mcp_tool_server_lifecycle_args_and_env_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mcp_srv = pytest.importorskip("bridge.mcp_tool_server")
    calls: List[Dict[str, Any]] = []

    def fake_http_json(url: str, payload: Any = None, token: str = "", timeout: int = 180) -> Dict[str, Any]:
        calls.append({"url": url, "payload": payload})
        if url.endswith("/api/health"):
            return {"extension_connected": True}
        if url.endswith("/api/session/new"):
            return {"ok": True}
        return {"choices": [{"message": {"content": "ok answer"}}]}

    monkeypatch.setattr(mcp_srv, "_load_conn", lambda: ("http://127.0.0.1:18765", "tok"))
    monkeypatch.setattr(mcp_srv, "_http_json", fake_http_json)
    monkeypatch.setenv("GEMINI_WEB_CALLER", "DSH")
    monkeypatch.delenv("GEMINI_WEB_TITLE_PREFIX", raising=False)
    monkeypatch.setenv("GEMINI_WEB_EPHEMERAL", "false")

    # 1) Env default caller + new_chat=True
    res1 = mcp_srv._ask_bridge("hello", new_chat=True)
    assert res1["isError"] is False
    assert any(c["url"].endswith("/api/session/new") for c in calls)
    chat_call1 = [c for c in calls if c["url"].endswith("/v1/chat/completions")][-1]
    assert chat_call1["payload"]["x_caller"] == "DSH"
    assert "x_ephemeral" not in chat_call1["payload"]

    # 2) Explicit ephemeral=True skips redundant /api/session/new and passes x_ephemeral
    calls.clear()
    res2 = mcp_srv._ask_bridge("hello 2", caller="CherryStudio", ephemeral=True, new_chat=True)
    assert res2["isError"] is False
    assert not any(c["url"].endswith("/api/session/new") for c in calls)
    chat_call2 = [c for c in calls if c["url"].endswith("/v1/chat/completions")][-1]
    assert chat_call2["payload"]["x_caller"] == "CherryStudio"
    assert chat_call2["payload"]["x_ephemeral"] is True


def test_ephemeral_tab_pinning_and_stale_url_or_same_id_safety_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reset_bridge_state(tmp_path, monkeypatch)
    token = srv.state.token
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(srv.app) as client:
        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.1-bridge",
                    "clientId": "mock_r1_guards",
                    "profileId": "default",
                    "tabId": 10,
                    "url": "https://gemini.google.com/app/preexisting999",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            cmds_seen: List[str] = []

            def responder() -> None:
                # 1) Tab pinning: NEW_CHAT_DONE returns tabId=42 -> SEND_PROMPT & DELETE_CONVERSATION both carry targetTabId=42
                c_new1 = ws.receive_json()
                cmds_seen.append(c_new1["type"])
                assert c_new1["type"] == "NEW_CHAT"
                ws.send_json(
                    {
                        "type": "NEW_CHAT_DONE",
                        "requestId": c_new1["requestId"],
                        "ok": True,
                        "tabId": 42,
                        "url": "https://gemini.google.com/app",
                    }
                )
                c_send1 = ws.receive_json()
                cmds_seen.append(c_send1["type"])
                assert c_send1["type"] == "SEND_PROMPT"
                assert c_send1.get("targetTabId") == 42
                assert c_send1.get("strictTargetTab") is True
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c_send1["turnId"],
                        "tabId": 42,
                        "finalText": "Pinned ok",
                        "url": "https://gemini.google.com/app/freshchat42",
                    }
                )
                c_del1 = ws.receive_json()
                cmds_seen.append(c_del1["type"])
                assert c_del1["type"] == "DELETE_CONVERSATION"
                assert c_del1["conversationId"] == "freshchat42"
                assert c_del1.get("targetTabId") == 42
                assert c_del1.get("strictTargetTab") is True
                ws.send_json(
                    {
                        "type": "CONVERSATION_DELETED",
                        "requestId": c_del1["requestId"],
                        "ok": True,
                        "deleted": True,
                        "tabId": 42,
                        "conversationId": "freshchat42",
                        "url": "https://gemini.google.com/app",
                    }
                )

                # 2) Same-ID guard: ext.url starts on keepme888, NEW_CHAT_DONE returns ok=True,
                #    but TURN_DONE still reports keepme888 -> MUST NOT send DELETE_CONVERSATION
                c_new2 = ws.receive_json()
                cmds_seen.append(c_new2["type"])
                assert c_new2["type"] == "NEW_CHAT"
                ws.send_json(
                    {
                        "type": "NEW_CHAT_DONE",
                        "requestId": c_new2["requestId"],
                        "ok": True,
                        "tabId": 43,
                        "url": "https://gemini.google.com/app",
                    }
                )
                c_send2 = ws.receive_json()
                cmds_seen.append(c_send2["type"])
                assert c_send2["type"] == "SEND_PROMPT"
                assert c_send2.get("targetTabId") == 43
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c_send2["turnId"],
                        "finalText": "Still old chat",
                        "url": "https://gemini.google.com/app/keepme888",
                    }
                )

                # 3) Empty TURN_DONE url guard: even if ext.url holds a conv ID, empty TURN_DONE url
                #    MUST NOT fall back to ext.url or send DELETE_CONVERSATION
                c_new3 = ws.receive_json()
                cmds_seen.append(c_new3["type"])
                assert c_new3["type"] == "NEW_CHAT"
                ws.send_json(
                    {
                        "type": "NEW_CHAT_DONE",
                        "requestId": c_new3["requestId"],
                        "ok": True,
                        "tabId": 44,
                        "url": "https://gemini.google.com/app/staleurl777",
                    }
                )
                c_send3 = ws.receive_json()
                cmds_seen.append(c_send3["type"])
                assert c_send3["type"] == "SEND_PROMPT"
                assert c_send3.get("targetTabId") == 44
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c_send3["turnId"],
                        "finalText": "No url reported",
                        "url": "",
                    }
                )

                # 4) Mismatched TURN_DONE tabId guard: NEW_CHAT pinned tabId=45,
                #    but TURN_DONE reports tabId=99 -> MUST NOT send DELETE_CONVERSATION
                c_new4 = ws.receive_json()
                cmds_seen.append(c_new4["type"])
                assert c_new4["type"] == "NEW_CHAT"
                ws.send_json(
                    {
                        "type": "NEW_CHAT_DONE",
                        "requestId": c_new4["requestId"],
                        "ok": True,
                        "tabId": 45,
                        "url": "https://gemini.google.com/app",
                    }
                )
                c_send4 = ws.receive_json()
                cmds_seen.append(c_send4["type"])
                assert c_send4["type"] == "SEND_PROMPT"
                assert c_send4.get("targetTabId") == 45
                assert c_send4.get("strictTargetTab") is True
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c_send4["turnId"],
                        "tabId": 99,
                        "finalText": "Wrong tab response",
                        "url": "https://gemini.google.com/app/wrongtab999",
                    }
                )

            t = threading.Thread(target=responder, daemon=True)
            t.start()

            r1 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_ephemeral": True,
                    "messages": [{"role": "user", "content": "Pin test"}],
                },
            )
            assert r1.status_code == 200
            assert r1.json()["choices"][0]["message"]["content"] == "Pinned ok"

            # Set ext.url to a pre-existing chat before scenario 2
            ext_conn = srv.state.get_active_extension()
            assert ext_conn is not None
            ext_conn.url = "https://gemini.google.com/app/keepme888"

            r2 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_ephemeral": True,
                    "messages": [{"role": "user", "content": "Same ID test"}],
                },
            )
            assert r2.status_code == 200
            assert r2.json()["choices"][0]["message"]["content"] == "Still old chat"

            r3 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_ephemeral": True,
                    "messages": [{"role": "user", "content": "Empty url test"}],
                },
            )
            assert r3.status_code == 200
            assert r3.json()["choices"][0]["message"]["content"] == "No url reported"

            r4 = client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "gemini-web",
                    "stream": False,
                    "x_ephemeral": True,
                    "messages": [{"role": "user", "content": "Tab mismatch test"}],
                },
            )
            assert r4.status_code == 200
            assert r4.json()["choices"][0]["message"]["content"] == "Wrong tab response"

            t.join(timeout=5)
            assert not t.is_alive()
            assert cmds_seen == [
                "NEW_CHAT",
                "SEND_PROMPT",
                "DELETE_CONVERSATION",
                "NEW_CHAT",
                "SEND_PROMPT",
                "NEW_CHAT",
                "SEND_PROMPT",
                "NEW_CHAT",
                "SEND_PROMPT",
            ]
