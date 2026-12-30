"""Unit & mock-WebSocket integration tests for Gemini Web Local Bridge."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from bridge import server as srv
from bridge.features.context_inject import expand_prompt_mentions
from bridge.gemini_sse import (
    estimate_tokens,
    extract_latest_user_turn,
    parse_img_directives,
    parse_slash_directive,
)

# 1x1 valid transparent PNG
TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def parse_sse_events(raw_text: str) -> List[Dict[str, Any]]:
    frames: List[Dict[str, Any]] = []
    for line in raw_text.splitlines():
        if line.startswith("data: "):
            frames.append(json.loads(line[6:]))
    return frames


def concat_sse_text(frames: List[Dict[str, Any]]) -> str:
    out: List[str] = []
    for f in frames:
        for cand in f.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                if isinstance(part, dict) and part.get("text"):
                    out.append(part["text"])
    return "".join(out)


def test_token_estimation_and_directives(tmp_path: Path) -> None:
    assert estimate_tokens("hello world") >= 2
    assert estimate_tokens("你好世界") == 6

    img_dir = tmp_path / "dir with spaces"
    img_dir.mkdir()
    img1 = img_dir / "shot 1.png"
    img1.write_bytes(base64.b64decode(TINY_PNG_B64))
    img2 = tmp_path / "shot2.jpg"
    img2.write_bytes(b"\xff\xd8\xff\xd9")

    text = f'Describe @img:"{img1}" and @img:{img2} please'
    cleaned, imgs, errs = parse_img_directives(text)
    assert not errs
    assert len(imgs) == 2
    assert imgs[0]["mimeType"] == "image/png"
    assert imgs[1]["mimeType"] == "image/jpeg"
    assert "@img:" not in cleaned
    assert "Describe" in cleaned and "please" in cleaned

    assert parse_slash_directive("/status").command == "status"
    assert parse_slash_directive("/search latest python").command == "web"
    assert parse_slash_directive("/search latest python").arg == "latest python"
    assert parse_slash_directive("/raw 1+1").command == "raw"
    assert parse_slash_directive("/handoff continue task").command == "handoff"
    assert parse_slash_directive("/handoff continue task").arg == "continue task"
    assert parse_slash_directive("plain message").command is None


def test_user_image_directives_do_not_scan_attached_source(tmp_path: Path) -> None:
    screenshot = tmp_path / "shot.png"
    screenshot.write_bytes(base64.b64decode(TINY_PNG_B64))
    source = 'def help_text():\n    return "Use @img:missing.png to attach an image"\n'
    (tmp_path / "cli.py").write_text(source, encoding="utf-8")
    prompt = expand_prompt_mentions(
        f'@file:cli.py @img:"{screenshot}" 看一下这个', tmp_path
    ).prompt

    parsed = extract_latest_user_turn(
        {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    )

    assert parsed.image_errors == []
    assert [image["filename"] for image in parsed.images] == ["shot.png"]
    assert parsed.text.startswith("`cli.py` 看一下这个\n")
    assert source in parsed.text.replace("\r\n", "\n")


def test_unknown_home_user_in_attachment_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    unknown_home = "~gemini_bridge_test_nonexistent_user"
    literal_home = tmp_path / unknown_home
    literal_home.mkdir()
    (literal_home / "source.py").write_text("local relative file", encoding="utf-8")
    (literal_home / "image.png").write_bytes(base64.b64decode(TINY_PNG_B64))
    file_prompt = f"Read @file:{unknown_home}/source.py"
    result = expand_prompt_mentions(file_prompt, tmp_path)
    assert result.prompt == file_prompt
    assert len(result.warnings) == 1
    assert unknown_home in result.warnings[0] and (
        "not found" in result.warnings[0] or "未找到" in result.warnings[0]
    )

    cleaned, images, errors = parse_img_directives(f"Read @img:{unknown_home}/image.png")
    assert cleaned == "Read"
    assert images == []
    assert errors == [f"Image not found: `{unknown_home}/image.png`"]


def test_drop_tools_and_extract_last_user() -> None:
    body = {
        "tools": [{"functionDeclarations": [{"name": "shell", "description": "x" * 2000}]}],
        "systemInstruction": {"parts": [{"text": "Huge system prompt"}]},
        "contents": [
            {"role": "user", "parts": [{"text": "earlier message"}]},
            {"role": "model", "parts": [{"text": "earlier reply"}]},
            {"role": "user", "parts": [{"text": "latest prompt"}]},
        ],
    }
    parsed = extract_latest_user_turn(body)
    assert parsed.text == "latest prompt"
    assert parsed.dropped_bytes > 2000

    # Verify agy CLI <USER_REQUEST> envelope unwrapping
    agy_wrapped = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "<USER_REQUEST>\n/status\n</USER_REQUEST>\n"
                            "<ADDITIONAL_METADATA>\nThe current local time is: 2026-11-28.\n</ADDITIONAL_METADATA>\n"
                            "<USER_SETTINGS_CHANGE>\nModel Selection changed.\n</USER_SETTINGS_CHANGE>"
                        )
                    }
                ],
            }
        ]
    }
    parsed_wrapped = extract_latest_user_turn(agy_wrapped)
    assert parsed_wrapped.text == "/status"
    assert parsed_wrapped.is_agy_aux_request is False
    assert parse_slash_directive(parsed_wrapped.text).command == "status"

    # Verify agy CLI internal background title/summary request is detected & short-circuited
    agy_aux = {
        "systemInstruction": {"parts": [{"text": "S" * 30000}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": "The following is a conversation to summarize for a short title."}],
            }
        ],
    }
    parsed_aux = extract_latest_user_turn(agy_aux)
    assert parsed_aux.is_agy_aux_request is True


def test_bridge_api_and_mock_extension_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Isolate temp dirs for tests so real user media/handoffs/usage logs stay spotless
    monkeypatch.setattr(srv, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", tmp_path / "usage.jsonl")
    (tmp_path / "handoffs").mkdir()
    monkeypatch.setattr(srv.state, "media_store", srv.MediaStore(tmp_path / "media"))
    monkeypatch.setitem(srv.state.config.setdefault("mcp_prefix", {}), "mode", "first_turn")
    srv.state.session.reset()
    srv.state.session.pending_handoff_brief = ""
    srv.state.official_usage.clear()
    srv.state.quota_notices.clear()
    srv.state.extensions.clear()

    token = srv.state.token
    headers = {"x-goog-api-key": token}

    with TestClient(srv.app) as client:
        # 1) Auth check
        r_unauth = client.get("/v1beta/models")
        assert r_unauth.status_code == 401

        r_models = client.get("/v1beta/models", headers=headers)
        assert r_models.status_code == 200
        model_names = [m["name"] for m in r_models.json()["models"]]
        assert "models/gemini-4-hydrogen-low" in model_names

        # 1.5) agy interactive TUI flash-lite background request is short-circuited without touching extension
        r_fl = client.post(
            "/v1beta/models/gemini-3.1-flash-lite-preview:streamGenerateContent?alt=sse",
            headers=headers,
            json={"contents": [{"role": "user", "parts": [{"text": "你好"}]}]},
        )
        assert r_fl.status_code == 200
        assert "你好" in concat_sse_text(parse_sse_events(r_fl.text))

        # 2) /status without extension connected
        r_status = client.post(
            "/v1beta/models/gemini-4-hydrogen-low:streamGenerateContent?alt=sse",
            headers=headers,
            json={"contents": [{"role": "user", "parts": [{"text": "/status"}]}]},
        )
        assert r_status.status_code == 200
        frames = parse_sse_events(r_status.text)
        txt = concat_sse_text(frames)
        assert "Gemini Web Bridge Status" in txt
        assert "DISCONNECTED" in txt
        assert frames[-1]["candidates"][0]["finishReason"] == "STOP"

        # 3) Connect mock extension WS and run end-to-end flows
        recorded_commands: List[Dict[str, Any]] = []

        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.1-bridge",
                    "clientId": "mock_ext",
                    "profileId": "default",
                    "tabId": 42,
                    "url": "https://gemini.google.com/app",
                    "activeModel": "2.5 Pro",
                    "availableModels": ["2.5 Pro", "2.5 Flash", "Thinking"],
                    "aaStats": {"todayClicks": 3, "totalClicks": 17},
                    "editorReady": True,
                }
            )
            # Drain health check
            assert client.get("/api/health").json()["extension_connected"] is True

            def mock_ext_responder(expected_count: int) -> None:
                for _ in range(expected_count):
                    cmd = ws.receive_json()
                    recorded_commands.append(cmd)
                    ctype = cmd["type"]
                    if ctype == "SEND_PROMPT":
                        tid = cmd["turnId"]
                        text_in = cmd["text"]
                        if "Summarize our current session" in text_in:
                            ws.send_json({"type": "STREAM_DELTA", "turnId": tid, "delta": "Brief: Goal=Test, Verified=OK."})
                            ws.send_json({"type": "TURN_DONE", "turnId": tid, "finalText": "Brief: Goal=Test, Verified=OK.", "toolCards": 0})
                        else:
                            ws.send_json({"type": "TURN_STAGE", "turnId": tid, "stage": "tool_call"})
                            ws.send_json({"type": "STREAM_DELTA", "turnId": tid, "delta": "Hello "})
                            ws.send_json({"type": "STREAM_DELTA", "turnId": tid, "delta": "from Gemini Web!"})
                            if "draw" in text_in.lower():
                                ws.send_json(
                                    {
                                        "type": "OUTPUT_IMAGES",
                                        "turnId": tid,
                                        "images": [{"mimeType": "image/png", "dataBase64": TINY_PNG_B64, "alt": "Test Pic"}],
                                    }
                                )
                            ws.send_json({"type": "TURN_DONE", "turnId": tid, "finalText": "Hello from Gemini Web!", "toolCards": 2, "activeModel": "2.5 Pro"})
                    elif ctype == "NEW_CHAT":
                        ws.send_json({"type": "NEW_CHAT_DONE", "requestId": cmd["requestId"], "ok": True, "url": "https://gemini.google.com/app"})
                    elif ctype == "LIST_MODELS":
                        ws.send_json({"type": "MODELS_LIST", "requestId": cmd["requestId"], "activeModel": "2.5 Pro", "models": ["2.5 Pro", "Thinking", "Flash"]})
                    elif ctype == "SWITCH_MODEL":
                        ws.send_json({"type": "MODELS_LIST", "requestId": cmd["requestId"], "switched": True, "activeModel": "Thinking", "models": ["2.5 Pro", "Thinking", "Flash"]})
                    elif ctype == "FETCH_OFFICIAL_USAGE":
                        ws.send_json(
                            {
                                "type": "OFFICIAL_USAGE",
                                "requestId": cmd["requestId"],
                                "currentPct": 18,
                                "currentReset": "Resets at 4:00 PM",
                                "weeklyPct": 42,
                                "weeklyReset": "Resets Mon",
                                "fetchedAt": "2026-11-28T10:40:00Z",
                            }
                        )

            # A) Normal turn with MCP prefix + generated image output + tool_call stage
            t = threading.Thread(target=mock_ext_responder, args=(1,))
            t.start()
            r_turn = client.post(
                "/v1beta/models/gemini-4-hydrogen-low:streamGenerateContent?alt=sse",
                headers=headers,
                json={
                    "tools": [{"functionDeclarations": [{"name": "unused"}]}],
                    "contents": [{"role": "user", "parts": [{"text": "draw a cat"}]}],
                },
            )
            t.join(timeout=5)
            assert r_turn.status_code == 200
            frames = parse_sse_events(r_turn.text)
            full_reply = concat_sse_text(frames)
            assert "invoking MCP tool" in full_reply
            assert "Hello from Gemini Web!" in full_reply
            assert "[Generated Image 1](file:///" in full_reply
            assert frames[-1]["usageMetadata"]["totalTokenCount"] > 0
            assert recorded_commands[-1]["prefixConfig"]["apply"] is True
            expected_mcp = srv.state.config.get("mcp_prefix", {})
            assert recorded_commands[-1]["prefixConfig"]["app_name"] == expected_mcp.get("app_name", "Local Shell Mcp")
            assert recorded_commands[-1]["prefixConfig"]["chip_query"] == expected_mcp.get("chip_query", "Local")

            # B) /raw and /web bypass MCP prefix
            t = threading.Thread(target=mock_ext_responder, args=(2,))
            t.start()
            r_raw = client.post(
                "/v1beta/models/gemini-web:generateContent",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "/raw 1+1"}]}]},
            )
            r_web = client.post(
                "/v1beta/models/gemini-web:generateContent",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "/web latest local-shell-mcp"}]}]},
            )
            t.join(timeout=5)
            assert r_raw.status_code == 200
            assert r_web.status_code == 200
            assert recorded_commands[-2]["prefixConfig"]["apply"] is False
            assert recorded_commands[-1]["prefixConfig"]["apply"] is False
            assert "Google Search" in recorded_commands[-1]["text"]

            # C) /model list & switch + /usage official sync
            t = threading.Thread(target=mock_ext_responder, args=(3,))
            t.start()
            r_m1 = client.post("/v1beta/models/gemini-web:generateContent", headers=headers, json={"contents": [{"role": "user", "parts": [{"text": "/model"}]}]})
            r_m2 = client.post("/v1beta/models/gemini-web:generateContent", headers=headers, json={"contents": [{"role": "user", "parts": [{"text": "/model Thinking"}]}]})
            r_u = client.post("/v1beta/models/gemini-web:generateContent", headers=headers, json={"contents": [{"role": "user", "parts": [{"text": "/usage"}]}]})
            t.join(timeout=5)
            assert "2.5 Pro" in r_m1.json()["candidates"][0]["content"]["parts"][0]["text"]
            assert "Thinking" in r_m2.json()["candidates"][0]["content"]["parts"][0]["text"]
            usage_txt = r_u.json()["candidates"][0]["content"]["parts"][0]["text"]
            assert "18% used" in usage_txt and "42% used" in usage_txt

            # D) /handoff saves file, opens NEW_CHAT, resets counters, and seeds next turn
            t = threading.Thread(target=mock_ext_responder, args=(3,))
            t.start()
            r_ho = client.post(
                "/v1beta/models/gemini-web:streamGenerateContent?alt=sse",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "/handoff"}]}]},
            )
            ho_txt = concat_sse_text(parse_sse_events(r_ho.text))
            assert "Session Handoff Complete" in ho_txt
            assert srv.state.session.turn_count == 0
            assert len(list((tmp_path / "handoffs").glob("*.md"))) == 1

            # Next turn should automatically carry [Session Handoff Brief]
            r_next = client.post(
                "/v1beta/models/gemini-web:generateContent",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "continue work"}]}]},
            )
            t.join(timeout=5)
            assert r_next.status_code == 200
            assert "[Session Handoff Brief]" in recorded_commands[-1]["text"]
            assert "Brief: Goal=Test, Verified=OK." in recorded_commands[-1]["text"]


def test_external_client_context_and_function_response_preserved() -> None:
    body = {
        "systemInstruction": {"parts": [{"text": "Workspace is D:/my-app. Always use TypeScript."}]},
        "contents": [
            {"role": "user", "parts": [{"text": "Read package.json"}]},
            {"role": "model", "parts": [{"text": "I checked package.json, React 19 is installed."}]},
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "read_file", "response": {"content": "{\"name\":\"demo\"}"}}},
                    {"text": "Now add a build script."},
                ],
            },
        ],
    }
    parsed = extract_latest_user_turn(body)
    assert "Workspace is D:/my-app" in parsed.system_text
    assert "React 19 is installed" in parsed.history_text
    assert parsed.history_turns == 2
    assert "read_file" in parsed.text
    assert "Now add a build script." in parsed.text

    # Giant >24KB agy-style systemInstruction is still skipped to avoid bloating Gemini Web
    giant_body = {
        "systemInstruction": {"parts": [{"text": "X" * 30000}]},
        "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
    }
    assert extract_latest_user_turn(giant_body).system_text == ""


def test_streaming_emits_missing_tail_and_filters_thought_in_non_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(srv, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", tmp_path / "usage.jsonl")
    (tmp_path / "handoffs").mkdir()
    monkeypatch.setattr(srv.state, "media_store", srv.MediaStore(tmp_path / "media"))
    srv.state.session.reset()
    srv.state.session.pending_handoff_brief = ""
    srv.state.extensions.clear()

    token = srv.state.token
    headers = {"x-goog-api-key": token}
    sent_prompts: List[str] = []

    with TestClient(srv.app) as client:
        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.1-bridge",
                    "clientId": "mock_tail",
                    "profileId": "default",
                    "tabId": 99,
                    "url": "https://gemini.google.com/app",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            def responder() -> None:
                for _ in range(2):
                    cmd = ws.receive_json()
                    if cmd["type"] != "SEND_PROMPT":
                        continue
                    sent_prompts.append(cmd["text"])
                    tid = cmd["turnId"]
                    ws.send_json({"type": "THOUGHT_DELTA", "turnId": tid, "delta": "internal thought"})
                    ws.send_json({"type": "STREAM_DELTA", "turnId": tid, "delta": "Hello "})
                    # Simulate trailing chars rendered right at TURN_DONE (never sent as STREAM_DELTA)
                    ws.send_json(
                        {
                            "type": "TURN_DONE",
                            "turnId": tid,
                            "finalText": "Hello complete tail!",
                            "toolCards": 0,
                        }
                    )

            t = threading.Thread(target=responder)
            t.start()
            # 1) SSE request with systemInstruction + prior history
            r_sse = client.post(
                "/v1beta/models/gemini-web:streamGenerateContent?alt=sse",
                headers=headers,
                json={
                    "systemInstruction": {"parts": [{"text": "Project: T3Demo"}]},
                    "contents": [
                        {"role": "user", "parts": [{"text": "Step 1"}]},
                        {"role": "model", "parts": [{"text": "Step 1 done"}]},
                        {"role": "user", "parts": [{"text": "Step 2"}]},
                    ],
                },
            )
            # 2) Non-streaming generateContent should filter out thought and include full tail
            r_gen = client.post(
                "/v1beta/models/gemini-web:generateContent",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "Ping"}]}]},
            )
            t.join(timeout=5)

            assert r_sse.status_code == 200
            sse_body = concat_sse_text(parse_sse_events(r_sse.text))
            assert "Hello complete tail!" in sse_body
            assert "Project: T3Demo" in sent_prompts[0]
            assert "Step 1 done" in sent_prompts[0]

            assert r_gen.status_code == 200
            gen_txt = r_gen.json()["candidates"][0]["content"]["parts"][0]["text"]
            assert gen_txt == "Hello complete tail!"
            assert "internal thought" not in gen_txt


def test_config_default_model_and_thinking_level_forwarded(tmp_path: Path, monkeypatch) -> None:
    """/api/config persists gemini_model & thinking_level and execute_web_turn forwards them in SEND_PROMPT."""
    from fastapi.testclient import TestClient

    from bridge import server as srv

    cfg_copy = json.loads(json.dumps(srv.state.config))
    cfg_copy["gemini_mode"] = "chat"
    cfg_copy["gemini_model"] = ""
    cfg_copy["thinking_level"] = ""
    monkeypatch.setattr(srv, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(srv.state, "config", cfg_copy)
    srv.state.session.reset()
    token = srv.state.token
    headers = {"x-goog-api-key": token}
    sent_payloads = []

    with TestClient(srv.app) as client:
        r_cfg = client.post(
            "/api/config",
            json={"gemini_mode": "chat", "gemini_model": "Neon", "thinking_level": "high"},
        )
        assert r_cfg.status_code == 200
        saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert saved["gemini_mode"] == "chat"
        assert saved["gemini_model"] == "Neon"
        assert saved["thinking_level"] == "high"

        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.14-bridge",
                    "clientId": "mock_pref",
                    "profileId": "default",
                    "tabId": 101,
                    "url": "https://gemini.google.com/app",
                    "activeModel": "Hydrogen",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            def responder() -> None:
                cmd = ws.receive_json()
                sent_payloads.append(cmd)
                ws.send_json(
                    {
                        "type": "TURN_DONE",
                        "turnId": cmd["turnId"],
                        "finalText": "OK",
                        "toolCards": 0,
                    }
                )

            t = threading.Thread(target=responder)
            t.start()
            resp = client.post(
                "/v1beta/models/gemini-web:generateContent",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
            )
            t.join(timeout=5)

            assert resp.status_code == 200
            assert len(sent_payloads) == 1
            assert sent_payloads[0]["preferredMode"] == "chat"
            assert sent_payloads[0]["preferredModel"] == "Neon"
            assert sent_payloads[0]["preferredThinkingLevel"] == "high"
