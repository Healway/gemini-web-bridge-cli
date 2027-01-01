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
    srv.state.stamped_conv_ids.clear()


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



def test_half_width_hollow_brackets_and_timestamp_helpers() -> None:
    assert srv._extract_auto_bracket_title("[AgentA·1231-0930] PR边界复核：请检查") == ("[AgentA·1231-0930] PR边界复核", "")
    assert srv._extract_auto_bracket_title("[AgentB·1231-0930]补丁核查") == ("[AgentB·1231-0930] 补丁核查", "")
    assert srv._extract_auto_bracket_title("[AgentA] 漏时间戳主题：详情") == ("[AgentA] 漏时间戳主题", "")
    assert srv._extract_auto_bracket_title("［Bot·1231-0930］空心括号：详情") == ("［Bot·1231-0930］空心括号", "")
    assert srv._extract_auto_bracket_title("[AgentB]：无主题进前缀模式") == ("", "[AgentB]")
    for bad in (
        "[System Context]\nhello", "[Piped Stdin]\ndiff", "[ERROR] stack",
        "[WARN] slow", "[TODO] clean", "[fix] bug", "[1] item", "[x] done",
        "[v1.2.3] release", "[docs](https://" + "example.com)", "[ref]: https://" + "example.com",
        "[GET] /api/v1/items", "[POST] body", "[README] explain", "[Ref] above",
        "[foo][bar]", "[AgentA] (https://" + "example.com)",
        "［ERROR］ 报错", "［System Context］ 说明", "［1］ 条目",
        "［docs］(https://" + "example.com)", "［foo］［bar］", "［ref］: https://" + "example.com",
    ):
        assert srv._extract_auto_bracket_title(bad) == ("", ""), bad
    assert srv._inject_timestamp_into_tag("[AgentA]", "1231-0930") == ("[AgentA·1231-0930]", True)
    assert srv._inject_timestamp_into_tag("[AgentA·1231-0930]", "1231-1000") == ("[AgentA·1231-0930]", False)
    assert srv._inject_timestamp_into_tag("【BotCLI】", "1231-0930") == ("【BotCLI·1231-0930】", True)
    assert srv._inject_timestamp_into_tag("［Bot］", "1231-0930") == ("［Bot·1231-0930］", True)
    assert srv._ensure_explicit_title_timestamp("[AgentA] 边界复核", "1231-0930") == ("[AgentA·1231-0930] 边界复核", True)
    assert srv._ensure_explicit_title_timestamp("[AgentA·1231-0930] 复核", "1231-1000") == ("[AgentA·1231-0930] 复核", False)
    assert srv._ensure_explicit_title_timestamp("普通手动标题", "1231-0930") == ("普通手动标题", False)
    long_tag, ok = srv._inject_timestamp_into_tag("[" + "A" * 46 + "]", "1231-0930")
    assert ok and len(long_tag) <= 48 and long_tag.endswith("·1231-0930]")
    # Explicit x_title keeps full 46-char leading tag without truncating to 48-char prefix budget
    long_explicit, ok_exp = srv._ensure_explicit_title_timestamp("[" + "A" * 46 + "] 主题", "1231-0930")
    assert ok_exp and long_explicit == "[" + "A" * 46 + "·1231-0930] 主题"
    # Long x_caller (>42 chars) must still close the right bracket within 48 chars
    long_caller_pref = srv._format_title_prefix("", "B" * 50)
    assert len(long_caller_pref) <= 48 and long_caller_pref.startswith("[CLI-") and long_caller_pref.endswith("]")
    long_caller_ts, ok_lct = srv._inject_timestamp_into_tag(long_caller_pref, "1231-0930")
    assert ok_lct and len(long_caller_ts) <= 48 and long_caller_ts.endswith("·1231-0930]")



def test_server_timestamp_and_fallback_prefix_guardrails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", True)
    monkeypatch.setitem(srv.state.config, "auto_fallback_title_prefix", "[CLI]")
    monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "1231-0930")
    base = "https://" + "gemini.google.com/app/"
    sent: List[Dict[str, Any]] = []

    async def fake_req(ext, payload, timeout_s=28.0):
        sent.append(dict(payload))
        return {"type": "CONVERSATION_RENAMED", "ok": True, "title": payload.get("title") or f"{payload.get('prefix', '')} 自动"}

    monkeypatch.setattr(srv.state, "send_ext_request", fake_req)
    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]

    async def run() -> None:
        m1 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=None, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_a",
            started_fresh_chat=True, auto_prompt_text="[AgentA] 漏戳复核：详情",
        )
        assert m1["title_locked"] == "[AgentA·1231-0930] 漏戳复核" and m1["title_locked_applied"]
        m2 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=None, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_b",
            started_fresh_chat=True, auto_prompt_text="普通提问完全漏前缀",
        )
        assert m2["title_prefix"] == "[CLI·1231-0930]" and m2["title_prefix_applied"]
        m3 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=None, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_c",
            started_fresh_chat=True, auto_prompt_text="[ERROR] 报错堆栈",
        )
        assert m3["title_prefix"] == "[CLI·1231-0930]"
        n = len(sent)
        assert await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=None, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_b", post_conv_url=base + "conv_b",
            started_fresh_chat=False, auto_prompt_text="追问",
        ) == {} and len(sent) == n
        lc = srv._parse_conversation_lifecycle_options({"x_caller": "AgentB"}, headers={})
        m5a = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_d",
            started_fresh_chat=True, auto_prompt_text="T1",
        )
        assert m5a["title_prefix"] == "[CLI-AgentB·1231-0930]"
        n2 = len(sent)
        monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "1231-0935")
        m5b = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_d", post_conv_url=base + "conv_d",
            started_fresh_chat=False, auto_prompt_text="T2",
        )
        assert m5b["title_prefix"] == "[CLI-AgentB·1231-0930]"
        assert m5b["title_prefix_effective"] == "[CLI-AgentB·1231-0930]"
        assert m5b["title_prefix_applied"] is False
        assert m5b["title_prefix_skipped"] is True
        assert len(sent) == n2

        # Switching caller on the same conversation must NOT be blocked by previous caller
        lc_agent_a = srv._parse_conversation_lifecycle_options({"x_caller": "AgentA"}, headers={})
        m5c = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_agent_a, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_d", post_conv_url=base + "conv_d",
            started_fresh_chat=False, auto_prompt_text="T3",
        )
        assert m5c["title_prefix"] == "[CLI-AgentA·1231-0935]" and m5c["title_prefix_applied"] is True
        assert len(sent) == n2 + 1

        # Explicit x_title repeated on same conv with auto_title_timestamp=True must dedup & keep original stamp
        monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "1231-0940")
        lc_title = srv._parse_conversation_lifecycle_options({"x_title": "[AgentA] 边界复核"}, headers={})
        mt1 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_title, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_e",
            started_fresh_chat=True, auto_prompt_text="T1",
        )
        assert mt1["title_locked"] == "[AgentA·1231-0940] 边界复核" and mt1["title_locked_applied"] is True
        n_t = len(sent)
        monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "1231-0945")
        mt2 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_title, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_e", post_conv_url=base + "conv_e",
            started_fresh_chat=False, auto_prompt_text="T2",
        )
        assert mt2["title_locked"] == "[AgentA·1231-0940] 边界复核"
        assert mt2["title_locked_effective"] == "[AgentA·1231-0940] 边界复核"
        assert mt2["title_locked_applied"] is False and mt2["title_locked_skipped"] is True
        assert len(sent) == n_t
        # Explicit x_title with a DIFFERENT topic on the same conv MUST rename
        lc_title2 = srv._parse_conversation_lifecycle_options({"x_title": "[AgentA] 新主题"}, headers={})
        mt3 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_title2, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_e", post_conv_url=base + "conv_e",
            started_fresh_chat=False, auto_prompt_text="T3",
        )
        assert mt3["title_locked"] == "[AgentA·1231-0945] 新主题" and mt3["title_locked_applied"] is True
        assert len(sent) == n_t + 1

        # Pre-stamped x_caller must not double-stamp and must dedup on Turn 2
        lc_pre = srv._parse_conversation_lifecycle_options({"x_caller": "AgentB·1231-0930"}, headers={})
        mp1 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_pre, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_f",
            started_fresh_chat=True, auto_prompt_text="T1",
        )
        assert mp1["title_prefix"] == "[CLI-AgentB·1231-0930]" and mp1["title_prefix_applied"] is True
        n_p = len(sent)
        mp2 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_pre, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_f", post_conv_url=base + "conv_f",
            started_fresh_chat=False, auto_prompt_text="T2",
        )
        assert mp2["title_prefix_skipped"] is True and mp2["title_prefix_applied"] is False
        assert len(sent) == n_p

        # auto_lock_bracket_title=False + auto_fallback_title_prefix="[CLI]" still triggers fallback
        monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", False)
        mf = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=None, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_g",
            started_fresh_chat=True, auto_prompt_text="[AgentA] 关掉自动提取走兜底",
        )
        assert mf["title_prefix"] == "[CLI·1231-0945]" and mf["title_prefix_applied"] is True
        monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)

        # auto_title_timestamp=False preserves unstamped behavior and still dedups identical x_caller
        monkeypatch.setitem(srv.state.config, "auto_title_timestamp", False)
        m_nots = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=None, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_h",
            started_fresh_chat=True, auto_prompt_text="[AgentA] 不带戳基线：详情",
        )
        assert m_nots["title_locked"] == "[AgentA] 不带戳基线" and m_nots["title_locked_applied"] is True
        m_nots_c1 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc, ephemeral_started_fresh=False,
            pre_turn_conv_id="", post_conv_url=base + "conv_i",
            started_fresh_chat=True, auto_prompt_text="T1",
        )
        assert m_nots_c1["title_prefix"] == "[CLI-AgentB]" and m_nots_c1["title_prefix_applied"] is True
        n_nt = len(sent)
        m_nots_c2 = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc, ephemeral_started_fresh=False,
            pre_turn_conv_id="conv_i", post_conv_url=base + "conv_i",
            started_fresh_chat=False, auto_prompt_text="T2",
        )
        assert m_nots_c2["title_prefix_skipped"] is True and m_nots_c2["title_prefix_applied"] is False
        assert len(sent) == n_nt

        # Ephemeral deletion clears stamped_conv_ids entry
        srv.state.remember_stamped_conv("conv_eph", "prefix", "[CLI-AgentB]", "[CLI-AgentB·1231-0945]")
        assert "conv_eph" in srv.state.stamped_conv_ids

        async def fake_del(ext_obj, payload, timeout_s=15.0):
            return {"type": "CONVERSATION_DELETED", "ok": True, "url": base}

        monkeypatch.setattr(srv.state, "send_ext_request", fake_del)
        lc_eph = srv._parse_conversation_lifecycle_options({"x_ephemeral": True}, headers={})
        m_eph = await srv._apply_post_turn_lifecycle(
            ext, lifecycle_options=lc_eph, ephemeral_started_fresh=True,
            pre_turn_conv_id="", post_conv_url=base + "conv_eph",
            started_fresh_chat=True, auto_prompt_text="tmp",
        )
        assert m_eph["ephemeral_deleted"] is True
        assert "conv_eph" not in srv.state.stamped_conv_ids

    asyncio.run(run())


def test_timeout_with_new_conversation_applies_best_effort_title_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", True)
    monkeypatch.setitem(srv.state.config, "auto_fallback_title_prefix", "[CLI]")
    srv.state.stamped_conv_ids.clear()

    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    ext.url = "https://gemini.google.com/app"
    sent: List[Dict[str, Any]] = []

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        sent.append(payload)
        if payload["type"] == "NEW_CHAT":
            return {"type": "NEW_CHAT_DONE", "ok": True, "url": "https://gemini.google.com/app", "tabId": 10}
        if payload["type"] == "STOP_TURN":
            return {"type": "STOP_TURN_RESULT", "ok": True, "clickedStop": True}
        if payload["type"] == "RENAME_CONVERSATION":
            return {"type": "CONVERSATION_RENAMED", "ok": True, "title": payload["title"]}
        return {"ok": True}

    async def fake_exec_timeout(*args, **kwargs):
        yield {
            "kind": "error",
            "code": "timeout",
            "error": "Turn timed out after 600s",
            "turn_done_url": "https://gemini.google.com/app/newtimeout123",
            "turn_done_tab_id": 10,
        }

    async def fake_healthy(ext_obj):
        return True

    async def fake_sleep(delay):
        return None

    monkeypatch.setattr(srv.state, "get_active_extension", lambda: ext)
    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)
    monkeypatch.setattr(srv, "execute_web_turn", fake_exec_timeout)
    monkeypatch.setattr(srv, "_ensure_extension_page_healthy", fake_healthy)
    monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "1231-2040")
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    async def run():
        body = {"contents": [{"role": "user", "parts": [{"text": "/new [Agy] 标题测试：请输出内容"}]}]}
        chunks = [c async for c in srv.stream_turn_chunks(body, "gemini-web")]
        assert len(chunks) == 1
        meta = chunks[0].get("guarded_meta") or {}
        assert meta.get("title_locked") == "[Agy·1231-2040] 标题测试"
        assert meta.get("title_locked_applied") is True
        types = [p["type"] for p in sent]
        assert "STOP_TURN" in types and "RENAME_CONVERSATION" in types
        assert types.index("STOP_TURN") < types.index("RENAME_CONVERSATION")
        renames = [p for p in sent if p["type"] == "RENAME_CONVERSATION"]
        assert len(renames) == 1
        assert renames[0]["conversationId"] == "newtimeout123"
        assert renames[0]["title"] == "[Agy·1231-2040] 标题测试"
        assert renames[0]["verifyAfterMs"] == 1200

    asyncio.run(run())


def test_timeout_ephemeral_never_deletes_or_renames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", True)
    srv.state.stamped_conv_ids.clear()

    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    ext.url = "https://gemini.google.com/app"
    sent: List[Dict[str, Any]] = []

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        sent.append(payload)
        if payload["type"] == "NEW_CHAT":
            return {"type": "NEW_CHAT_DONE", "ok": True, "url": "https://gemini.google.com/app", "tabId": 10}
        return {"ok": True}

    async def fake_exec_timeout(*args, **kwargs):
        yield {
            "kind": "error",
            "code": "timeout",
            "error": "Turn timed out after 600s",
            "turn_done_url": "https://gemini.google.com/app/ephtimeout456",
            "turn_done_tab_id": 10,
        }

    async def fake_healthy(ext_obj):
        return True

    monkeypatch.setattr(srv.state, "get_active_extension", lambda: ext)
    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)
    monkeypatch.setattr(srv, "execute_web_turn", fake_exec_timeout)
    monkeypatch.setattr(srv, "_ensure_extension_page_healthy", fake_healthy)

    async def run():
        body = {"contents": [{"role": "user", "parts": [{"text": "[Runner] 临时任务"}]}]}
        lc = {"title": "", "title_prefix": "[Runner]", "caller": "Runner", "ephemeral": True}
        chunks = [c async for c in srv.stream_turn_chunks(body, "gemini-web", lifecycle_options=lc)]
        assert len(chunks) == 1
        assert "guarded_meta" not in chunks[0]
        assert not any(p["type"] in {"DELETE_CONVERSATION", "RENAME_CONVERSATION"} for p in sent)

    asyncio.run(run())


def test_timeout_without_new_conv_id_skips_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", True)
    srv.state.stamped_conv_ids.clear()

    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    ext.url = "https://gemini.google.com/app/existing789"
    sent: List[Dict[str, Any]] = []

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        sent.append(payload)
        if payload["type"] == "NEW_CHAT":
            return {"type": "NEW_CHAT_DONE", "ok": True, "url": "https://gemini.google.com/app", "tabId": 10}
        return {"ok": True}

    async def fake_healthy(ext_obj):
        return True

    monkeypatch.setattr(srv.state, "get_active_extension", lambda: ext)
    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)
    monkeypatch.setattr(srv, "_ensure_extension_page_healthy", fake_healthy)

    async def run():
        # Case 1: /new timeout still on /app (no conv id)
        async def fake_exec_app(*args, **kwargs):
            yield {
                "kind": "error",
                "code": "timeout",
                "error": "Turn timed out",
                "turn_done_url": "https://gemini.google.com/app",
                "turn_done_tab_id": 10,
            }

        monkeypatch.setattr(srv, "execute_web_turn", fake_exec_app)
        body = {"contents": [{"role": "user", "parts": [{"text": "/new [Agy] 空会话"}]}]}
        chunks1 = [c async for c in srv.stream_turn_chunks(body, "gemini-web")]
        assert "guarded_meta" not in chunks1[0]

        # Case 2: timeout URL matches pre_turn_conv_id (no new conversation created)
        ext.url = "https://gemini.google.com/app/existing789"

        async def fake_exec_same(*args, **kwargs):
            yield {
                "kind": "error",
                "code": "timeout",
                "error": "Turn timed out",
                "turn_done_url": "https://gemini.google.com/app/existing789",
                "turn_done_tab_id": 10,
            }

        monkeypatch.setattr(srv, "execute_web_turn", fake_exec_same)
        chunks2 = [c async for c in srv.stream_turn_chunks(body, "gemini-web")]
        assert "guarded_meta" not in chunks2[0]
        assert not any(p["type"] == "RENAME_CONVERSATION" for p in sent)

    asyncio.run(run())


def test_new_chat_unwraps_stacked_raw_web_mcp_and_locks_title(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", True)
    monkeypatch.setitem(srv.state.config, "auto_fallback_title_prefix", "[CLI]")
    srv.state.stamped_conv_ids.clear()

    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    ext.url = "https://gemini.google.com/app"
    captured: List[Dict[str, Any]] = []
    renames: List[Dict[str, Any]] = []
    seq = {"n": 0}

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        if payload["type"] == "NEW_CHAT":
            return {"type": "NEW_CHAT_DONE", "ok": True, "url": "https://gemini.google.com/app", "tabId": 10}
        if payload["type"] == "RENAME_CONVERSATION":
            renames.append(dict(payload))
            return {"type": "CONVERSATION_RENAMED", "ok": True, "title": payload["title"]}
        return {"ok": True}

    async def fake_exec_turn(ext_obj, prompt_text, images, **kwargs):
        seq["n"] += 1
        captured.append({"prompt": prompt_text, "apply_prefix": kwargs.get("apply_prefix")})
        yield {
            "kind": "done",
            "in_tokens": 5,
            "out_tokens": 5,
            "turn_done_url": f"https://gemini.google.com/app/stackconv{seq['n']}",
            "turn_done_tab_id": 10,
        }

    async def fake_healthy(ext_obj):
        return True

    monkeypatch.setattr(srv.state, "get_active_extension", lambda: ext)
    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)
    monkeypatch.setattr(srv, "execute_web_turn", fake_exec_turn)
    monkeypatch.setattr(srv, "_ensure_extension_page_healthy", fake_healthy)
    monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "1231-2040")

    async def run():
        # 1) /new /raw
        c1 = [c async for c in srv.stream_turn_chunks({"contents": [{"role": "user", "parts": [{"text": "/new /raw [Agy] 精简复核：帮我看看改动"}]}]}, "gemini-web")]
        assert captured[-1]["prompt"] == "[Agy] 精简复核：帮我看看改动"
        assert captured[-1]["apply_prefix"] is False
        assert c1[-1]["guarded_meta"]["title_locked"] == "[Agy·1231-2040] 精简复核"

        # 2) /new /web
        c2 = [c async for c in srv.stream_turn_chunks({"contents": [{"role": "user", "parts": [{"text": "/new /web [Agy] 查资料"}]}]}, "gemini-web")]
        assert "Use native Google Search" in captured[-1]["prompt"]
        assert captured[-1]["prompt"].endswith("[Agy] 查资料")
        assert captured[-1]["apply_prefix"] is False
        assert c2[-1]["guarded_meta"]["title_locked"] == "[Agy·1231-2040] 查资料"

        # 3) /new /mcp
        c3 = [c async for c in srv.stream_turn_chunks({"contents": [{"role": "user", "parts": [{"text": "/new /mcp [Agy] 本地命令"}]}]}, "gemini-web")]
        assert captured[-1]["prompt"] == "[Agy] 本地命令"
        assert captured[-1]["apply_prefix"] is True
        assert c3[-1]["guarded_meta"]["title_locked"] == "[Agy·1231-2040] 本地命令"

        # 4) bare /new /raw sends nothing
        before = len(captured)
        c4 = [c async for c in srv.stream_turn_chunks({"contents": [{"role": "user", "parts": [{"text": "/new /raw"}]}]}, "gemini-web")]
        assert len(captured) == before
        assert "Opened a fresh Gemini Web chat" in c4[0]["candidates"][0]["content"]["parts"][0]["text"]

    asyncio.run(run())


def test_timeout_skips_stop_turn_when_no_rename_needed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", False)
    monkeypatch.setitem(srv.state.config, "auto_fallback_title_prefix", "")
    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    ext.url = "https://gemini.google.com/app/someconv123"
    sent: List[Dict[str, Any]] = []

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        sent.append(payload)
        return {"ok": True}

    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)

    async def run():
        res = await srv._apply_timeout_best_effort_title(
            ext,
            lifecycle_options=None,
            ephemeral_req=False,
            pre_turn_conv_id="",
            post_conv_url="https://gemini.google.com/app/newconv123",
            target_tab_id=10,
            turn_done_tab_id=10,
            started_fresh_chat=True,
            auto_prompt_text="普通无前缀提问",
        )
        assert res == {}
        assert sent == []

    asyncio.run(run())


def test_timeout_prefers_stop_turn_url_on_pinned_tab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    monkeypatch.setitem(srv.state.config, "auto_title_timestamp", True)
    monkeypatch.setattr(srv, "_format_title_timestamp", lambda now=None: "0101-2230")
    srv.state.stamped_conv_ids.clear()

    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    ext.tab_id = 99
    ext.url = "https://gemini.google.com/app/otherTabChat"
    sent: List[Dict[str, Any]] = []

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        sent.append(payload)
        if payload["type"] == "STOP_TURN":
            return {
                "type": "STOP_TURN_RESULT",
                "ok": True,
                "clickedStop": True,
                "tabId": 10,
                "url": "https://gemini.google.com/app/pinnednew999",
            }
        if payload["type"] == "RENAME_CONVERSATION":
            return {"type": "CONVERSATION_RENAMED", "ok": True, "title": payload["title"]}
        return {"ok": True}

    async def fake_sleep(delay):
        return None

    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    async def run():
        res = await srv._apply_timeout_best_effort_title(
            ext,
            lifecycle_options=None,
            ephemeral_req=False,
            pre_turn_conv_id="",
            post_conv_url="",
            target_tab_id=10,
            turn_done_tab_id=10,
            started_fresh_chat=True,
            auto_prompt_text="[Agy] 钉住标签页测试：内容",
        )
        assert res["title_locked"] == "[Agy·0101-2230] 钉住标签页测试"
        assert res["title_locked_applied"] is True
        ren = [p for p in sent if p["type"] == "RENAME_CONVERSATION"]
        assert len(ren) == 1
        assert ren[0]["conversationId"] == "pinnednew999"
        assert ren[0]["targetTabId"] == 10

    asyncio.run(run())


def test_timeout_aborts_on_tab_id_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    _reset_bridge_state(tmp_path, monkeypatch)
    monkeypatch.setitem(srv.state.config, "auto_lock_bracket_title", True)
    ext = srv.ExtensionConnection(ws=None, client_id="c1", profile_id="default")  # type: ignore[arg-type]
    sent: List[Dict[str, Any]] = []

    async def fake_ext_req(ext_obj, payload, timeout_s=15.0):
        sent.append(payload)
        return {"ok": True}

    monkeypatch.setattr(srv.state, "send_ext_request", fake_ext_req)

    async def run():
        res = await srv._apply_timeout_best_effort_title(
            ext,
            lifecycle_options=None,
            ephemeral_req=False,
            pre_turn_conv_id="",
            post_conv_url="https://gemini.google.com/app/otherconv888",
            target_tab_id=10,
            turn_done_tab_id=99,
            started_fresh_chat=True,
            auto_prompt_text="[Agy] 串Tab拦截测试",
        )
        assert res == {}
        assert sent == []

    asyncio.run(run())
