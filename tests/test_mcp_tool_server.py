"""Zero-dependency unit tests for bridge/mcp_tool_server.py."""

from __future__ import annotations

import datetime as _dt
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridge import mcp_tool_server as mcp  # noqa: E402


class _MockBridgeState:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.health: Dict[str, Any] = {
            "ok": True,
            "version": "1.4.6",
            "extension_connected": True,
            "page_healthy": True,
            "busy": False,
            "active_profile": "default",
        }
        self.state: Dict[str, Any] = {
            "extension": {
                "active_model": "Pro",
                "thinking_level": "High",
                "chat_mode": "Chat",
            }
        }
        self.chat_reply = "Concise review reply."
        self.chat_reasoning = "Step 1: analyze code."
        self.callback_status = 200
        self.callback_response: Dict[str, Any] = {
            "ok": True,
            "target": "https://gemini.google.com/app/abcdef123456",
            "reply": "Callback delivered.",
            "restored": True,
        }
        self.calls: List[Dict[str, Any]] = []


def _make_handler(mock: _MockBridgeState):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            mock.calls.append({"method": "GET", "path": self.path})
            if self.path == "/api/health":
                self._send_json(200, mock.health)
            elif self.path == "/api/state":
                self._send_json(200, mock.state)
            else:
                self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            body = json.loads(raw)
            mock.calls.append({"method": "POST", "path": self.path, "body": body})
            if self.path == "/api/session/new":
                self._send_json(200, {"ok": True})
            elif self.path == "/v1/chat/completions":
                self._send_json(
                    200,
                    {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": mock.chat_reply,
                                    "reasoning_content": mock.chat_reasoning,
                                }
                            }
                        ]
                    },
                )
            elif self.path == "/api/callback":
                self._send_json(mock.callback_status, mock.callback_response)
            else:
                self._send_json(404, {"ok": False, "error": "not_found"})

    return _Handler


class TestMcpToolServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mock = _MockBridgeState()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(cls.mock))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self) -> None:
        self.mock.reset()
        self.tmp = tempfile.TemporaryDirectory(prefix="gwb_mcp_test_")
        self.tmp_path = Path(self.tmp.name)
        self.cfg_path = self.tmp_path / "config.json"
        self.sec_path = self.tmp_path / "secrets.json"
        self.overflow_dir = self.tmp_path / "overflow"
        self.cfg_path.write_text(json.dumps({"host": "127.0.0.1", "port": self.port}), encoding="utf-8")
        self.sec_path.write_text(json.dumps({"bridge_token": "test-local-token"}), encoding="utf-8")

        self._orig_cfg_path = mcp.CONFIG_PATH
        self._orig_sec_path = mcp.SECRETS_PATH
        self._orig_cfg = mcp._CFG
        mcp.CONFIG_PATH = self.cfg_path
        mcp.SECRETS_PATH = self.sec_path
        mcp._CFG = mcp.ServerConfig(
            server_name="gemini-web-bridge",
            default_caller="Agent",
            bracket_style="ascii",
            max_utf16_chars=3500,
            overflow_dir=self.overflow_dir,
        )

    def tearDown(self) -> None:
        mcp.CONFIG_PATH = self._orig_cfg_path
        mcp.SECRETS_PATH = self._orig_sec_path
        mcp._CFG = self._orig_cfg
        self.tmp.cleanup()

    def test_initialize_tools_list_and_generic_naming(self) -> None:
        init_resp = mcp._handle_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            }
        )
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "gemini-web-bridge")
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], mcp.SERVER_VERSION)

        list_resp = mcp._handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert list_resp is not None
        names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "gemini_web_consult",
                "gemini_web_callback",
                "gemini_web_status",
                "gemini_web_ask",
                "gemini_web_search",
            ],
        )
        self.assertTrue(all(n.startswith("gemini_web_") for n in names))
        blob = json.dumps(list_resp, ensure_ascii=False)
        self.assertNotIn("bridge_token", blob)

    def test_status_healthy_disconnected_and_unhealthy(self) -> None:
        res_ok = mcp._tool_status()
        self.assertFalse(res_ok["isError"])
        self.assertIn("Page Health: healthy", res_ok["content"][0]["text"])

        self.mock.health["extension_connected"] = False
        res_disc = mcp._tool_status()
        self.assertTrue(res_disc["isError"])
        self.assertIn("disconnected", res_disc["content"][0]["text"])

        self.mock.health["extension_connected"] = True
        self.mock.health["page_healthy"] = False
        self.mock.health["page_issue"] = "sidebar_empty"
        res_bad = mcp._tool_status()
        self.assertTrue(res_bad["isError"])
        self.assertIn("sidebar_empty", res_bad["content"][0]["text"])

    def test_bracket_styles_ascii_and_fullwidth(self) -> None:
        fixed = _dt.datetime(2026, 12, 31, 14, 20, tzinfo=_dt.timezone.utc)
        p_ascii, title_ascii, tag_ascii = mcp._format_bridge_prompt(
            "Review this diff",
            mode="raw",
            directives=[],
            auto_bracket_prefix=True,
            bracket_style="ascii",
            caller="Codex",
            topic="API Review",
            now=fixed,
        )
        self.assertEqual(tag_ascii, "[Codex·1231-1420]")
        self.assertEqual(title_ascii, "[Codex·1231-1420] API Review")
        self.assertTrue(p_ascii.startswith("/raw [Codex·1231-1420] API Review: Review this diff"))

        p_fw, title_fw, tag_fw = mcp._format_bridge_prompt(
            "Review this diff",
            mode="raw",
            directives=[],
            auto_bracket_prefix=True,
            bracket_style="fullwidth",
            caller="Agent",
            topic="DiffCheck",
            now=fixed,
        )
        self.assertEqual(tag_fw, "【Agent·1231-1420】")
        self.assertEqual(title_fw, "【Agent·1231-1420】DiffCheck")
        self.assertTrue(p_fw.startswith("/raw 【Agent·1231-1420】DiffCheck：Review this diff"))
        self.assertIsNone(re.search(r"】[\s\-]", p_fw))

    def test_consult_reasoning_toggle_session_new_and_utf16_overflow(self) -> None:
        self.mock.chat_reply = "Hello " + ("😀中文测试" * 700)
        res = mcp._handle_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "gemini_web_consult",
                    "arguments": {
                        "prompt": "Check architecture",
                        "topic": "Arch",
                        "new_chat": True,
                    },
                },
            }
        )
        assert res is not None
        self.assertFalse(res["result"]["isError"])
        text = res["result"]["content"][0]["text"]
        self.assertNotIn("<details>", text)
        self.assertLess(mcp.utf16_len(text), 3500)
        self.assertIn("[Full output saved to]", text)
        saved_files = list(self.overflow_dir.glob("*.md"))
        self.assertEqual(len(saved_files), 1)
        self.assertEqual(saved_files[0].read_text(encoding="utf-8"), self.mock.chat_reply)

        post_paths = [c["path"] for c in self.mock.calls if c["method"] == "POST"]
        self.assertEqual(post_paths, ["/api/session/new", "/v1/chat/completions"])
        chat_body = [c["body"] for c in self.mock.calls if c["path"] == "/v1/chat/completions"][0]
        self.assertIn("x_title_prefix", chat_body)
        self.assertIn("x_title", chat_body)

        self.mock.chat_reply = "Short answer."
        self.mock.calls.clear()
        res_inc = mcp._handle_request(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "gemini_web_consult",
                    "arguments": {
                        "prompt": "Explain step by step",
                        "include_reasoning": True,
                        "new_chat": False,
                    },
                },
            }
        )
        assert res_inc is not None
        inc_text = res_inc["result"]["content"][0]["text"]
        self.assertIn("<details>", inc_text)
        self.assertIn("Step 1: analyze code.", inc_text)
        self.assertIn("Short answer.", inc_text)

    def test_callback_success_validation_busy_and_overflow(self) -> None:
        # Missing required fields rejected before hitting HTTP.
        res_missing = mcp._callback_bridge(target="", message="hi")
        self.assertTrue(res_missing["isError"])
        self.assertEqual(self.mock.calls, [])

        res_ok = mcp._handle_request(
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "tools/call",
                "params": {
                    "name": "gemini_web_callback",
                    "arguments": {
                        "target": "c_abcdef123456",
                        "message": "Build finished.",
                        "caller": "Worker",
                        "caller_prefix": "BOT",
                        "wait_lock_sec": 12,
                        "restore_url": True,
                    },
                },
            }
        )
        assert res_ok is not None
        self.assertFalse(res_ok["result"]["isError"])
        txt = res_ok["result"]["content"][0]["text"]
        self.assertIn("Target: https://gemini.google.com/app/abcdef123456 | Restored: true", txt)
        self.assertIn("Callback delivered.", txt)
        cb_body = [c["body"] for c in self.mock.calls if c["path"] == "/api/callback"][0]
        self.assertEqual(cb_body["target"], "c_abcdef123456")
        self.assertEqual(cb_body["caller"], "Worker")
        self.assertEqual(cb_body["caller_prefix"], "BOT")
        self.assertEqual(cb_body["wait_lock_sec"], 12.0)
        self.assertTrue(cb_body["restore_url"])

        # Busy (409) surfaces cleanly as isError=True.
        self.mock.callback_status = 409
        self.mock.callback_response = {"ok": False, "error": "busy"}
        res_busy = mcp._callback_bridge(target="abcdef123456", message="ping")
        self.assertTrue(res_busy["isError"])
        self.assertIn("HTTP 409", res_busy["content"][0]["text"])

        # Oversized callback reply spills to overflow directory.
        self.mock.callback_status = 200
        self.mock.callback_response = {
            "ok": True,
            "target": "https://gemini.google.com/app/abcdef123456",
            "reply": "🔥长回执" * 900,
            "restored": False,
        }
        res_big = mcp._callback_bridge(target="abcdef123456", message="long report")
        self.assertFalse(res_big["isError"])
        big_txt = res_big["result"]["content"][0]["text"] if "result" in res_big else res_big["content"][0]["text"]
        self.assertLess(mcp.utf16_len(big_txt), 3500)
        self.assertIn("[Full output saved to]", big_txt)

    def test_stdio_subprocess_survives_non_object_json(self) -> None:
        script = REPO_ROOT / "bridge" / "mcp_tool_server.py"
        requests = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps([1, 2, 3]),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "no_such_tool"}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}),
        ]
        proc = subprocess.run(
            [sys.executable, str(script), "--server-name", "gemini-web-bridge"],
            cwd=str(self.tmp_path),
            input=("\n".join(requests) + "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        responses = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(len(responses), 4)
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "gemini-web-bridge")
        self.assertEqual(responses[1]["error"]["code"], -32600)
        self.assertEqual(responses[2]["error"]["code"], -32601)
        self.assertEqual(responses[3]["id"], 3)
        self.assertEqual(responses[3]["result"], {})


if __name__ == "__main__":
    unittest.main()
