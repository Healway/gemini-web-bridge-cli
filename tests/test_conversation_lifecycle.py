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
                        "tabId": 43,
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


def test_format_title_prefix_and_extract_auto_bracket_title() -> None:
    assert srv._format_title_prefix("", "【代码审查】") == "【代码审查】"
    assert srv._format_title_prefix("", "[CLI-DSH]") == "[CLI-DSH]"
    assert srv._format_title_prefix("", "DSH") == "[CLI-DSH]"

    assert srv._extract_auto_bracket_title(
        "【代码审查】验证默认模型与高思考配置：请用一句话回复收到"
    ) == ("【代码审查】验证默认模型与高思考配置", "")

    # Half-width colon without following whitespace (e.g. IP:port) must NOT split the topic
    assert srv._extract_auto_bracket_title(
        "【系统核查】127.0.0.1:18765 端口连通性核查：请检查状态"
    ) == ("【系统核查】127.0.0.1:18765 端口连通性核查", "")

    # Multi-line piped stdin keeps only first-line topic
    assert srv._extract_auto_bracket_title(
        "【CLI任务】审查当前Diff的边界问题\n\n---\n[Piped Stdin]\ndiff --git a/x b/x"
    ) == ("【CLI任务】审查当前Diff的边界问题", "")

    # Tag followed immediately by colon or end-of-line falls back to prefix mode
    assert srv._extract_auto_bracket_title("【代码审查】：无主题直接进正文") == ("", "【代码审查】")
    assert srv._extract_auto_bracket_title("【代码审查】") == ("", "【代码审查】")

    # Plain prompts and English bracket headers must not trigger auto-lock
    assert srv._extract_auto_bracket_title("普通提问内容") == ("", "")
    assert srv._extract_auto_bracket_title("[System Context]\nhello") == ("", "")

    # Internal question mark stays inside topic; over-long caller bracket is not stripped before check
    assert srv._extract_auto_bracket_title("【核查】为什么失败？原因分析：请排查") == (
        "【核查】为什么失败？原因分析",
        "",
    )
    assert srv._is_enabled_flag("false") is False
    assert srv._is_enabled_flag(0) is False
    assert srv._is_enabled_flag("true") is True


def test_parse_lifecycle_options_x_title_and_percent_decoded_headers() -> None:
    from urllib.parse import quote

    opts = srv._parse_conversation_lifecycle_options(
        {"x_title": "【代码审查】自定义完整标题"},
        headers={},
    )
    assert opts["title"] == "【代码审查】自定义完整标题"
    assert opts["ephemeral"] is False

    hdr_opts = srv._parse_conversation_lifecycle_options(
        {},
        headers={"X-Bridge-Title": quote("【代码审查】测试")},
    )
    assert hdr_opts["title"] == "【代码审查】测试"

    eph_opts = srv._parse_conversation_lifecycle_options(
        {"x_title": "【代码审查】临时会话", "x_ephemeral": True},
        headers={},
    )
    assert eph_opts["title"] == ""
    assert eph_opts["title_prefix"] == ""
    assert eph_opts["ephemeral"] is True

    with pytest.raises(HTTPException) as exc:
        srv._parse_conversation_lifecycle_options({"x_title": 123})
    assert exc.value.status_code == 400


def test_gemini_sse_auto_locks_bracket_title_only_on_fresh_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _reset_bridge_state(tmp_path, monkeypatch)
    token = srv.state.token
    headers = {"x-goog-api-key": token}
    rename_cmds: List[Dict[str, Any]] = []

    with TestClient(srv.app) as client:
        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.14-bridge",
                    "clientId": "mock_sse_title",
                    "profileId": "default",
                    "tabId": 77,
                    "url": "https://gemini.google.com/app",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            def responder() -> None:
                # Turn 1: fresh /app -> /app/freshconv111 => MUST send RENAME_CONVERSATION with full locked title
                c1 = ws.receive_json()
                assert c1["type"] == "SEND_PROMPT"
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c1["turnId"],
                        "finalText": "收到",
                        "url": "https://gemini.google.com/app/freshconv111",
                    }
                )
                r1 = ws.receive_json()
                rename_cmds.append(r1)
                assert r1["type"] == "RENAME_CONVERSATION"
                assert r1["title"] == "【代码审查】验证默认模型与高思考配置"
                assert r1["conversationId"] == "freshconv111"
                assert r1["settleTitleMs"] > 0
                assert r1["verifyAfterMs"] > 0
                ws.send_json(
                    {
                        "type": "CONVERSATION_RENAMED",
                        "requestId": r1["requestId"],
                        "ok": True,
                        "title": r1["title"],
                    }
                )

                # Turn 2: already on /app/freshconv111 => MUST NOT auto-rename again
                c2 = ws.receive_json()
                assert c2["type"] == "SEND_PROMPT"
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c2["turnId"],
                        "finalText": "第二轮回复",
                        "url": "https://gemini.google.com/app/freshconv111",
                    }
                )

                # Turn 3: explicit x_title on existing chat MUST rename
                c3 = ws.receive_json()
                assert c3["type"] == "SEND_PROMPT"
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": c3["turnId"],
                        "finalText": "第三轮回复",
                        "url": "https://gemini.google.com/app/freshconv111",
                    }
                )
                r3 = ws.receive_json()
                rename_cmds.append(r3)
                assert r3["type"] == "RENAME_CONVERSATION"
                assert r3["title"] == "【代码审查】手动覆盖标题"
                ws.send_json(
                    {
                        "type": "CONVERSATION_RENAMED",
                        "requestId": r3["requestId"],
                        "ok": True,
                        "title": r3["title"],
                    }
                )

            t = threading.Thread(target=responder, daemon=True)
            t.start()

            resp1 = client.post(
                "/v1beta/models/gemini-web:streamGenerateContent?alt=sse",
                headers=headers,
                json={
                    "contents": [
                        {
                            "role": "user",
                            "parts": [
                                {"text": "/raw 【代码审查】验证默认模型与高思考配置：请简短回复"}
                            ],
                        }
                    ]
                },
            )
            assert resp1.status_code == 200
            assert "收到" in resp1.text

            resp2 = client.post(
                "/v1beta/models/gemini-web:streamGenerateContent?alt=sse",
                headers=headers,
                json={
                    "contents": [
                        {
                            "role": "user",
                            "parts": [{"text": "/raw 【代码审查】第二轮追问：不该重命名"}],
                        }
                    ]
                },
            )
            assert resp2.status_code == 200
            assert "第二轮回复" in resp2.text

            resp3 = client.post(
                "/v1beta/models/gemini-web:streamGenerateContent?alt=sse",
                headers=headers,
                json={
                    "x_title": "【代码审查】手动覆盖标题",
                    "contents": [
                        {
                            "role": "user",
                            "parts": [{"text": "请回复"}],
                        }
                    ],
                },
            )
            assert resp3.status_code == 200
            assert "第三轮回复" in resp3.text

            t.join(timeout=5)
            assert not t.is_alive()
            assert len(rename_cmds) == 2


def test_cli_stream_plain_forwards_lifecycle_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    from bridge import cli

    captured: Dict[str, Any] = {}

    class FakeResponse:
        status_code = 200

        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def iter_lines(self):
            yield 'data: {"candidates":[{"content":{"parts":[{"text":"OK"}]}}]}'
            yield 'data: {"candidates":[{"content":{"parts":[{"text":""}]},"finishReason":"STOP"}],"guarded_meta":{"title_locked":"【代码审查】标题透传测试","title_locked_applied":true}}'

    class FakeClient:
        def stream(self, method: str, url: str, headers=None, json=None, timeout=None):
            captured["method"] = method
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResponse()

    rc = cli.stream_plain(
        FakeClient(),  # type: ignore[arg-type]
        "http://127.0.0.1:18765",
        "tok",
        "/raw 【代码审查】标题透传测试：ok",
        json_output=True,
        caller="【代码审查】",
        title="【代码审查】标题透传测试",
        title_prefix="【代码审查】",
        ephemeral=False,
    )
    assert rc == 0
    assert captured["json"]["x_title"] == "【代码审查】标题透传测试"
    assert captured["json"]["x_title_prefix"] == "【代码审查】"
    assert captured["json"]["x_caller"] == "【代码审查】"
    assert "x_ephemeral" not in captured["json"]


def test_cli_stream_plain_emits_meta_in_json(capsys: pytest.CaptureFixture[str]) -> None:
    import json as _json
    from bridge import cli

    class FakeResponse:
        status_code = 200

        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def iter_lines(self):
            yield 'data: {"candidates":[{"content":{"parts":[{"text":"OK"}]}}]}'
            yield 'data: {"candidates":[{"content":{"parts":[{"text":""}]},"finishReason":"STOP"}],"guarded_meta":{"title_locked":"【代码审查】元信息透出","title_locked_applied":true}}'

    class FakeClient:
        def stream(self, method: str, url: str, headers=None, json=None, timeout=None):
            return FakeResponse()

    rc = cli.stream_plain(
        FakeClient(),  # type: ignore[arg-type]
        "http://127.0.0.1:18765",
        "tok",
        "/raw 【代码审查】元信息透出：test",
        json_output=True,
    )
    assert rc == 0
    parsed = _json.loads(capsys.readouterr().out)
    assert parsed["ok"] is True
    assert parsed["meta"]["title_locked_applied"] is True
