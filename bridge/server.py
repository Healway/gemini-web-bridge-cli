"""Local FastAPI bridge server: Gemini v1beta API <-> Chrome Extension WS <-> Companion GUI."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import uuid
from urllib.parse import unquote
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from bridge.gemini_sse import (
    DEFAULT_MODELS,
    build_gemini_chunk,
    estimate_tokens,
    extract_latest_user_turn,
    format_sse_frame,
    parse_slash_directive,
)
from bridge.media_store import MediaStore
from bridge.features.callback import run_directed_callback
from bridge.features.updater import (
    APP_VERSION as BRIDGE_VERSION,
    MIN_EXTENSION_VERSION,
    check_for_updates,
    is_extension_outdated,
    read_cached_update_status,
)
from bridge.i18n import get_language, t
from bridge.protocols.openai_chat import (
    build_openai_chat_completion,
    build_openai_models_response,
    build_openai_stream_chunk,
    format_openai_sse_done,
    format_openai_sse_frame,
    openai_chat_to_gemini_body,
)

PROJECT_ROOT = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
CONFIG_PATH = PROJECT_ROOT / "config.json"
SECRETS_PATH = PROJECT_ROOT / "secrets.json"
MEDIA_DIR = PROJECT_ROOT / "media"
HANDOFFS_DIR = PROJECT_ROOT / "handoffs"
LOGS_DIR = PROJECT_ROOT / "logs"
PROFILES_DIR = PROJECT_ROOT / "profiles"
USAGE_LEDGER_PATH = LOGS_DIR / "usage.jsonl"
STATIC_DIR = Path(__file__).resolve().parent / "static"

LOGS_DIR.mkdir(parents=True, exist_ok=True)
HANDOFFS_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
PROFILES_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("gemini_bridge")


def load_or_create_token() -> str:
    if SECRETS_PATH.exists():
        try:
            data = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            tok = data.get("bridge_token")
            if isinstance(tok, str) and tok.strip():
                return tok.strip()
        except Exception:
            pass
    tok = "gwb_" + secrets.token_urlsafe(32)
    SECRETS_PATH.write_text(json.dumps({"bridge_token": tok}, indent=2) + "\n", encoding="utf-8")
    return tok


def load_config() -> Dict[str, Any]:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to parse config.json, using defaults: %s", exc)
    return {
        "host": "127.0.0.1",
        "port": 18765,
        "profiles": {
            "root_dir": str(PROFILES_DIR),
            "active": "default",
            "items": {
                "default": {
                    "label": "Main Account",
                    "mcp_app_name": "Local Shell Mcp",
                    "chip_query": "Local",
                }
            },
        },
        "mcp_prefix": {
            "mode": "manual",
            "app_name": "Local Shell Mcp",
            "chip_query": "Local",
            "trigger_chip": True,
            "fallback_plain_prefix": "@Local Shell Mcp ",
            "extra_prefix": "",
            "extra_prefix_scope": "first_turn",
        },
        "media": {"auto_open_image": False, "min_capture_px": 128},
        "stream": {"settle_ms": 1000, "turn_timeout_s": 600},
        "auto_lock_bracket_title": True,
        "auto_title_timestamp": False,
        "auto_fallback_title_prefix": "",
        "context_guard": {
            "soft_warn_turns": 30,
            "soft_warn_tokens": 120000,
            "hard_warn_turns": 60,
            "hard_warn_tokens": 250000,
            "est_tokens_per_tool_card": 2000,
            "auto_handoff": False,
            "handoff_prompt": (
                "Summarize our current session into a compact handoff brief (<1200 words) for a fresh chat: "
                "1) Goal & constraints, 2) Completed actions & verified facts (exact paths/hosts/ports), "
                "3) Pending items & open errors, 4) Immediate next step. Do not call any tools."
            ),
        },
    }


def save_config(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@dataclass
class ExtensionConnection:
    ws: WebSocket
    client_id: str
    profile_id: str
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    version: str = ""
    tab_id: Optional[int] = None
    url: str = ""
    active_model: str = ""
    thinking_level: str = ""
    available_models: List[str] = field(default_factory=list)
    available_thinking_levels: List[str] = field(default_factory=list)
    chat_mode: str = ""
    aa_stats: Dict[str, Any] = field(default_factory=lambda: {"totalClicks": 0, "todayClicks": 0})
    editor_ready: bool = False
    page_healthy: bool = True
    page_issue: str = ""
    page_issue_detail: str = ""
    capabilities: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionMetrics:
    turn_count: int = 0
    tool_card_count: int = 0
    est_input_tokens: int = 0
    est_output_tokens: int = 0
    pending_handoff_brief: str = ""
    last_handoff_path: str = ""
    last_failed_prompt: str = ""
    last_error: str = ""

    def total_est_tokens(self, tokens_per_tool: int = 2000) -> int:
        return self.est_input_tokens + self.est_output_tokens + self.tool_card_count * tokens_per_tool

    def reset(self) -> None:
        self.turn_count = 0
        self.tool_card_count = 0
        self.est_input_tokens = 0
        self.est_output_tokens = 0
        self.last_error = ""


class BridgeState:
    def __init__(self) -> None:
        self.token: str = load_or_create_token()
        self.config: Dict[str, Any] = load_config()
        media_host = str(self.config.get("host") or "127.0.0.1")
        media_port = int(self.config.get("port") or 18765)
        self.media_store = MediaStore(MEDIA_DIR, base_http_url=f"http://{media_host}:{media_port}")
        self.turn_lock = asyncio.Lock()
        self.turn_lock_owner: Optional[Dict[str, Any]] = None
        self.extensions: Dict[str, ExtensionConnection] = {}
        self.companions: List[WebSocket] = []
        self.session = SessionMetrics()
        self.active_turn_queues: Dict[str, asyncio.Queue[Dict[str, Any]]] = {}
        self.pending_requests: Dict[str, asyncio.Future[Dict[str, Any]]] = {}
        self.official_usage: Dict[str, Dict[str, Any]] = {}  # profile_id -> usage dict
        self.quota_notices: Dict[str, Dict[str, Any]] = {}  # profile_id -> notice dict
        self.started_at: float = time.time()
        self.shutdown_requested: bool = False
        self.uvicorn_server: Any = None
        self.shutdown_callback: Any = None
        # conv_id -> (kind: "title" | "prefix", base_key: str, final_label: str)
        self.stamped_conv_ids: Dict[str, Tuple[str, str, str]] = {}

    def remember_stamped_conv(
        self,
        conv_id: str,
        kind: str,
        base_key: str,
        final_label: str,
        max_entries: int = 500,
    ) -> None:
        if not conv_id:
            return
        self.stamped_conv_ids.pop(conv_id, None)
        self.stamped_conv_ids[conv_id] = (kind, base_key, final_label)
        while len(self.stamped_conv_ids) > max_entries:
            self.stamped_conv_ids.pop(next(iter(self.stamped_conv_ids)))

    def active_profile_id(self) -> str:
        return str((self.config.get("profiles") or {}).get("active") or "default")

    def get_active_extension(self) -> Optional[ExtensionConnection]:
        if not self.extensions:
            return None
        target_profile = self.active_profile_id()
        # Never fall back to another account's extension when the selected profile is offline.
        matching = [c for c in self.extensions.values() if c.profile_id == target_profile]
        if not matching:
            return None
        matching.sort(key=lambda c: (getattr(c, "page_healthy", True), c.editor_ready, bool(c.url), c.last_seen), reverse=True)
        return matching[0]

    def resolve_prefix_settings(self) -> Dict[str, Any]:
        mcp = dict(self.config.get("mcp_prefix") or {})
        profiles_cfg = self.config.get("profiles") or {}
        items = profiles_cfg.get("items") or {}
        active_id = self.active_profile_id()
        prof = items.get(active_id) or {}
        if prof.get("mcp_app_name"):
            mcp["app_name"] = prof["mcp_app_name"]
            mcp["fallback_plain_prefix"] = f"@{prof['mcp_app_name']} "
        if prof.get("chip_query"):
            mcp["chip_query"] = prof["chip_query"]
        return mcp

    def record_usage_event(
        self,
        profile_id: str,
        model_label: str,
        tool_cards: int,
        est_in: int,
        est_out: int,
    ) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "profile_id": profile_id or "default",
            "model_label": model_label or "Unknown",
            "turns": 1,
            "tool_cards": int(tool_cards),
            "est_in_tokens": int(est_in),
            "est_out_tokens": int(est_out),
        }
        try:
            with USAGE_LEDGER_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("Failed to append usage.jsonl: %s", exc)

    def summarize_usage(self, profile_id: Optional[str] = None) -> Dict[str, Any]:
        pid = profile_id or self.active_profile_id()
        now_utc = datetime.now(timezone.utc)
        cutoff_5h = now_utc - timedelta(hours=5)
        today_local = datetime.now().date()

        rolling_5h = {"turns": 0, "tool_cards": 0, "est_tokens": 0, "by_model": {}}
        today = {"turns": 0, "tool_cards": 0, "est_tokens": 0, "by_model": {}}

        if USAGE_LEDGER_PATH.exists():
            try:
                for line in USAGE_LEDGER_PATH.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev.get("profile_id") != pid:
                        continue
                    ts_str = ev.get("ts")
                    if not ts_str:
                        continue
                    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    model = ev.get("model_label") or "Unknown"
                    turns = int(ev.get("turns") or 1)
                    tools = int(ev.get("tool_cards") or 0)
                    toks = int(ev.get("est_in_tokens") or 0) + int(ev.get("est_out_tokens") or 0)

                    if dt >= cutoff_5h:
                        rolling_5h["turns"] += turns
                        rolling_5h["tool_cards"] += tools
                        rolling_5h["est_tokens"] += toks
                        bm = rolling_5h["by_model"].setdefault(model, {"turns": 0, "tool_cards": 0, "est_tokens": 0})
                        bm["turns"] += turns
                        bm["tool_cards"] += tools
                        bm["est_tokens"] += toks

                    if dt.astimezone().date() == today_local:
                        today["turns"] += turns
                        today["tool_cards"] += tools
                        today["est_tokens"] += toks
                        bm2 = today["by_model"].setdefault(model, {"turns": 0, "tool_cards": 0, "est_tokens": 0})
                        bm2["turns"] += turns
                        bm2["tool_cards"] += tools
                        bm2["est_tokens"] += toks
            except Exception as exc:
                logger.warning("Usage ledger read error: %s", exc)

        return {
            "profile_id": pid,
            "official": self.official_usage.get(pid),
            "quota_notice": self.quota_notices.get(pid),
            "rolling_5h": rolling_5h,
            "today": today,
        }

    def snapshot(self) -> Dict[str, Any]:
        ext = self.get_active_extension()
        cg = self.config.get("context_guard") or {}
        t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
        est_total = self.session.total_est_tokens(t_per_card)
        soft_tok = int(cg.get("soft_warn_tokens") or 120000)
        hard_tok = int(cg.get("hard_warn_tokens") or 250000)
        soft_turns = int(cg.get("soft_warn_turns") or 30)
        hard_turns = int(cg.get("hard_warn_turns") or 60)

        level = "ok"
        if self.session.turn_count >= hard_turns or est_total >= hard_tok:
            level = "hard"
        elif self.session.turn_count >= soft_turns or est_total >= soft_tok:
            level = "soft"

        cached_update = read_cached_update_status(
            PROJECT_ROOT,
            current_version=BRIDGE_VERSION,
            config=self.config,
        )
        ext_outdated = bool(ext and is_extension_outdated(ext.version, MIN_EXTENSION_VERSION))

        return {
            "ok": True,
            "pid": os.getpid(),
            "bridge_version": BRIDGE_VERSION,
            "capabilities": {
                "guarded_mcp_turn": True,
                "inline_images": True,
                "lease_watchdog": True,
                "shutdown_api": True,
                "rename_conversation": True,
                "delete_conversation": True,
            },
            "min_extension_version": MIN_EXTENSION_VERSION,
            "extension_outdated": ext_outdated,
            "update": cached_update.to_dict() if cached_update else None,
            "uptime_s": int(time.time() - self.started_at),
            "active_profile": self.active_profile_id(),
            "extension_connected": ext is not None,
            "connected_extensions": [
                {
                    "client_id": c.client_id,
                    "profile_id": c.profile_id,
                    "url": c.url,
                    "active_model": c.active_model,
                    "editor_ready": c.editor_ready,
                    "page_healthy": getattr(c, "page_healthy", True),
                    "page_issue": getattr(c, "page_issue", ""),
                    "page_issue_detail": getattr(c, "page_issue_detail", ""),
                }
                for c in self.extensions.values()
            ],
            "extension": (
                {
                    "client_id": ext.client_id,
                    "profile_id": ext.profile_id,
                    "version": ext.version,
                    "tab_id": ext.tab_id,
                    "url": ext.url,
                    "active_model": ext.active_model,
                    "thinking_level": ext.thinking_level,
                    "available_models": ext.available_models,
                    "available_thinking_levels": ext.available_thinking_levels,
                    "chat_mode": ext.chat_mode,
                    "aa_stats": ext.aa_stats,
                    "editor_ready": ext.editor_ready,
                    "page_healthy": getattr(ext, "page_healthy", True),
                    "page_issue": getattr(ext, "page_issue", ""),
                    "page_issue_detail": getattr(ext, "page_issue_detail", ""),
                }
                if ext
                else None
            ),
            "config": self.config,
            "session": {
                "turn_count": self.session.turn_count,
                "tool_card_count": self.session.tool_card_count,
                "est_input_tokens": self.session.est_input_tokens,
                "est_output_tokens": self.session.est_output_tokens,
                "est_total_tokens": est_total,
                "guard_level": level,
                "soft_warn_turns": soft_turns,
                "soft_warn_tokens": soft_tok,
                "hard_warn_turns": hard_turns,
                "hard_warn_tokens": hard_tok,
                "has_pending_handoff": bool(self.session.pending_handoff_brief),
                "last_handoff_path": self.session.last_handoff_path,
                "last_error": self.session.last_error,
                "busy": self.turn_lock.locked(),
                "lock_owner": self.turn_lock_owner,
            },
            "usage": self.summarize_usage(),
            "media_count": len(self.media_store.list_media()),
        }

    async def broadcast_companion(self, payload: Dict[str, Any]) -> None:
        if not self.companions:
            return
        dead: List[WebSocket] = []
        raw = json.dumps(payload, ensure_ascii=False)
        for ws in list(self.companions):
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            if ws in self.companions:
                self.companions.remove(ws)

    async def send_ext_request(
        self,
        ext: ExtensionConnection,
        message: Dict[str, Any],
        timeout_s: float = 25.0,
    ) -> Dict[str, Any]:
        req_id = "req_" + uuid.uuid4().hex[:10]
        message["requestId"] = req_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Dict[str, Any]] = loop.create_future()
        self.pending_requests[req_id] = fut
        try:
            logger.info("WS -> ext (%s): type=%s req=%s", ext.client_id, message.get("type"), req_id)
            await ext.ws.send_text(json.dumps(message, ensure_ascii=False))
            return await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            self.pending_requests.pop(req_id, None)


state = BridgeState()
app = FastAPI(title="Gemini Web Local Bridge", version="1.0.0")


# CORS alone does not stop a cross-origin web page from POSTing to localhost.
# Restrict browser-originated control requests to this bridge's own Companion UI.
def _companion_origins() -> List[str]:
    port = int(state.config.get("port") or 18765)
    return [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]


def _trusted_companion_origin(origin: str) -> bool:
    return origin in _companion_origins()


@app.middleware("http")
async def restrict_browser_control_origins(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.url.path.startswith("/api/") and origin and not _trusted_companion_origin(origin):
        return JSONResponse({"detail": "Untrusted browser origin."}, status_code=403)
    return await call_next(request)


def _is_lease_pid_alive(pid: int, expected_creation_time_100ns: Optional[int] = None) -> bool:
    """Check whether a lease holder PID is still alive (guards against Windows PID reuse)."""
    try:
        pid_int = int(pid)
    except Exception:
        return False
    if pid_int <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            if exit_code.value != STILL_ACTIVE:
                return False
            if expected_creation_time_100ns:
                c_time = wintypes.FILETIME()
                e_time = wintypes.FILETIME()
                k_time = wintypes.FILETIME()
                u_time = wintypes.FILETIME()
                if kernel32.GetProcessTimes(
                    handle,
                    ctypes.byref(c_time),
                    ctypes.byref(e_time),
                    ctypes.byref(k_time),
                    ctypes.byref(u_time),
                ):
                    actual_100ns = (int(c_time.dwHighDateTime) << 32) | int(c_time.dwLowDateTime)
                    if actual_100ns != int(expected_creation_time_100ns):
                        return False
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
        return True
    except OSError:
        return False


def _has_active_leases(lease_file: Path, *, now: Optional[float] = None) -> bool:
    """Inspect a Forge bridge_leases.json file and return True if any lease or fresh spawn is active."""
    now_ts = time.time() if now is None else float(now)
    if not lease_file.exists():
        # Give freshly started bridges a 60s startup window before expecting the lease file.
        return (now_ts - state.started_at) < 60.0
    try:
        raw = json.loads(lease_file.read_text(encoding="utf-8"))
    except Exception:
        # Fail-safe: do not kill the bridge on transient read/parse error.
        return True
    if not isinstance(raw, dict):
        return True
    spawning = raw.get("spawning")
    if isinstance(spawning, dict):
        sp_pid = spawning.get("pid")
        sp_started = float(spawning.get("started_at") or 0.0)
        if (now_ts - sp_started) < 35.0 and sp_pid and _is_lease_pid_alive(
            int(sp_pid),
            spawning.get("creation_time_100ns"),
        ):
            return True
    leases = raw.get("leases")
    if not isinstance(leases, dict):
        return False
    for entry in leases.values():
        if not isinstance(entry, dict):
            continue
        pid = entry.get("pid")
        if pid and _is_lease_pid_alive(int(pid), entry.get("creation_time_100ns")):
            return True
    return False


def _trigger_graceful_shutdown() -> None:
    """Signal the running uvicorn server (or custom test hook) to exit cleanly."""
    state.shutdown_requested = True
    if callable(state.shutdown_callback):
        state.shutdown_callback()
        return
    if state.uvicorn_server is not None:
        state.uvicorn_server.should_exit = True
        return
    import threading

    def _exit_soon() -> None:
        os._exit(0)

    threading.Timer(0.25, _exit_soon).start()


@app.on_event("startup")
async def _start_periodic_usage_sync() -> None:
    async def _loop() -> None:
        while True:
            interval = int((state.config.get("usage") or {}).get("auto_sync_interval_s") or 300)
            await asyncio.sleep(max(60, interval))
            if not bool((state.config.get("usage") or {}).get("auto_sync_enabled", False)):
                continue
            ext = state.get_active_extension()
            if not ext or state.turn_lock.locked():
                continue
            try:
                logger.info("Periodic auto-sync of official Usage limits...")
                await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
            except Exception as exc:
                logger.debug("Periodic auto usage sync skipped: %s", exc)

    asyncio.create_task(_loop())

    lease_file_env = str(os.environ.get("GEMINI_BRIDGE_LEASE_FILE") or "").strip()
    if lease_file_env:
        lease_path = Path(lease_file_env)
        poll_s = max(1.0, float(os.environ.get("GEMINI_BRIDGE_LEASE_POLL_S") or 20.0))
        grace_s = max(1.0, float(os.environ.get("GEMINI_BRIDGE_LEASE_GRACE_S") or 30.0))

        async def _lease_watchdog() -> None:
            zero_since: Optional[float] = None
            while not state.shutdown_requested:
                await asyncio.sleep(poll_s)
                if state.turn_lock.locked():
                    zero_since = None
                    continue
                if _has_active_leases(lease_path):
                    zero_since = None
                    continue
                now_mono = time.monotonic()
                if zero_since is None:
                    zero_since = now_mono
                elif (now_mono - zero_since) >= grace_s:
                    logger.info(
                        "Lease watchdog detected zero live leases in %s for %.1fs; shutting down.",
                        lease_path,
                        now_mono - zero_since,
                    )
                    _trigger_graceful_shutdown()
                    return

        asyncio.create_task(_lease_watchdog())

app.add_middleware(
    CORSMiddleware,
    allow_origins=_companion_origins(),
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def verify_api_auth(request: Request) -> None:
    key = request.headers.get("x-goog-api-key") or ""
    if not key:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            key = auth[7:].strip()
    if not key:
        key = request.query_params.get("key") or ""
    if not key or not secrets.compare_digest(key, state.token):
        raise HTTPException(status_code=401, detail="Invalid or missing local bridge API key.")


def format_status_markdown() -> str:
    snap = state.snapshot()
    ext = snap["extension"]
    sess = snap["session"]
    mcp = state.resolve_prefix_settings()
    usage = snap["usage"]
    official = usage.get("official") or {}
    r5 = usage["rolling_5h"]
    td = usage["today"]
    notice = usage.get("quota_notice")

    lines = [
        "### Gemini Web Bridge Status",
        f"- **Bridge**: healthy (`127.0.0.1:{state.config.get('port', 18765)}`, uptime {snap['uptime_s']}s)",
        f"- **Extension WS**: {'connected' if snap['extension_connected'] else 'DISCONNECTED'}",
        f"- **Active Profile**: `{snap['active_profile']}`",
        f"- **Active Gemini Web Model**: `{(ext or {}).get('active_model') or 'Unknown'}` | **Thinking Level**: `{(ext or {}).get('thinking_level') or 'Default'}` | **Mode**: `{(ext or {}).get('chat_mode') or 'Chat'}`",
        f"- **Active Tab**: `{(ext or {}).get('url') or 'None'}`",
        f"- **MCP Prefix**: mode=`{mcp.get('mode', 'always')}`, app=`{mcp.get('app_name', 'Local Shell Mcp')}`, trigger_chip=`{mcp.get('trigger_chip', True)}`",
        f"- **Session Context**: {sess['turn_count']} turns, {sess['tool_card_count']} tool cards, ~{sess['est_total_tokens']:,} est tokens (`{sess['guard_level']}`)",
        f"- **Local Ledger**: 5h={r5['turns']} turns / ~{r5['est_tokens']:,} tok | Today={td['turns']} turns / ~{td['est_tokens']:,} tok",
    ]
    if official.get("currentPct") is not None or official.get("weeklyPct") is not None:
        lines.append(
            f"- **Official Usage Limits**: Current={official.get('currentPct', '?')}% ({official.get('currentReset') or 'n/a'}) | "
            f"Weekly={official.get('weeklyPct', '?')}% ({official.get('weeklyReset') or 'n/a'})"
        )
    if notice:
        lines.append(f"- **Quota Notice**: {notice.get('message')}")
    aa = (ext or {}).get("aa_stats") or {}
    lines.append(
        f"- **Always Allow Clicks**: today={aa.get('todayClicks', 0)}, total={aa.get('totalClicks', 0)} | **Saved Media**: {snap['media_count']}"
    )
    return "\n".join(lines)


def format_usage_markdown(official_override: Optional[Dict[str, Any]] = None) -> str:
    usage = state.summarize_usage()
    off = official_override or usage.get("official") or {}
    r5 = usage["rolling_5h"]
    td = usage["today"]
    notice = usage.get("quota_notice")

    lines = [f"### Usage Report (`profile={usage['profile_id']}`)"]
    if off and (off.get("currentPct") is not None or off.get("weeklyPct") is not None):
        lines.append("#### Official Gemini Web Usage Limits")
        cur_pct = f"{off['currentPct']}% used" if off.get("currentPct") is not None else "n/a"
        wk_pct = f"{off['weeklyPct']}% used" if off.get("weeklyPct") is not None else "n/a"
        lines.append(f"- **Current usage**: `{cur_pct}` ({off.get('currentReset') or 'reset time unavailable'})")
        lines.append(f"- **Weekly limit**: `{wk_pct}` ({off.get('weeklyReset') or 'reset time unavailable'})")
        lines.append(f"- *Synced at*: `{off.get('fetchedAt', '')}`")
    else:
        note = off.get("note") or off.get("error") or "Not yet synced (click Refresh in Companion UI or ensure signed into Gemini Web)."
        lines.append(f"#### Official Gemini Web Usage Limits\n- {note}")

    if notice:
        lines.append(f"- **Active Rate-Limit Banner**: {notice.get('message')}")

    lines.append("#### Local Per-Profile Ledger")
    lines.append(
        f"- **Last 5 hours**: {r5['turns']} turns, {r5['tool_cards']} tool cards, ~{r5['est_tokens']:,} est tokens"
    )
    for model_name, stats in r5["by_model"].items():
        lines.append(f"  - `{model_name}`: {stats['turns']} turns, {stats['tool_cards']} tools, ~{stats['est_tokens']:,} tok")
    lines.append(
        f"- **Today**: {td['turns']} turns, {td['tool_cards']} tool cards, ~{td['est_tokens']:,} est tokens"
    )
    for model_name, stats in td["by_model"].items():
        lines.append(f"  - `{model_name}`: {stats['turns']} turns, {stats['tool_cards']} tools, ~{stats['est_tokens']:,} tok")
    return "\n".join(lines)


async def execute_web_turn(
    ext: ExtensionConnection,
    prompt_text: str,
    images: List[Dict[str, Any]],
    *,
    apply_prefix: bool,
    new_chat: bool = False,
    model_alias: str = "gemini-web",
    count_in_session: bool = True,
    require_existing_tab: bool = False,
    guarded_mcp: bool = False,
    disallow_attachments: bool = False,
    preferred_mode_override: Optional[str] = None,
    request_id: str = "",
    target_tab_id: Optional[int] = None,
    strict_target_tab: bool = False,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Send a prompt to Gemini Web via extension WS and yield typed events."""
    turn_id = "turn_" + uuid.uuid4().hex[:12]
    q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
    state.active_turn_queues[turn_id] = q

    mcp = state.resolve_prefix_settings()
    stream_cfg = state.config.get("stream") or {}
    media_cfg = state.config.get("media") or {}
    timeout_s = float(stream_cfg.get("turn_timeout_s") or 600)

    preferred_mode = (
        str(preferred_mode_override).lower()
        if preferred_mode_override
        else str(state.config.get("gemini_mode") or "task").lower()
    )
    preferred_model = str(state.config.get("gemini_model") or "").strip()
    preferred_thinking = str(state.config.get("thinking_level") or "").strip()
    payload = {
        "type": "SEND_PROMPT",
        "turnId": turn_id,
        "requestId": request_id or None,
        "text": prompt_text,
        "images": images,
        "newChat": new_chat,
        "requireExistingTab": bool(require_existing_tab),
        "guardedMcp": bool(guarded_mcp),
        "disallowAttachments": bool(disallow_attachments),
        "settleMs": max(800, int(stream_cfg.get("settle_ms") or 1000)),
        "turnTimeoutS": int(timeout_s),
        "minCapturePx": int(media_cfg.get("min_capture_px") or 128),
        "preferredMode": preferred_mode,
        "prefixConfig": {
            "apply": apply_prefix,
            "app_name": mcp.get("app_name", "Local Shell Mcp"),
            "chip_query": mcp.get("chip_query", "Local"),
            "trigger_chip": bool(mcp.get("trigger_chip", True)),
            "fallback_plain_prefix": mcp.get("fallback_plain_prefix", "@Local Shell Mcp "),
            "extra_prefix": mcp.get("extra_prefix", ""),
            "extra_prefix_scope": mcp.get("extra_prefix_scope", "first_turn"),
        },
    }
    if preferred_model and preferred_model.lower() != "keep":
        payload["preferredModel"] = preferred_model
    if preferred_thinking and preferred_thinking.lower() != "keep":
        payload["preferredThinkingLevel"] = preferred_thinking
    if isinstance(target_tab_id, int) and target_tab_id > 0:
        payload["targetTabId"] = target_tab_id
        if strict_target_tab:
            payload["strictTargetTab"] = True

    in_tokens = estimate_tokens(prompt_text) + len(images) * 258
    out_text_acc = ""
    emitted_tool_notice = False
    saved_media_recs: List[Dict[str, Any]] = []

    try:
        await ext.ws.send_text(json.dumps(payload, ensure_ascii=False))
        deadline = time.monotonic() + timeout_s + 15.0

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                state.session.last_failed_prompt = prompt_text
                pinned_mismatch = bool(
                    isinstance(target_tab_id, int)
                    and target_tab_id > 0
                    and isinstance(ext.tab_id, int)
                    and ext.tab_id > 0
                    and target_tab_id != ext.tab_id
                )
                yield {
                    "kind": "error",
                    "code": "timeout",
                    "error": f"Bridge timed out after {int(timeout_s)}s.",
                    "turn_done_url": "" if pinned_mismatch else str(ext.url or ""),
                    "turn_done_tab_id": target_tab_id if (isinstance(target_tab_id, int) and target_tab_id > 0) else ext.tab_id,
                }
                return

            try:
                ev = await asyncio.wait_for(q.get(), timeout=min(remaining, 15.0))
            except asyncio.TimeoutError:
                if ext.client_id not in state.extensions:
                    state.session.last_failed_prompt = prompt_text
                    yield {"kind": "error", "code": "ws_disconnected", "error": "Extension WebSocket disconnected mid-turn."}
                    return
                continue

            ev_type = ev.get("type")
            if ev_type == "TURN_STAGE":
                stage = ev.get("stage", "")
                if stage == "tool_call" and not emitted_tool_notice:
                    emitted_tool_notice = True
                    yield {"kind": "delta", "text": "\n> [Gemini Web: invoking MCP tool...]\n\n"}
                elif stage == "chip_fallback":
                    logger.warning("Turn %s chip fallback: %s", turn_id, ev.get("detail"))
            elif ev_type == "THOUGHT_DELTA":
                t_delta = ev.get("delta") or ""
                if t_delta:
                    yield {"kind": "thought", "text": t_delta}
            elif ev_type == "STREAM_DELTA":
                delta = ev.get("delta") or ""
                if delta:
                    out_text_acc += delta
                    yield {"kind": "delta", "text": delta}
            elif ev_type == "OUTPUT_IMAGES":
                imgs = ev.get("images") or []
                auto_open = bool(media_cfg.get("auto_open_image", False))
                for img in imgs:
                    b64 = img.get("dataBase64")
                    if not b64:
                        continue
                    rec = state.media_store.save_base64_image(
                        b64,
                        mime_type=img.get("mimeType") or "image/png",
                        source="gemini",
                        alt=img.get("alt") or "Generated Image",
                    )
                    saved_media_recs.append(rec)
                    if auto_open:
                        open_local_path(Path(rec["path"]))
                    await state.broadcast_companion({"type": "MEDIA_ADDED", "item": rec})
            elif ev_type == "TURN_ERROR":
                code = ev.get("code") or "turn_error"
                err_msg = ev.get("error") or "Unknown Gemini Web error"
                dispatch_phase = str(ev.get("dispatchPhase") or "")
                raw_err_url = str(ev.get("url") or "").strip()
                err_tab_id = ev.get("tabId")
                tab_conflicts_ext = bool(
                    isinstance(err_tab_id, int)
                    and err_tab_id > 0
                    and isinstance(ext.tab_id, int)
                    and ext.tab_id > 0
                    and err_tab_id != ext.tab_id
                )
                pinned_mismatch = bool(
                    isinstance(target_tab_id, int)
                    and target_tab_id > 0
                    and isinstance(ext.tab_id, int)
                    and ext.tab_id > 0
                    and target_tab_id != ext.tab_id
                )
                if raw_err_url and not tab_conflicts_ext:
                    ext.url = raw_err_url
                state.session.last_failed_prompt = prompt_text
                state.session.last_error = f"[{code}] {err_msg}"
                yield {
                    "kind": "error",
                    "code": code,
                    "error": err_msg,
                    "dispatch_phase": dispatch_phase,
                    "turn_done_url": raw_err_url if raw_err_url else ("" if pinned_mismatch else str(ext.url or "")),
                    "turn_done_tab_id": err_tab_id,
                }
                return
            elif ev_type == "TURN_DONE":
                final_text = ev.get("finalText") or out_text_acc
                tool_cards = int(ev.get("toolCards") or 0)
                if ev.get("activeModel"):
                    ext.active_model = str(ev["activeModel"])

                # Emit any trailing text present in final_text that was not streamed yet
                if final_text:
                    if not out_text_acc:
                        out_text_acc = final_text
                        yield {"kind": "delta", "text": final_text}
                    elif final_text.startswith(out_text_acc) and len(final_text) > len(out_text_acc):
                        missing_tail = final_text[len(out_text_acc):]
                        out_text_acc = final_text
                        yield {"kind": "delta", "text": missing_tail}
                    elif final_text != out_text_acc and len(final_text) > len(out_text_acc):
                        # Reconcile any formatting reflow where final_text grew past out_text_acc
                        p = 0
                        max_p = min(len(out_text_acc), len(final_text))
                        while p < max_p and out_text_acc[p] == final_text[p]:
                            p += 1
                        missing_tail = final_text[p:]
                        if missing_tail and not out_text_acc.endswith(missing_tail):
                            out_text_acc = final_text
                            yield {"kind": "delta", "text": missing_tail}

                # Append saved generated image links
                if saved_media_recs:
                    img_lines = ["\n"]
                    for idx, rec in enumerate(saved_media_recs, start=1):
                        img_lines.append(f"[Generated Image {idx}]({rec['file_url']})")
                    yield {"kind": "delta", "text": "\n".join(img_lines) + "\n"}

                out_tokens = estimate_tokens(final_text)
                if count_in_session:
                    state.session.turn_count += 1
                    state.session.tool_card_count += tool_cards
                    state.session.est_input_tokens += in_tokens
                    state.session.est_output_tokens += out_tokens
                    state.session.last_error = ""
                    state.record_usage_event(
                        profile_id=ext.profile_id or state.active_profile_id(),
                        model_label=ext.active_model or model_alias,
                        tool_cards=tool_cards,
                        est_in=in_tokens,
                        est_out=out_tokens,
                    )

                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                source_chips_count = int(ev.get("sourceChipsCount") or 0)
                raw_turn_url = str(ev.get("url") or "").strip()
                if raw_turn_url:
                    ext.url = raw_turn_url
                conv_url = raw_turn_url or ext.url or ""
                saved_images_meta = [
                    {
                        "path": str(r.get("path") or ""),
                        "filename": str(r.get("filename") or ""),
                        "mime_type": str(r.get("mime_type") or "image/png"),
                        "file_url": str(r.get("file_url") or ""),
                    }
                    for r in saved_media_recs
                ]
                raw_turn_tab_id = ev.get("tabId")
                turn_done_tab_id = raw_turn_tab_id if isinstance(raw_turn_tab_id, int) and raw_turn_tab_id > 0 else None
                yield {
                    "kind": "done",
                    "final_text": final_text,
                    "tool_cards": tool_cards,
                    "in_tokens": in_tokens,
                    "out_tokens": out_tokens,
                    "source_chips_count": source_chips_count,
                    "conversation_url": conv_url,
                    "turn_done_url": raw_turn_url,
                    "turn_done_tab_id": turn_done_tab_id,
                    "saved_images": saved_images_meta,
                }
                return
    finally:
        state.active_turn_queues.pop(turn_id, None)


async def perform_handoff(ext: ExtensionConnection) -> Tuple[bool, str, str]:
    """Summarize current Gemini Web session, save handoff markdown, open fresh chat, reset counters."""
    cg = state.config.get("context_guard") or {}
    handoff_prompt = str(
        cg.get("handoff_prompt")
        or "Summarize our current session into a compact handoff brief (<1200 words) for a fresh chat. Do not call any tools."
    )

    summary_parts: List[str] = []
    final_summary = ""
    async for ev in execute_web_turn(
        ext,
        handoff_prompt,
        [],
        apply_prefix=False,
        new_chat=False,
        count_in_session=False,
    ):
        if ev["kind"] == "delta":
            summary_parts.append(ev["text"])
        elif ev["kind"] == "error":
            return False, f"Handoff summary failed: {ev['error']}", ""
        elif ev["kind"] == "done":
            final_summary = ev.get("final_text") or "".join(summary_parts)

    final_summary = final_summary.strip()
    if not final_summary:
        return False, "Handoff summary returned empty text.", ""

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    handoff_file = HANDOFFS_DIR / f"{stamp}.md"
    handoff_doc = (
        f"# Gemini Web Session Handoff ({stamp})\n\n"
        f"- Profile: `{state.active_profile_id()}`\n"
        f"- Previous turns: {state.session.turn_count}\n"
        f"- Previous est tokens: ~{state.session.total_est_tokens(int(cg.get('est_tokens_per_tool_card') or 2000)):,}\n\n"
        f"---\n\n"
        f"{final_summary}\n"
    )
    handoff_file.write_text(handoff_doc, encoding="utf-8")

    # Open a fresh chat to clear DOM bloat & reset context counters
    new_chat_ok = False
    try:
        opened = await state.send_ext_request(ext, {"type": "NEW_CHAT"}, timeout_s=20.0)
        if opened.get("type") == "NEW_CHAT_DONE" and opened.get("ok"):
            new_chat_ok = True
            if opened.get("url"):
                ext.url = str(opened["url"])
            else:
                ext.url = "https://gemini.google.com/app"
        else:
            logger.warning("NEW_CHAT after handoff did not confirm success: %s", opened)
    except Exception as exc:
        logger.warning("NEW_CHAT after handoff returned warning: %s", exc)

    state.session.reset()
    state.session.pending_handoff_brief = final_summary if new_chat_ok else ""
    state.session.last_handoff_path = str(handoff_file.resolve())
    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
    return True, final_summary, str(handoff_file.resolve())


def context_guard_footer() -> str:
    cg = state.config.get("context_guard") or {}
    t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
    est_total = state.session.total_est_tokens(t_per_card)
    soft_turns = int(cg.get("soft_warn_turns") or 30)
    soft_tok = int(cg.get("soft_warn_tokens") or 120000)
    hard_turns = int(cg.get("hard_warn_turns") or 60)
    hard_tok = int(cg.get("hard_warn_tokens") or 250000)

    if state.session.turn_count >= hard_turns or est_total >= hard_tok:
        return (
            f"\n\n> [Context HARD limit: ~{est_total // 1000}K est / {state.session.turn_count} turns — "
            f"strongly recommend running `/handoff` now to roll over to a fresh chat]"
        )
    if state.session.turn_count >= soft_turns or est_total >= soft_tok:
        return (
            f"\n\n> [Context: ~{est_total // 1000}K est / {state.session.turn_count} turns — "
            f"run `/handoff` to roll over to a fresh chat]"
        )
    return ""


_GUARDED_MCP_KEYS = frozenset(
    {
        "x_guarded_mcp",
        "x_mcp_prefix",
        "x_allow_local_attachments",
        "x_require_existing_tab",
        "x_new_chat",
        "x_expected_profile",
        "x_request_id",
        "x_preferred_mode",
        "x_inline_images",
    }
)

from bridge.media_store import (
    ALLOWED_IMAGE_MIMES as _ALLOWED_INLINE_IMAGE_MIMES,
    ALLOWED_MEDIA_MIMES as _ALLOWED_INLINE_MEDIA_MIMES,
    ALLOWED_VIDEO_MIMES as _ALLOWED_INLINE_VIDEO_MIMES,
    MAX_INLINE_IMAGE_BYTES as _MAX_INLINE_IMAGE_BYTES,
    MAX_LOCAL_VIDEO_BYTES as _MAX_INLINE_VIDEO_BYTES,
    MAX_TURN_MEDIA_COUNT as _MAX_INLINE_IMAGES,
    MAX_TURN_TOTAL_MEDIA_BYTES as _MAX_TURN_TOTAL_MEDIA_BYTES,
    estimate_base64_decoded_bytes as _estimate_base64_decoded_bytes,
    normalize_media_mime as _normalize_media_mime,
)


def _parse_guarded_mcp_options(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Strictly parse and validate optional U8.1a guarded MCP control fields."""
    if not isinstance(body, dict) or not any(k in body for k in _GUARDED_MCP_KEYS):
        return None

    def _strict_bool(key: str, default: bool) -> bool:
        if key not in body or body[key] is None:
            return default
        val = body[key]
        if not isinstance(val, bool):
            raise HTTPException(status_code=400, detail=f"Field '{key}' must be a boolean.")
        return val

    guarded_flag = _strict_bool("x_guarded_mcp", True)
    prefix_raw = body.get("x_mcp_prefix", "auto")
    if prefix_raw is None:
        prefix_mode = "auto"
    elif isinstance(prefix_raw, str) and prefix_raw.strip().lower() in {"on", "off", "auto"}:
        prefix_mode = prefix_raw.strip().lower()
    else:
        raise HTTPException(status_code=400, detail="Field 'x_mcp_prefix' must be 'on', 'off', or 'auto'.")

    allow_local_attachments = _strict_bool("x_allow_local_attachments", False if guarded_flag else True)
    require_existing_tab = _strict_bool("x_require_existing_tab", guarded_flag)
    new_chat = _strict_bool("x_new_chat", False)

    expected_profile = ""
    if "x_expected_profile" in body and body["x_expected_profile"] is not None:
        if not isinstance(body["x_expected_profile"], str):
            raise HTTPException(status_code=400, detail="Field 'x_expected_profile' must be a string.")
        expected_profile = body["x_expected_profile"].strip()

    request_id = ""
    if "x_request_id" in body and body["x_request_id"] is not None:
        if not isinstance(body["x_request_id"], str):
            raise HTTPException(status_code=400, detail="Field 'x_request_id' must be a string.")
        request_id = body["x_request_id"].strip()[:128]
    if not request_id:
        request_id = "mcp_" + uuid.uuid4().hex[:12]

    preferred_mode = ""
    if "x_preferred_mode" in body and body["x_preferred_mode"] is not None:
        pm = body["x_preferred_mode"]
        if not isinstance(pm, str) or pm.strip().lower() not in {"chat", "task", "keep"}:
            raise HTTPException(status_code=400, detail="Field 'x_preferred_mode' must be 'chat', 'task', or 'keep'.")
        preferred_mode = pm.strip().lower()

    inline_images: List[Dict[str, str]] = []
    if "x_inline_images" in body and body["x_inline_images"] is not None:
        raw_imgs = body["x_inline_images"]
        if not isinstance(raw_imgs, list):
            raise HTTPException(status_code=400, detail="Field 'x_inline_images' must be a list.")
        if len(raw_imgs) > _MAX_INLINE_IMAGES:
            raise HTTPException(
                status_code=400,
                detail=f"Field 'x_inline_images' accepts at most {_MAX_INLINE_IMAGES} images.",
            )
        total_decoded_bytes = 0
        for idx, item in enumerate(raw_imgs):
            if not isinstance(item, dict):
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] must be an object.")
            raw_mime = str(item.get("mimeType") or item.get("mime_type") or "").strip().lower()
            mime = _normalize_media_mime(raw_mime)
            if not mime or mime not in _ALLOWED_INLINE_MEDIA_MIMES:
                raise HTTPException(
                    status_code=400,
                    detail=f"x_inline_images[{idx}] has unsupported mimeType '{raw_mime}'.",
                )
            b64_data = item.get("dataBase64") or item.get("data_base64")
            if not isinstance(b64_data, str) or not b64_data.strip():
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] missing dataBase64.")
            b64_clean = b64_data.strip()
            max_bytes = _MAX_INLINE_VIDEO_BYTES if mime in _ALLOWED_INLINE_VIDEO_MIMES else _MAX_INLINE_IMAGE_BYTES
            est_bytes = _estimate_base64_decoded_bytes(b64_clean)
            if est_bytes <= 0 or est_bytes > max_bytes:
                raise HTTPException(
                    status_code=400,
                    detail=f"x_inline_images[{idx}] exceeds {max_bytes} byte limit or is empty.",
                )
            if total_decoded_bytes + est_bytes > _MAX_TURN_TOTAL_MEDIA_BYTES:
                raise HTTPException(
                    status_code=400,
                    detail=f"x_inline_images total size exceeds {_MAX_TURN_TOTAL_MEDIA_BYTES} byte turn limit.",
                )
            try:
                decoded = base64.b64decode(b64_clean, validate=True)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] invalid base64: {exc}") from exc
            if not decoded or len(decoded) > max_bytes:
                raise HTTPException(
                    status_code=400,
                    detail=f"x_inline_images[{idx}] exceeds {max_bytes} byte limit or is empty.",
                )
            total_decoded_bytes += len(decoded)
            if total_decoded_bytes > _MAX_TURN_TOTAL_MEDIA_BYTES:
                raise HTTPException(
                    status_code=400,
                    detail=f"x_inline_images total size exceeds {_MAX_TURN_TOTAL_MEDIA_BYTES} byte turn limit.",
                )
            default_ext = "mp4" if mime == "video/mp4" else ("webm" if mime == "video/webm" else "png")
            default_prefix = "video" if mime in _ALLOWED_INLINE_VIDEO_MIMES else "image"
            raw_fname = str(item.get("filename") or f"{default_prefix}_{idx + 1}.{default_ext}").strip()
            safe_fname = Path(raw_fname).name[:120] or f"{default_prefix}_{idx + 1}.{default_ext}"
            inline_images.append(
                {
                    "mimeType": mime,
                    "dataBase64": b64_clean,
                    "filename": safe_fname,
                }
            )

    return {
        "guarded": guarded_flag,
        "mcp_prefix": prefix_mode,
        "allow_local_attachments": allow_local_attachments,
        "require_existing_tab": require_existing_tab,
        "new_chat": new_chat,
        "expected_profile": expected_profile,
        "request_id": request_id,
        "preferred_mode": preferred_mode,
        "inline_images": inline_images,
    }


def _map_bridge_error_code(code: str, error_msg: str) -> str:
    low_code = (code or "").strip().lower()
    low_msg = (error_msg or "").strip().lower()
    if low_code in {"no_tab", "offline", "ws_disconnected", "no_editor"} or "no https://gemini.google.com tab" in low_msg:
        return "no_tab" if low_code == "no_tab" or "no https://gemini.google.com tab" in low_msg else "offline"
    if low_code in {"busy", "composer_dirty"}:
        return "busy" if low_code == "busy" else "composer_dirty"
    if low_code in {"rate_limited", "quota_exceeded"} or "rate limit" in low_msg or "quota" in low_msg:
        return "rate_limited"
    if low_code in {"relogin_required", "auth_required"} or "sign in" in low_msg or "login" in low_msg:
        return "relogin_required"
    return low_code or "turn_error"


_CONV_ID_RE = re.compile(r"/app/([a-zA-Z0-9_-]{6,})(?:[/?#]|$)")
_RESERVED_APP_SEGMENTS = frozenset({"settings", "usage", "download"})


def _extract_conv_id(url: str) -> str:
    m = _CONV_ID_RE.search(str(url or ""))
    if not m:
        return ""
    cid = m.group(1)
    return "" if cid in _RESERVED_APP_SEGMENTS else cid


def _sanitize_title_text(raw: str, max_len: int = 48) -> str:
    cleaned = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned[:max_len].strip()


def _is_enabled_flag(val: Any, default: bool = True) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off"}:
            return False
    return default


_ASCII_BRACKET_STOPWORDS = frozenset({
    "error", "warn", "warning", "info", "debug", "trace", "fatal",
    "todo", "fixme", "note", "ok", "fail", "failed", "context",
    "system", "stdin", "stdout", "stderr", "attachment", "image",
    "file", "done", "wip", "draft", "test", "user", "assistant",
    "prompt", "output", "input", "log", "logs", "http", "https",
    "json", "xml", "yaml", "bug", "fix", "feat", "feature", "docs", "doc",
    "refactor", "chore", "perf", "ci", "build", "style", "revert", "hotfix",
    "patch", "alert", "notice", "tip", "hint", "summary", "update", "breaking",
    "get", "post", "put", "delete", "head", "options", "trace", "connect",
    "readme", "usage", "example", "examples", "ref", "refs", "reference",
    "references", "source", "link", "url", "api", "cmd", "exec", "run",
    "stdout", "stderr", "ok", "fail", "failed", "pass", "passed", "skip", "skipped",
})
_ASCII_CALLER_TAG_RE = re.compile(r"^[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff·_-]{1,31}$")
_TITLE_TS_RE = re.compile(r"(?:^|[·\-_\s])\d{4}-\d{4}(?:$|[·\-_\s])")
_TITLE_TS_STRIP_RE = re.compile(r"(?:[·\-_\s]+\d{4}-\d{4}(?=$|[·\-_\s])|^\d{4}-\d{4}[·\-_\s]+|^\d{4}-\d{4}$)")
_LEADING_BRACKET_TAG_RE = re.compile(
    r"^(?:(【[^】\r\n]{1,64}】)|(［[^］\r\n]{1,64}］)|(\[[^\]\r\n]{1,64}\]))(.*)$"
)


def _format_title_timestamp(now: Optional[datetime] = None) -> str:
    return (now if now is not None else datetime.now()).strftime("%m%d-%H%M")


def _is_bracketed_tag(text: str) -> bool:
    return any(text.startswith(a) and text.endswith(b) for a, b in (("[", "]"), ("【", "】"), ("［", "］")))


def _title_dedup_base(label: str) -> str:
    """Normalize a title or prefix by stripping MMDD-HHMM timestamps from its leading tag."""
    cleaned = _sanitize_title_text(label, max_len=120)
    if not cleaned:
        return ""
    m = _LEADING_BRACKET_TAG_RE.match(cleaned)
    if m:
        raw_tag = m.group(1) or m.group(2) or m.group(3) or ""
        rest = (m.group(4) or "").strip()
        open_b, close_b = raw_tag[0], raw_tag[-1]
        inner = raw_tag[1:-1].strip()
        base_inner = _TITLE_TS_STRIP_RE.sub("", inner).strip("·-_ ")
        base_tag = f"{open_b}{base_inner}{close_b}"
        if rest:
            sep = " " if close_b == "]" else ""
            return f"{base_tag}{sep}{rest}"
        return base_tag
    return _TITLE_TS_STRIP_RE.sub("", cleaned).strip("·-_ ")


def _format_title_prefix(title_prefix: str = "", caller: str = "") -> str:
    pref = _sanitize_title_text(title_prefix, max_len=48)
    if pref:
        return pref
    cal = _sanitize_title_text(caller, max_len=48)
    if not cal:
        return ""
    if _is_bracketed_tag(cal):
        return cal[:48]
    max_cal = max(1, 48 - len("[CLI-") - 1)
    return f"[CLI-{cal[:max_cal]}]"


def _format_fallback_prefix(raw: str) -> str:
    cleaned = _sanitize_title_text(raw, max_len=48)
    if not cleaned:
        return ""
    return cleaned[:48] if _is_bracketed_tag(cleaned) else f"[{cleaned[:46]}]"


def _inject_timestamp_into_tag(tag: str, ts: str, *, max_len: int = 48) -> Tuple[str, bool]:
    cleaned = _sanitize_title_text(tag, max_len=max_len)
    if not cleaned or not ts:
        return cleaned, False
    for open_b, close_b in (("[", "]"), ("【", "】"), ("［", "］")):
        if cleaned.startswith(open_b) and cleaned.endswith(close_b):
            inner = cleaned[1:-1].strip()
            if not inner or _TITLE_TS_RE.search(inner):
                return cleaned, False
            max_inner = max(1, max_len - 2 - 1 - len(ts))
            return f"{open_b}{inner[:max_inner]}·{ts}{close_b}", True
    if _TITLE_TS_RE.search(cleaned):
        return cleaned, False
    max_base = max(1, max_len - 1 - len(ts))
    return f"{cleaned[:max_base]}·{ts}", True


def _ensure_explicit_title_timestamp(title: str, ts: str) -> Tuple[str, bool]:
    cleaned = _sanitize_title_text(title, max_len=120)
    if not cleaned or not ts:
        return cleaned, False
    m = _LEADING_BRACKET_TAG_RE.match(cleaned)
    if not m:
        return cleaned, False
    raw_tag = m.group(1) or m.group(2) or m.group(3) or ""
    rest = m.group(4) or ""
    new_tag, injected = _inject_timestamp_into_tag(raw_tag, ts, max_len=120)
    if not injected:
        return cleaned, False
    tail = rest.strip()
    if tail:
        sep = " " if new_tag.endswith("]") else ""
        budget = max(0, 120 - len(new_tag) - len(sep))
        tail_clean = _sanitize_title_text(tail, max_len=budget)
        return _sanitize_title_text(f"{new_tag}{sep}{tail_clean}", max_len=120), True
    return new_tag, True


def _extract_auto_bracket_title(prompt_text: str) -> Tuple[str, str]:
    stripped = str(prompt_text or "").lstrip()
    if not stripped:
        return "", ""
    first_line = stripped.splitlines()[0].strip()
    m = re.match(r"^(?:(【[^】\r\n]{1,32}】)|(［[^］\r\n]{1,32}］)|(\[[^\]\r\n]{1,32}\]))(.*)$", first_line)
    if not m:
        return "", ""
    raw_tag = m.group(1) or m.group(2) or m.group(3) or ""
    raw_rest = m.group(4) or ""
    if m.group(2) or m.group(3):
        inner = raw_tag[1:-1].strip()
        if not inner or any(ch.isspace() for ch in inner):
            return "", ""
        if inner.lower() in _ASCII_BRACKET_STOPWORDS:
            return "", ""
        if not _ASCII_CALLER_TAG_RE.match(inner):
            return "", ""
        if (
            raw_rest.startswith("(")
            or raw_rest.startswith("[")
            or raw_rest.startswith("［")
            or raw_rest.lstrip().startswith("(")
            or re.match(r"^:\s*https?://", raw_rest, re.IGNORECASE)
        ):
            return "", ""
    tag = _sanitize_title_text(raw_tag, max_len=48)
    if not tag:
        return "", ""
    rest = raw_rest.strip()
    if not rest or rest.startswith("：") or rest.startswith(":"):
        return "", tag
    head_part = re.split(r"：|:\s+|[。；]|\s+---\s+", rest, maxsplit=1)[0]
    sep = " " if tag.endswith("]") else ""
    topic_budget = max(0, 120 - len(tag) - len(sep))
    topic = _sanitize_title_text(head_part, max_len=topic_budget).rstrip("：:;；,，。-—– ")
    if topic:
        return _sanitize_title_text(f"{tag}{sep}{topic}", max_len=120), ""
    return "", tag

def _parse_conversation_lifecycle_options(
    body: Dict[str, Any],
    headers: Optional[Any] = None,
) -> Dict[str, Any]:
    """Parse optional conversation naming/ephemeral controls without forcing guarded MCP mode."""
    raw_title: Any = None
    raw_prefix: Any = None
    raw_caller: Any = None
    raw_ephemeral: Any = None

    if isinstance(body, dict):
        if "x_title" in body and body["x_title"] is not None:
            if not isinstance(body["x_title"], str):
                raise HTTPException(status_code=400, detail="Field 'x_title' must be a string.")
            raw_title = body["x_title"]
        if "x_title_prefix" in body and body["x_title_prefix"] is not None:
            if not isinstance(body["x_title_prefix"], str):
                raise HTTPException(status_code=400, detail="Field 'x_title_prefix' must be a string.")
            raw_prefix = body["x_title_prefix"]
        if "x_caller" in body and body["x_caller"] is not None:
            if not isinstance(body["x_caller"], str):
                raise HTTPException(status_code=400, detail="Field 'x_caller' must be a string.")
            raw_caller = body["x_caller"]
        if "x_ephemeral" in body and body["x_ephemeral"] is not None:
            if not isinstance(body["x_ephemeral"], bool):
                raise HTTPException(status_code=400, detail="Field 'x_ephemeral' must be a boolean.")
            raw_ephemeral = body["x_ephemeral"]

    if headers is not None:
        def _hdr(name: str) -> Any:
            val = headers.get(name)
            if val is not None:
                return val
            if isinstance(headers, dict):
                low_name = name.lower()
                for hk, hv in headers.items():
                    if str(hk).lower() == low_name:
                        return hv
            return None

        if raw_title is None:
            hdr_title = _hdr("x-bridge-title")
            if hdr_title:
                raw_title = unquote(str(hdr_title))
        if raw_prefix is None:
            hdr_pref = _hdr("x-bridge-title-prefix")
            if hdr_pref:
                raw_prefix = unquote(str(hdr_pref))
        if raw_caller is None:
            hdr_caller = _hdr("x-bridge-caller")
            if hdr_caller:
                raw_caller = unquote(str(hdr_caller))
        if raw_ephemeral is None:
            hdr_eph = _hdr("x-bridge-ephemeral")
            if hdr_eph is not None and str(hdr_eph).strip() != "":
                low = str(hdr_eph).strip().lower()
                if low in {"1", "true", "yes"}:
                    raw_ephemeral = True
                elif low in {"0", "false", "no"}:
                    raw_ephemeral = False
                else:
                    raise HTTPException(
                        status_code=400,
                        detail="Header 'X-Bridge-Ephemeral' must be a boolean ('true' or 'false').",
                    )

    ephemeral = bool(raw_ephemeral) if raw_ephemeral is not None else False
    caller_clean = _sanitize_title_text(raw_caller or "", max_len=40)
    title_clean = "" if ephemeral else _sanitize_title_text(raw_title or "", max_len=120)
    title_prefix = "" if ephemeral else _format_title_prefix(raw_prefix or "", caller_clean)
    return {
        "title": title_clean,
        "title_prefix": title_prefix,
        "caller": caller_clean,
        "ephemeral": ephemeral,
    }


async def _apply_post_turn_lifecycle(
    ext: ExtensionConnection,
    *,
    lifecycle_options: Optional[Dict[str, Any]],
    ephemeral_started_fresh: bool,
    pre_turn_conv_id: str,
    post_conv_url: str,
    target_tab_id: Optional[int] = None,
    turn_done_tab_id: Optional[int] = None,
    started_fresh_chat: bool = False,
    auto_prompt_text: str = "",
    verify_after_ms: int = 700,
) -> Dict[str, Any]:
    """Best-effort post-turn rename or ephemeral delete; never fails a completed turn."""
    meta: Dict[str, Any] = {}
    auto_enabled = _is_enabled_flag(state.config.get("auto_lock_bracket_title", True), default=True)
    auto_ts_enabled = _is_enabled_flag(state.config.get("auto_title_timestamp", False), default=False)
    fallback_prefix = _format_fallback_prefix(str(state.config.get("auto_fallback_title_prefix") or ""))
    if not lifecycle_options and not (started_fresh_chat and (auto_enabled or fallback_prefix)):
        return meta
    ephemeral = bool((lifecycle_options or {}).get("ephemeral"))
    explicit_title = str((lifecycle_options or {}).get("title") or "")
    title_prefix = str((lifecycle_options or {}).get("title_prefix") or "")

    if ephemeral:
        # Ephemeral MUST only trust the fresh URL reported by TURN_DONE (never stale ext.url),
        # must verify tabId consistency when pinned, and must never match pre_turn_conv_id.
        post_conv_id = _extract_conv_id(post_conv_url)
        if not ephemeral_started_fresh:
            meta["ephemeral_deleted"] = False
            meta["ephemeral_error"] = "Skipped delete because turn did not start in a fresh chat."
            return meta
        if isinstance(target_tab_id, int) and target_tab_id > 0:
            if not isinstance(turn_done_tab_id, int) or turn_done_tab_id <= 0 or turn_done_tab_id != target_tab_id:
                meta["ephemeral_deleted"] = False
                meta["ephemeral_error"] = "Skipped delete because turn tabId did not match pinned NEW_CHAT tab (missing or different)."
                return meta
        if not post_conv_id or (pre_turn_conv_id and post_conv_id == pre_turn_conv_id):
            meta["ephemeral_deleted"] = False
            meta["ephemeral_error"] = "No new saved conversation ID to delete."
            return meta
        try:
            del_payload: Dict[str, Any] = {"type": "DELETE_CONVERSATION", "conversationId": post_conv_id}
            if isinstance(target_tab_id, int) and target_tab_id > 0:
                del_payload["targetTabId"] = target_tab_id
                del_payload["strictTargetTab"] = True
            del_resp = await state.send_ext_request(
                ext,
                del_payload,
                timeout_s=15.0,
            )
            resp_tab_id = del_resp.get("tabId")
            tab_mismatch = (
                isinstance(target_tab_id, int)
                and target_tab_id > 0
                and (not isinstance(resp_tab_id, int) or resp_tab_id <= 0 or resp_tab_id != target_tab_id)
            )
            deleted_ok = bool(del_resp.get("type") == "CONVERSATION_DELETED" and del_resp.get("ok") and not tab_mismatch)
            meta["ephemeral_deleted"] = deleted_ok
            if deleted_ok:
                state.stamped_conv_ids.pop(post_conv_id, None)
                state.session.reset()
                state.session.pending_handoff_brief = ""
                ext.url = str(del_resp.get("url") or "https://gemini.google.com/app")
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            else:
                err = str(del_resp.get("error") or "Delete conversation failed.")
                meta["ephemeral_error"] = err
                logger.warning("Ephemeral delete failed for %s: %s", post_conv_id, err)
        except Exception as exc:
            meta["ephemeral_deleted"] = False
            meta["ephemeral_error"] = str(exc)
            logger.warning("Ephemeral delete exception for %s: %s", post_conv_id, exc)
        return meta

    post_conv_id = _extract_conv_id(post_conv_url)
    auto_triggered = False
    if not explicit_title and not title_prefix and started_fresh_chat:
        if post_conv_id and post_conv_id != pre_turn_conv_id:
            if auto_enabled:
                auto_title, auto_prefix = _extract_auto_bracket_title(auto_prompt_text)
                if auto_title:
                    explicit_title = auto_title
                    auto_triggered = True
                elif auto_prefix:
                    title_prefix = auto_prefix
                    auto_triggered = True
            if not explicit_title and not title_prefix and fallback_prefix:
                title_prefix = fallback_prefix
                auto_triggered = True

    if explicit_title or title_prefix:
        rename_conv_id = post_conv_id if auto_triggered else _extract_conv_id(post_conv_url or ext.url)
        rename_kind = "title" if explicit_title else "prefix"
        dedup_base = _title_dedup_base(explicit_title or title_prefix)
        if auto_ts_enabled:
            ts = _format_title_timestamp()
            if explicit_title:
                explicit_title, _ = _ensure_explicit_title_timestamp(explicit_title, ts)
            elif title_prefix:
                title_prefix, _ = _inject_timestamp_into_tag(title_prefix, ts)

        stored_entry = state.stamped_conv_ids.get(rename_conv_id) if rename_conv_id else None
        if (
            stored_entry is not None
            and stored_entry[0] == rename_kind
            and stored_entry[1] == dedup_base
        ):
            stored_label = stored_entry[2]
            if explicit_title:
                meta["title_locked"] = stored_label
                meta["title_locked_effective"] = stored_label
                meta["title_locked_applied"] = False
                meta["title_locked_skipped"] = True
            else:
                meta["title_prefix"] = stored_label
                meta["title_prefix_effective"] = stored_label
                meta["title_prefix_applied"] = False
                meta["title_prefix_skipped"] = True
            return meta

        label = explicit_title or title_prefix
        try:
            ren_payload: Dict[str, Any] = {
                "type": "RENAME_CONVERSATION",
                "conversationId": rename_conv_id,
                "settleTitleMs": 1800,
                "verifyAfterMs": verify_after_ms,
            }
            if explicit_title:
                ren_payload["title"] = explicit_title
            else:
                ren_payload["prefix"] = title_prefix
            if isinstance(target_tab_id, int) and target_tab_id > 0:
                ren_payload["targetTabId"] = target_tab_id
            ren_resp = await state.send_ext_request(
                ext,
                ren_payload,
                timeout_s=28.0,
            )
            renamed_ok = bool(ren_resp.get("type") == "CONVERSATION_RENAMED" and ren_resp.get("ok"))
            if renamed_ok and rename_conv_id:
                state.remember_stamped_conv(rename_conv_id, rename_kind, dedup_base, label)
            if explicit_title:
                meta["title_locked"] = explicit_title
                meta["title_locked_applied"] = renamed_ok
            else:
                meta["title_prefix"] = title_prefix
                meta["title_prefix_applied"] = renamed_ok
            if ren_resp.get("title"):
                meta["conversation_title"] = str(ren_resp["title"])
            if not renamed_ok:
                err = str(ren_resp.get("error") or "Rename conversation failed.")
                meta["rename_error"] = err
                logger.warning("Auto-rename (%s) failed: %s", label, err)
        except Exception as exc:
            if explicit_title:
                meta["title_locked"] = explicit_title
                meta["title_locked_applied"] = False
            else:
                meta["title_prefix"] = title_prefix
                meta["title_prefix_applied"] = False
            meta["rename_error"] = str(exc)
            logger.warning("Auto-rename (%s) exception: %s", label, exc)
    return meta


def _wrap_web_search_prompt(query: str) -> str:
    prefix = (
        "Use native Google Search to find accurate, up-to-date information and include clickable "
        "Markdown citation links for your sources."
    )
    body = str(query or "").strip()
    return f"{prefix}\n\n{body}" if body else prefix


def _needs_post_turn_rename(
    lifecycle_options: Optional[Dict[str, Any]],
    started_fresh_chat: bool,
    auto_prompt_text: str,
) -> bool:
    if lifecycle_options:
        if lifecycle_options.get("ephemeral"):
            return False
        if str(lifecycle_options.get("title") or "").strip() or str(lifecycle_options.get("title_prefix") or "").strip():
            return True
    if not started_fresh_chat:
        return False
    auto_enabled = _is_enabled_flag(state.config.get("auto_lock_bracket_title", True), default=True)
    if auto_enabled:
        auto_title, auto_prefix = _extract_auto_bracket_title(auto_prompt_text)
        if auto_title or auto_prefix:
            return True
    fallback_prefix = _format_fallback_prefix(str(state.config.get("auto_fallback_title_prefix") or ""))
    return bool(fallback_prefix)


async def _apply_timeout_best_effort_title(
    ext: ExtensionConnection,
    *,
    lifecycle_options: Optional[Dict[str, Any]],
    ephemeral_req: bool,
    pre_turn_conv_id: str,
    post_conv_url: str,
    target_tab_id: Optional[int] = None,
    turn_done_tab_id: Optional[int] = None,
    started_fresh_chat: bool = False,
    auto_prompt_text: str = "",
) -> Dict[str, Any]:
    """On turn timeout, best-effort lock title if a new /app/<id> exists; never delete ephemeral chats."""
    if ephemeral_req:
        return {}
    if not _needs_post_turn_rename(lifecycle_options, started_fresh_chat, auto_prompt_text):
        return {}
    has_pinned_tab = isinstance(target_tab_id, int) and target_tab_id > 0
    if has_pinned_tab and isinstance(turn_done_tab_id, int) and turn_done_tab_id > 0 and turn_done_tab_id != target_tab_id:
        return {}
    timeout_conv_id = _extract_conv_id(post_conv_url)
    if not timeout_conv_id and not has_pinned_tab:
        return {}
    if timeout_conv_id and started_fresh_chat and pre_turn_conv_id and timeout_conv_id == pre_turn_conv_id and not has_pinned_tab:
        return {}
    safe_lc: Optional[Dict[str, Any]] = None
    if lifecycle_options:
        safe_lc = dict(lifecycle_options)
        safe_lc["ephemeral"] = False
    try:
        # Stop any stuck generation first: Gemini Web ignores/rolls back sidebar renames
        # while generation is still active (stopVisible=true), even if the dialog closes cleanly.
        stop_payload: Dict[str, Any] = {"type": "STOP_TURN"}
        if has_pinned_tab:
            stop_payload["targetTabId"] = target_tab_id
            stop_payload["strictTargetTab"] = True
        effective_url = post_conv_url
        effective_tab_id = turn_done_tab_id
        try:
            stop_resp = await state.send_ext_request(ext, stop_payload, timeout_s=5.0)
            if isinstance(stop_resp, dict):
                stop_tab_id = stop_resp.get("tabId")
                stop_tab_ok = not has_pinned_tab or (
                    isinstance(stop_tab_id, int) and stop_tab_id > 0 and stop_tab_id == target_tab_id
                )
                stop_url = str(stop_resp.get("url") or "").strip()
                if stop_url and stop_tab_ok:
                    effective_url = stop_url
                    if isinstance(stop_tab_id, int) and stop_tab_id > 0:
                        effective_tab_id = stop_tab_id
                if stop_resp.get("clickedStop"):
                    await asyncio.sleep(1.2)
        except Exception as stop_exc:
            logger.warning("Timeout pre-rename STOP_TURN failed for %s: %s", timeout_conv_id or target_tab_id, stop_exc)

        final_conv_id = _extract_conv_id(effective_url)
        if not final_conv_id:
            return {}
        if started_fresh_chat and pre_turn_conv_id and final_conv_id == pre_turn_conv_id:
            return {}

        return await _apply_post_turn_lifecycle(
            ext,
            lifecycle_options=safe_lc,
            ephemeral_started_fresh=False,
            pre_turn_conv_id=pre_turn_conv_id,
            post_conv_url=effective_url,
            target_tab_id=target_tab_id,
            turn_done_tab_id=effective_tab_id,
            started_fresh_chat=started_fresh_chat,
            auto_prompt_text=auto_prompt_text,
            verify_after_ms=1200,
        )
    except Exception as exc:
        logger.warning("Timeout best-effort title lock exception for %s: %s", timeout_conv_id or target_tab_id, exc)
        return {}


async def _ensure_extension_page_healthy(ext: Optional[ExtensionConnection]) -> bool:
    """Return True if extension page looks healthy; if marked unhealthy, do one quick live re-check."""
    from bridge.features.callback import recheck_extension_page_health
    return await recheck_extension_page_health(state, ext, timeout_s=3.5)


async def stream_turn_chunks(
    body: Dict[str, Any],
    model_alias: str,
    *,
    guarded_options: Optional[Dict[str, Any]] = None,
    lifecycle_options: Optional[Dict[str, Any]] = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Core turn processor yielding Gemini GenerateContentResponse chunks."""
    is_guarded = bool(guarded_options and guarded_options.get("guarded", True))
    allow_local_att = True if not is_guarded else bool(guarded_options.get("allow_local_attachments", False))
    parsed = extract_latest_user_turn(
        body,
        allow_local_attachments=allow_local_att,
        unwrap_agy_envelope=(not is_guarded),
    )
    if guarded_options is not None:
        req_id = str(guarded_options.get("request_id") or "")
        if not allow_local_att and parsed.images:
            yield {
                "guarded_error": {
                    "error_code": "invalid_args",
                    "dispatch_outcome": "preflight_rejected",
                    "request_id": req_id,
                    "error": "Attachments are not allowed on text-only guarded MCP turns.",
                }
            }
            return
        if state.turn_lock.locked():
            yield {
                "guarded_error": {
                    "error_code": "busy",
                    "dispatch_outcome": "preflight_rejected",
                    "request_id": req_id,
                    "error": "Gemini Web tab is busy generating another response.",
                }
            }
            return
        async with state.turn_lock:
            ext = state.get_active_extension()
            if ext is None:
                yield {
                    "guarded_error": {
                        "error_code": "offline",
                        "dispatch_outcome": "preflight_rejected",
                        "request_id": req_id,
                        "error": "Gemini Web Bridge extension is not connected.",
                    }
                }
                return
            expected_profile = str(guarded_options.get("expected_profile") or "")
            if expected_profile and ext.profile_id != expected_profile:
                yield {
                    "guarded_error": {
                        "error_code": "offline",
                        "dispatch_outcome": "preflight_rejected",
                        "request_id": req_id,
                        "error": f"Active bridge profile '{ext.profile_id}' does not match expected '{expected_profile}'.",
                    }
                }
                return
            if isinstance(ext.capabilities, dict) and ext.capabilities and not ext.capabilities.get("guarded_mcp_turn"):
                yield {
                    "guarded_error": {
                        "error_code": "mode_mismatch",
                        "dispatch_outcome": "preflight_rejected",
                        "request_id": req_id,
                        "error": "Connected extension does not advertise guarded_mcp_turn capability.",
                    }
                }
                return
            if not await _ensure_extension_page_healthy(ext):
                issue = str(getattr(ext, "page_issue", "") or "unhealthy")
                detail = str(getattr(ext, "page_issue_detail", "") or "")
                err_code = "relogin_required" if issue in ("signed_out", "auth_redirect") else "page_unhealthy"
                state.session.last_error = f"[{err_code}] Gemini Web page unhealthy ({issue}): {detail}"
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                yield {
                    "guarded_error": {
                        "error_code": err_code,
                        "dispatch_outcome": "preflight_rejected",
                        "request_id": req_id,
                        "error": f"Gemini Web page is unhealthy ({issue}): {detail}",
                    }
                }
                return
            req_existing_tab = bool(guarded_options.get("require_existing_tab", True))
            ephemeral_req = bool((lifecycle_options or {}).get("ephemeral"))
            ephemeral_started_fresh = False
            pre_turn_conv_id = _extract_conv_id(ext.url)
            pinned_tab_id: Optional[int] = None
            if guarded_options.get("new_chat") or ephemeral_req:
                try:
                    new_payload: Dict[str, Any] = {"type": "NEW_CHAT"}
                    if req_existing_tab:
                        new_payload["requireExistingTab"] = True
                    opened = await state.send_ext_request(ext, new_payload, timeout_s=30.0)
                    if opened.get("type") != "NEW_CHAT_DONE" or not opened.get("ok"):
                        err_code = _map_bridge_error_code(str(opened.get("code") or ""), str(opened.get("error") or ""))
                        yield {
                            "guarded_error": {
                                "error_code": err_code,
                                "dispatch_outcome": "preflight_rejected",
                                "request_id": req_id,
                                "error": str(opened.get("error") or "Could not reset Gemini Web conversation.")[:240],
                            }
                        }
                        return
                except Exception as exc:
                    yield {
                        "guarded_error": {
                            "error_code": "offline",
                            "dispatch_outcome": "preflight_rejected",
                            "request_id": req_id,
                            "error": f"Failed to reset Gemini Web conversation: {exc}",
                        }
                    }
                    return
                state.session.reset()
                state.session.pending_handoff_brief = ""
                ephemeral_started_fresh = True
                if isinstance(opened.get("tabId"), int) and opened.get("tabId") > 0:
                    pinned_tab_id = int(opened["tabId"])
                if opened.get("url"):
                    ext.url = str(opened["url"])
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

            prefix_mode = str(guarded_options.get("mcp_prefix") or "auto")
            if prefix_mode == "on":
                apply_prefix = True
            elif prefix_mode == "off":
                apply_prefix = False
            else:
                apply_prefix = _should_apply_prefix(None)

            prompt_to_send = parsed.text
            inline_images = list(guarded_options.get("inline_images") or [])
            images_to_send = list(parsed.images) + inline_images
            usage_meta = {
                "promptTokenCount": estimate_tokens(prompt_to_send) + len(images_to_send) * 258,
                "candidatesTokenCount": 0,
                "totalTokenCount": estimate_tokens(prompt_to_send) + len(images_to_send) * 258,
            }
            async for ev in execute_web_turn(
                ext,
                prompt_to_send,
                images_to_send,
                apply_prefix=apply_prefix,
                new_chat=False,
                model_alias=model_alias,
                require_existing_tab=req_existing_tab,
                guarded_mcp=bool(guarded_options.get("guarded", True)),
                disallow_attachments=(not allow_local_att),
                preferred_mode_override=str(guarded_options.get("preferred_mode") or "") or None,
                request_id=req_id,
                target_tab_id=pinned_tab_id,
                strict_target_tab=bool(ephemeral_req and pinned_tab_id),
            ):
                if ev["kind"] == "thought":
                    yield build_gemini_chunk(ev["text"], thought=True, model_version=model_alias)
                elif ev["kind"] == "delta":
                    yield build_gemini_chunk(ev["text"], model_version=model_alias)
                elif ev["kind"] == "error":
                    raw_code = str(ev.get("code") or "turn_error")
                    err_text = str(ev.get("error") or "Gemini Web turn failed")
                    if raw_code == "timeout":
                        await _apply_timeout_best_effort_title(
                            ext,
                            lifecycle_options=lifecycle_options,
                            ephemeral_req=ephemeral_req,
                            pre_turn_conv_id=pre_turn_conv_id,
                            post_conv_url=str(ev.get("turn_done_url") or ""),
                            target_tab_id=pinned_tab_id,
                            turn_done_tab_id=ev.get("turn_done_tab_id"),
                            started_fresh_chat=(not pre_turn_conv_id or ephemeral_started_fresh),
                            auto_prompt_text=parsed.text,
                        )
                    mapped_code = _map_bridge_error_code(raw_code, err_text)
                    phase = str(ev.get("dispatch_phase") or "")
                    if phase in {"preflight_rejected", "failed_after_submit", "submission_uncertain"}:
                        outcome = phase
                    elif raw_code in {"timeout", "ws_disconnected"}:
                        outcome = "submission_uncertain"
                    elif mapped_code in {"no_tab", "offline", "busy", "composer_dirty"}:
                        outcome = "preflight_rejected"
                    else:
                        outcome = "failed_after_submit"
                    yield {
                        "guarded_error": {
                            "error_code": mapped_code,
                            "dispatch_outcome": outcome,
                            "request_id": req_id,
                            "error": err_text,
                        }
                    }
                    return
                elif ev["kind"] == "done":
                    in_t = int(ev.get("in_tokens") or 0)
                    out_t = int(ev.get("out_tokens") or 0)
                    usage_meta = {
                        "promptTokenCount": in_t,
                        "candidatesTokenCount": out_t,
                        "totalTokenCount": in_t + out_t,
                    }
                    chips = int(ev.get("source_chips_count") or 0)
                    chunk_done = build_gemini_chunk(
                        "",
                        finish_reason="STOP",
                        usage_metadata=usage_meta,
                        model_version=model_alias,
                    )
                    chunk_done["guarded_meta"] = {
                        "request_id": req_id,
                        "source_chips_count": chips,
                        "citations_observed": chips > 0,
                        "conversation_url": str(ev.get("conversation_url") or ""),
                        "mcp_prefix_applied": apply_prefix,
                        "saved_images": list(ev.get("saved_images") or []),
                    }
                    lc_meta = await _apply_post_turn_lifecycle(
                        ext,
                        lifecycle_options=lifecycle_options,
                        ephemeral_started_fresh=ephemeral_started_fresh,
                        pre_turn_conv_id=pre_turn_conv_id,
                        post_conv_url=str(ev.get("turn_done_url") or ""),
                        target_tab_id=pinned_tab_id,
                        turn_done_tab_id=ev.get("turn_done_tab_id"),
                        started_fresh_chat=(not pre_turn_conv_id or ephemeral_started_fresh),
                        auto_prompt_text=parsed.text,
                    )
                    if lc_meta:
                        chunk_done["guarded_meta"].update(lc_meta)
                    yield chunk_done
                    return
        return
    if parsed.dropped_bytes:
        logger.info("Dropped %d bytes of agy tools/systemInstruction for model=%s", parsed.dropped_bytes, model_alias)
    # agy interactive TUI fires a parallel background request on gemini-*-flash-lite-* (e.g.
    # gemini-3.1-flash-lite-preview) for title/summary generation ~500ms before the real user turn.
    # Always short-circuit it locally so it never steals turn_lock or hits Gemini Web!
    if parsed.is_agy_aux_request or "flash-lite" in model_alias.lower():
        logger.info("Short-circuited agy internal auxiliary request (model=%s, len=%d)", model_alias, len(parsed.text))
        title_snippet = (parsed.text or "Gemini Web Session").strip().splitlines()[0][:40]
        yield build_gemini_chunk(
            title_snippet or "Gemini Web Session",
            finish_reason="STOP",
            usage_metadata={"promptTokenCount": 8, "candidatesTokenCount": 4, "totalTokenCount": 12},
            model_version=model_alias,
        )
        return
    logger.info("Extracted latest user text (len=%d)", len(parsed.text))

    if parsed.image_errors:
        err_md = "**Media attachment error:**\n" + "\n".join(f"- {e}" for e in parsed.image_errors)
        yield build_gemini_chunk(err_md, finish_reason="STOP", model_version=model_alias)
        return

    directive = parse_slash_directive(parsed.text)

    # 1) /status — instant local report, does not touch Gemini Web
    if directive.command == "status":
        md = format_status_markdown()
        yield build_gemini_chunk(
            md,
            finish_reason="STOP",
            usage_metadata={"promptTokenCount": estimate_tokens(parsed.text), "candidatesTokenCount": estimate_tokens(md), "totalTokenCount": estimate_tokens(parsed.text) + estimate_tokens(md)},
            model_version=model_alias,
        )
        return

    ext = state.get_active_extension()

    # 2) /usage — pull official Gemini Web Usage limits if connected + local ledger
    if directive.command == "usage":
        official_override = None
        if ext is not None:
            try:
                resp = await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
                if resp and resp.get("type") == "OFFICIAL_USAGE":
                    official_override = resp
                    state.official_usage[state.active_profile_id()] = resp
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            except Exception as exc:
                logger.warning("FETCH_OFFICIAL_USAGE failed: %s", exc)
        md = format_usage_markdown(official_override)
        yield build_gemini_chunk(md, finish_reason="STOP", model_version=model_alias)
        return

    if ext is None:
        msg = (
            "**Gemini Web Bridge is not connected to Chrome extension.**\n\n"
            "1. Launch the Gemini Engine window via `启动Gemini引擎.cmd`.\n"
            "2. Ensure the `Always Allow + Gemini Bridge` extension is loaded and a `https://gemini.google.com/app` tab is open.\n"
            "3. Run `/status` to verify connection."
        )
        yield build_gemini_chunk(msg, finish_reason="STOP", model_version=model_alias)
        return

    # 3) /model or /model <name>
    if directive.command == "model":
        if not directive.arg:
            try:
                resp = await state.send_ext_request(ext, {"type": "LIST_MODELS"}, timeout_s=15.0)
                active_m = resp.get("activeModel") or ext.active_model or "Unknown"
                models = resp.get("models") or ext.available_models or []
                err = resp.get("error") or ""
                lines = [f"**Active Gemini Web Model**: `{active_m}`"]
                if models:
                    lines.append("\n**Available Models:**")
                    active_tok = active_m.strip().lower()
                    for m in models:
                        ml = m.lower()
                        is_active = bool(
                            active_tok
                            and (
                                ml == active_tok
                                or re.search(rf"(?<![a-z0-9]){re.escape(active_tok)}(?![a-z0-9])", ml)
                            )
                        )
                        marker = " *(active)*" if is_active else ""
                        lines.append(f"- `{m}`{marker}")
                if err:
                    lines.append(f"\n> Note: {err}")
                example_hint = "`/model Neon` or `/model Hydrogen`" if any("neon" in m.lower() or "hydrogen" in m.lower() for m in models) else "`/model Pro` or `/model Thinking`"
                lines.append(f"\nUse `/model <name>` (fuzzy match, e.g. {example_hint}) to switch.")
                yield build_gemini_chunk("\n".join(lines), finish_reason="STOP", model_version=model_alias)
            except Exception as exc:
                yield build_gemini_chunk(f"Failed to query models: `{exc}`", finish_reason="STOP", model_version=model_alias)
            return
        else:
            try:
                resp = await state.send_ext_request(
                    ext,
                    {"type": "SWITCH_MODEL", "target": directive.arg},
                    timeout_s=15.0,
                )
                if resp.get("switched"):
                    ext.active_model = resp.get("activeModel") or directive.arg
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    yield build_gemini_chunk(
                        f"Switched Gemini Web model to **`{ext.active_model}`**.",
                        finish_reason="STOP",
                        model_version=model_alias,
                    )
                else:
                    yield build_gemini_chunk(
                        f"Could not switch model to `{directive.arg}`: {resp.get('error') or 'no matching option'}",
                        finish_reason="STOP",
                        model_version=model_alias,
                    )
            except Exception as exc:
                yield build_gemini_chunk(f"Model switch failed: `{exc}`", finish_reason="STOP", model_version=model_alias)
            return

    # 3.4) /think or /think <level> (Low / Medium / High / Max / Auto)
    if directive.command == "think":
        target_lvl = directive.arg.strip()
        try:
            resp = await state.send_ext_request(
                ext,
                {"type": "SWITCH_THINKING", "target": target_lvl},
                timeout_s=15.0,
            )
            if resp.get("thinkingLevel"):
                ext.thinking_level = str(resp["thinkingLevel"])
            if resp.get("activeModel"):
                ext.active_model = str(resp["activeModel"])
            if isinstance(resp.get("levels"), list):
                ext.available_thinking_levels = [str(x) for x in resp["levels"]]
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

            if not target_lvl:
                lines = [
                    f"**Active Thinking Level**: `{ext.thinking_level or 'Default'}` (Model: `{ext.active_model or 'Unknown'}`)"
                ]
                lvls = ext.available_thinking_levels
                if lvls:
                    lines.append("\n**Available Thinking Levels:**")
                    for lv in lvls:
                        mark = " *(active)*" if lv.lower() == (ext.thinking_level or "").lower() else ""
                        lines.append(f"- `{lv}`{mark}")
                    lines.append("\nUse `/think low`, `/think medium`, or `/think high` (or `!think ...` in TUI) to switch.")
                elif resp.get("error"):
                    lines.append(f"\n> Note: {resp['error']}")
                else:
                    lines.append("\nUse `/think low`, `/think medium`, or `/think high` (or `!think ...` in TUI) to switch.")
                yield build_gemini_chunk("\n".join(lines), finish_reason="STOP", model_version=model_alias)
            elif resp.get("switched"):
                yield build_gemini_chunk(
                    f"Switched Thinking Level to **`{ext.thinking_level}`** (Model: `{ext.active_model}`).",
                    finish_reason="STOP",
                    model_version=model_alias,
                )
            else:
                yield build_gemini_chunk(
                    f"Could not switch Thinking Level to `{target_lvl}`: {resp.get('error') or 'no matching option'}",
                    finish_reason="STOP",
                    model_version=model_alias,
                )
        except Exception as exc:
            yield build_gemini_chunk(f"Thinking level command failed: `{exc}`", finish_reason="STOP", model_version=model_alias)
        return

    # 3.5) /mode or /mode chat|task
    if directive.command == "mode":
        target_mode = directive.arg.strip().lower()
        if not target_mode:
            yield build_gemini_chunk(
                f"**Active Gemini Web Mode**: `{ext.chat_mode or 'Chat'}` (default: `{state.config.get('gemini_mode', 'chat')}`).\n\nUse `/mode chat` or `/mode task` (or `!mode chat` / `!mode task`) to switch.",
                finish_reason="STOP",
                model_version=model_alias,
            )
            return
        if target_mode not in {"chat", "task"}:
            yield build_gemini_chunk(
                f"Unsupported mode `{directive.arg}`. Use `chat` or `task`.",
                finish_reason="STOP",
                model_version=model_alias,
            )
            return
        try:
            resp = await state.send_ext_request(ext, {"type": "SWITCH_CHAT_MODE", "target": target_mode}, timeout_s=12.0)
            if resp.get("ok"):
                ext.chat_mode = resp.get("chatMode") or target_mode.title()
                state.config["gemini_mode"] = target_mode
                save_config(state.config)
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                yield build_gemini_chunk(
                    f"Switched Gemini Web mode to **`{ext.chat_mode}`**.",
                    finish_reason="STOP",
                    model_version=model_alias,
                )
            else:
                yield build_gemini_chunk(
                    f"Could not switch mode to `{target_mode}`: {resp.get('error') or 'toggle button not found on page'}",
                    finish_reason="STOP",
                    model_version=model_alias,
                )
        except Exception as exc:
            yield build_gemini_chunk(f"Mode switch failed: `{exc}`", finish_reason="STOP", model_version=model_alias)
        return

    # 3.6) /history (aliases /chats, /resume) — list or switch to a historical Gemini Web conversation
    if directive.command == "history":
        target_chat = directive.arg.strip()
        lang = get_language(state.config)
        if not target_chat:
            try:
                resp = await state.send_ext_request(ext, {"type": "LIST_CONVERSATIONS"}, timeout_s=15.0)
                items = resp.get("items") or []
                if not items:
                    yield build_gemini_chunk(
                        t("srv.history.empty", lang=lang),
                        finish_reason="STOP",
                        model_version=model_alias,
                    )
                    return
                lines = [t("srv.history.list_header", lang=lang)]
                for idx, it in enumerate(items, start=1):
                    mark = t("srv.history.current_mark", lang=lang) if it.get("active") else ""
                    title = str(it.get("title") or it.get("id") or "Untitled")
                    lines.append(f"{idx}. **{title}**{mark}")
                lines.append(t("srv.history.list_footer", lang=lang))
                yield build_gemini_chunk("\n".join(lines), finish_reason="STOP", model_version=model_alias)
            except Exception as exc:
                yield build_gemini_chunk(t("srv.history.list_err", lang=lang, exc=exc), finish_reason="STOP", model_version=model_alias)
            return
        else:
            try:
                resp = await state.send_ext_request(
                    ext,
                    {"type": "OPEN_CONVERSATION", "target": target_chat},
                    timeout_s=25.0,
                )
                if resp.get("ok"):
                    item = resp.get("item") or {}
                    state.session.reset()
                    if item.get("url"):
                        ext.url = str(item["url"])
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    yield build_gemini_chunk(
                        t("srv.history.switched", lang=lang, title=item.get("title") or target_chat),
                        finish_reason="STOP",
                        model_version=model_alias,
                    )
                else:
                    yield build_gemini_chunk(
                        t("srv.history.switch_err", lang=lang, err=resp.get("error") or t("srv.history.not_found", lang=lang)),
                        finish_reason="STOP",
                        model_version=model_alias,
                    )
            except Exception as exc:
                yield build_gemini_chunk(t("srv.history.switch_err", lang=lang, err=exc), finish_reason="STOP", model_version=model_alias)
            return

    # Serialize actual chat mutations / generations with turn_lock
    # Never raise HTTPException inside an already-started StreamingResponse generator!
    if state.turn_lock.locked():
        yield build_gemini_chunk(
            "**Gemini Web tab is busy generating another response.** Please wait a moment and try again.",
            finish_reason="STOP",
            model_version=model_alias,
        )
        return

    async with state.turn_lock:
        ext = state.get_active_extension()
        if ext is None:
            yield build_gemini_chunk(
                "**Gemini Web Bridge is not connected.** The selected profile is offline.",
                finish_reason="STOP",
                model_version=model_alias,
            )
            return
        if not await _ensure_extension_page_healthy(ext):
            issue = str(getattr(ext, "page_issue", "") or "unhealthy")
            detail = str(getattr(ext, "page_issue_detail", "") or "")
            err_code = "relogin_required" if issue in ("signed_out", "auth_redirect") else "page_unhealthy"
            state.session.last_error = f"[{err_code}] Gemini Web page unhealthy ({issue}): {detail}"
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            yield build_gemini_chunk(
                f"**Gemini Web Error (`{err_code}`):** Gemini Web session appears disconnected or unhealthy (`{issue}`: {detail}). Please restore the browser window and verify sign-in.",
                finish_reason="STOP",
                model_version=model_alias,
            )
            return
        ephemeral_req = bool((lifecycle_options or {}).get("ephemeral"))
        ephemeral_started_fresh = False
        pre_turn_conv_id = _extract_conv_id(ext.url)
        started_fresh_chat = not pre_turn_conv_id
        raw_user_turn_text = parsed.text
        pinned_tab_id: Optional[int] = None

        # 4) /new or /new <prompt>
        if directive.command == "new":
            try:
                opened = await state.send_ext_request(ext, {"type": "NEW_CHAT"}, timeout_s=45.0)
                if opened.get("type") != "NEW_CHAT_DONE" or not opened.get("ok"):
                    detail = str(opened.get("error") or "Could not open a fresh Gemini Web conversation.")[:200]
                    yield build_gemini_chunk(f"Failed to open new chat: {detail}", finish_reason="STOP", model_version=model_alias)
                    return
            except Exception as exc:
                yield build_gemini_chunk(f"Failed to open new chat: `{exc}`", finish_reason="STOP", model_version=model_alias)
                return
            state.session.reset()
            state.session.pending_handoff_brief = ""
            ephemeral_started_fresh = True
            started_fresh_chat = True
            if isinstance(opened.get("tabId"), int) and opened.get("tabId") > 0:
                pinned_tab_id = int(opened["tabId"])
            if opened.get("url"):
                ext.url = str(opened["url"])
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            if not directive.arg and not parsed.images:
                yield build_gemini_chunk("Opened a fresh Gemini Web chat and reset session counters to 0.", finish_reason="STOP", model_version=model_alias)
                return
            # Fall through to send the remaining prompt (unwrap stacked /raw, /web, or /mcp after /new)
            nested = parse_slash_directive(directive.arg)
            if nested.command == "raw":
                raw_user_turn_text = nested.arg
                prompt_to_send = nested.arg
                apply_prefix = False
            elif nested.command == "web":
                raw_user_turn_text = nested.arg
                prompt_to_send = _wrap_web_search_prompt(nested.arg)
                apply_prefix = False
            elif nested.command == "mcp":
                raw_user_turn_text = nested.arg
                prompt_to_send = nested.arg
                apply_prefix = True
            else:
                raw_user_turn_text = directive.arg
                prompt_to_send = directive.arg
                apply_prefix = _should_apply_prefix(None)
            if not raw_user_turn_text and not parsed.images:
                yield build_gemini_chunk("Opened a fresh Gemini Web chat and reset session counters to 0.", finish_reason="STOP", model_version=model_alias)
                return
        # 5) /handoff or /handoff <next_prompt>
        elif directive.command == "handoff":
            yield build_gemini_chunk("> [Handoff: summarizing current chat before rolling over...]\n\n", model_version=model_alias)
            ok, summary_or_err, handoff_path = await perform_handoff(ext)
            if not ok:
                yield build_gemini_chunk(f"**Handoff failed:** {summary_or_err}", finish_reason="STOP", model_version=model_alias)
                return
            started_fresh_chat = not _extract_conv_id(ext.url)
            file_link = f"file:///{Path(handoff_path).as_posix()}"
            if not directive.arg and not parsed.images:
                msg = (
                    f"### Session Handoff Complete\n"
                    f"- Saved brief: [{Path(handoff_path).name}]({file_link})\n"
                    f"- Opened a fresh Gemini Web chat and reset counters to `0`.\n"
                    f"- Your next turn will automatically receive this handoff brief.\n\n"
                    f"---\n{summary_or_err}"
                )
                yield build_gemini_chunk(msg, finish_reason="STOP", model_version=model_alias)
                return
            # Immediately seed the fresh chat with brief + next_prompt
            yield build_gemini_chunk(
                f"> [Handoff saved to [{Path(handoff_path).name}]({file_link}); continuing in fresh chat...]\n\n",
                model_version=model_alias,
            )
            brief = state.session.pending_handoff_brief
            state.session.pending_handoff_brief = ""
            raw_user_turn_text = directive.arg
            prompt_to_send = f"[Session Handoff Brief]\n{brief}\n\n[User Request]\n{directive.arg}"
            apply_prefix = _should_apply_prefix(None)
        else:
            # Normal turn or /raw, /web, /mcp
            if directive.command == "raw":
                raw_user_turn_text = directive.arg
                prompt_to_send = directive.arg
                apply_prefix = False
            elif directive.command == "web":
                raw_user_turn_text = directive.arg
                prompt_to_send = _wrap_web_search_prompt(directive.arg)
                apply_prefix = False
            elif directive.command == "mcp":
                raw_user_turn_text = directive.arg
                prompt_to_send = directive.arg
                apply_prefix = True
            else:
                raw_user_turn_text = parsed.text
                prompt_to_send = parsed.text
                apply_prefix = _should_apply_prefix(None)

            # Ephemeral turns MUST start in a brand-new chat so pre-existing conversations are never deleted.
            if ephemeral_req:
                try:
                    opened = await state.send_ext_request(ext, {"type": "NEW_CHAT"}, timeout_s=45.0)
                    if opened.get("type") != "NEW_CHAT_DONE" or not opened.get("ok"):
                        detail = str(opened.get("error") or "Could not open a fresh Gemini Web conversation for ephemeral turn.")[:200]
                        yield build_gemini_chunk(f"**Gemini Web Error (`ephemeral_new_chat_failed`):** {detail}", finish_reason="STOP", model_version=model_alias)
                        return
                except Exception as exc:
                    yield build_gemini_chunk(f"**Gemini Web Error (`ephemeral_new_chat_failed`):** `{exc}`", finish_reason="STOP", model_version=model_alias)
                    return
                state.session.reset()
                state.session.pending_handoff_brief = ""
                ephemeral_started_fresh = True
                started_fresh_chat = True
                if isinstance(opened.get("tabId"), int) and opened.get("tabId") > 0:
                    pinned_tab_id = int(opened["tabId"])
                if opened.get("url"):
                    ext.url = str(opened["url"])
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

            # Optional auto_handoff if hard limit reached before a normal turn
            cg = state.config.get("context_guard") or {}
            t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
            est_now = state.session.total_est_tokens(t_per_card)
            hard_turns = int(cg.get("hard_warn_turns") or 60)
            hard_tok = int(cg.get("hard_warn_tokens") or 250000)
            if cg.get("auto_handoff") and (
                state.session.turn_count >= hard_turns
                or est_now >= hard_tok
            ):
                yield build_gemini_chunk(
                    f"> [Auto-Handoff: context limit reached ({state.session.turn_count} turns / ~{est_now // 1000}K est tok) — summarizing and rolling over to a fresh chat...]\n\n",
                    model_version=model_alias,
                )
                ok, _, h_path = await perform_handoff(ext)
                if ok:
                    started_fresh_chat = not _extract_conv_id(ext.url)
                    h_link = f"file:///{Path(h_path).as_posix()}"
                    yield build_gemini_chunk(
                        f"> [Auto-Handoff complete: saved [{Path(h_path).name}]({h_link}), opened fresh chat & reset counters to 0. Continuing your request...]\n\n",
                        model_version=model_alias,
                    )
                else:
                    yield build_gemini_chunk("> [Auto-Handoff skipped due to summary error; continuing current chat.]\n\n", model_version=model_alias)

            # Preserve external client context (e.g. T3 Code / stateless API clients):
            # - Inject concise systemInstruction on turn 0 (or whenever full history is re-seeded)
            # - Inject prior conversation history when client sends multi-turn contents into a
            #   fresh or out-of-sync Gemini Web chat
            context_blocks: List[str] = []
            need_history = bool(
                parsed.history_text
                and (state.session.turn_count == 0 or parsed.history_turns > state.session.turn_count * 2 + 1)
            )
            if parsed.system_text and (state.session.turn_count == 0 or need_history):
                context_blocks.append(f"[System Context]\n{parsed.system_text}")
            if need_history:
                context_blocks.append(f"[Previous Conversation Context]\n{parsed.history_text}")
            if context_blocks:
                prompt_to_send = "\n\n".join(context_blocks) + f"\n\n[Current User Request]\n{prompt_to_send}"

            # If a previous /handoff queued a brief, prepend it once on the fresh chat
            if state.session.pending_handoff_brief:
                brief = state.session.pending_handoff_brief
                state.session.pending_handoff_brief = ""
                prompt_to_send = f"[Session Handoff Brief]\n{brief}\n\n[User Request]\n{prompt_to_send}"

        # Execute the turn on Gemini Web
        usage_meta = {"promptTokenCount": estimate_tokens(prompt_to_send), "candidatesTokenCount": 0, "totalTokenCount": estimate_tokens(prompt_to_send)}
        async for ev in execute_web_turn(
            ext,
            prompt_to_send,
            parsed.images,
            apply_prefix=apply_prefix,
            new_chat=False,
            model_alias=model_alias,
            target_tab_id=pinned_tab_id,
            strict_target_tab=bool(ephemeral_req and pinned_tab_id),
        ):
            if ev["kind"] == "thought":
                yield build_gemini_chunk(ev["text"], thought=True, model_version=model_alias)
            elif ev["kind"] == "delta":
                yield build_gemini_chunk(ev["text"], model_version=model_alias)
            elif ev["kind"] == "error":
                code = ev.get("code", "error")
                lc_meta: Dict[str, Any] = {}
                if code == "timeout":
                    lc_meta = await _apply_timeout_best_effort_title(
                        ext,
                        lifecycle_options=lifecycle_options,
                        ephemeral_req=ephemeral_req,
                        pre_turn_conv_id=pre_turn_conv_id,
                        post_conv_url=str(ev.get("turn_done_url") or ""),
                        target_tab_id=pinned_tab_id,
                        turn_done_tab_id=ev.get("turn_done_tab_id"),
                        started_fresh_chat=started_fresh_chat,
                        auto_prompt_text=raw_user_turn_text,
                    )
                hint = ""
                if code == "context_limit":
                    hint = "\n\n> Your last prompt was cached. Run `/handoff` or `/new` to open a fresh chat and continue cleanly."
                err_chunk = build_gemini_chunk(
                    f"\n\n**Gemini Web Error (`{code}`):** {ev.get('error')}{hint}",
                    finish_reason="STOP",
                    usage_metadata=usage_meta,
                    model_version=model_alias,
                )
                if lc_meta:
                    err_chunk["guarded_meta"] = lc_meta
                yield err_chunk
                return
            elif ev["kind"] == "done":
                in_t = int(ev.get("in_tokens") or 0)
                out_t = int(ev.get("out_tokens") or 0)
                usage_meta = {
                    "promptTokenCount": in_t,
                    "candidatesTokenCount": out_t,
                    "totalTokenCount": in_t + out_t,
                }
                lc_meta = await _apply_post_turn_lifecycle(
                    ext,
                    lifecycle_options=lifecycle_options,
                    ephemeral_started_fresh=ephemeral_started_fresh,
                    pre_turn_conv_id=pre_turn_conv_id,
                    post_conv_url=str(ev.get("turn_done_url") or ""),
                    target_tab_id=pinned_tab_id,
                    turn_done_tab_id=ev.get("turn_done_tab_id"),
                    started_fresh_chat=started_fresh_chat,
                    auto_prompt_text=raw_user_turn_text,
                )
                footer = context_guard_footer()
                final_chunk = build_gemini_chunk(
                    footer,
                    finish_reason="STOP",
                    usage_metadata=usage_meta,
                    model_version=model_alias,
                )
                if lc_meta:
                    final_chunk["guarded_meta"] = lc_meta
                yield final_chunk
                return


def _should_apply_prefix(override: Optional[bool]) -> bool:
    if override is not None:
        return override
    mcp = state.resolve_prefix_settings()
    mode = str(mcp.get("mode") or "always").lower()
    if mode == "always":
        return True
    if mode == "first_turn":
        return state.session.turn_count == 0
    return False


# ------------------------------------------------------------------ Gemini API


@app.get("/v1beta/models")
async def list_gemini_models_v1beta(request: Request) -> JSONResponse:
    verify_api_auth(request)
    return JSONResponse({"models": DEFAULT_MODELS})


@app.get("/v1/models")
async def list_models_v1(request: Request) -> JSONResponse:
    verify_api_auth(request)
    # Return standard OpenAI format for Bearer-auth clients (Cline, Aider, Cherry Studio, etc.);
    # keep Gemini format when explicitly called with x-goog-api-key.
    if request.headers.get("x-goog-api-key") and not request.headers.get("authorization"):
        return JSONResponse({"models": DEFAULT_MODELS})
    return JSONResponse(build_openai_models_response())


@app.post("/v1/chat/completions")
async def openai_chat_completions(request: Request):
    verify_api_auth(request)
    body = await request.json()
    model_name = str(body.get("model") or "gemini-web").strip() or "gemini-web"
    stream = bool(body.get("stream", False))
    stream_opts = body.get("stream_options") or {}
    include_usage = bool(isinstance(stream_opts, dict) and stream_opts.get("include_usage"))
    guarded_options = _parse_guarded_mcp_options(body)
    lifecycle_options = _parse_conversation_lifecycle_options(body, request.headers)

    gemini_body = openai_chat_to_gemini_body(body)
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())

    if stream:
        async def openai_sse_gen() -> AsyncGenerator[str, None]:
            sent_role = False
            last_usage: Optional[Dict[str, int]] = None
            guarded_meta: Optional[Dict[str, Any]] = None
            async for chunk in stream_turn_chunks(
                gemini_body,
                model_name,
                guarded_options=guarded_options,
                lifecycle_options=lifecycle_options,
            ):
                if isinstance(chunk.get("guarded_error"), dict):
                    gerr = chunk["guarded_error"]
                    yield format_openai_sse_frame(
                        {
                            "ok": False,
                            "error": gerr.get("error") or "Guarded MCP turn failed",
                            "error_code": gerr.get("error_code") or "turn_error",
                            "dispatch_outcome": gerr.get("dispatch_outcome") or "failed_after_submit",
                            "request_id": gerr.get("request_id") or "",
                        }
                    )
                    yield format_openai_sse_done()
                    return
                if isinstance(chunk.get("guarded_meta"), dict):
                    guarded_meta = chunk["guarded_meta"]
                if chunk.get("usageMetadata"):
                    last_usage = chunk["usageMetadata"]
                cands = chunk.get("candidates") or []
                if not cands:
                    continue
                parts = (cands[0].get("content") or {}).get("parts") or []
                for p in parts:
                    if not isinstance(p, dict):
                        continue
                    txt = p.get("text") or ""
                    if not txt:
                        continue
                    role_val = "assistant" if not sent_role else None
                    sent_role = True
                    if p.get("thought"):
                        frame = build_openai_stream_chunk(
                            completion_id,
                            model_name,
                            created,
                            reasoning_content=txt,
                            role=role_val,
                        )
                    else:
                        frame = build_openai_stream_chunk(
                            completion_id,
                            model_name,
                            created,
                            content=txt,
                            role=role_val,
                        )
                    yield format_openai_sse_frame(frame)

            final_frame = build_openai_stream_chunk(
                completion_id,
                model_name,
                created,
                finish_reason="stop",
                usage_metadata=last_usage if include_usage else None,
            )
            if guarded_meta is not None:
                final_frame["x_bridge_meta"] = guarded_meta
            yield format_openai_sse_frame(final_frame)
            yield format_openai_sse_done()

        return StreamingResponse(
            openai_sse_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    answer_parts: List[str] = []
    thought_parts: List[str] = []
    last_usage: Optional[Dict[str, int]] = None
    guarded_meta: Optional[Dict[str, Any]] = None
    async for chunk in stream_turn_chunks(
        gemini_body,
        model_name,
        guarded_options=guarded_options,
        lifecycle_options=lifecycle_options,
    ):
        if isinstance(chunk.get("guarded_error"), dict):
            gerr = chunk["guarded_error"]
            ec = str(gerr.get("error_code") or "turn_error")
            status_code = 503 if ec in {"offline", "no_tab"} else 409 if ec in {"busy", "composer_dirty"} else 429 if ec == "rate_limited" else 400 if ec in {"invalid_args", "mode_mismatch"} else 502
            return JSONResponse(
                {
                    "ok": False,
                    "error": gerr.get("error") or "Guarded MCP turn failed",
                    "error_code": ec,
                    "dispatch_outcome": gerr.get("dispatch_outcome") or "failed_after_submit",
                    "request_id": gerr.get("request_id") or "",
                },
                status_code=status_code,
            )
        if isinstance(chunk.get("guarded_meta"), dict):
            guarded_meta = chunk["guarded_meta"]
        if chunk.get("usageMetadata"):
            last_usage = chunk["usageMetadata"]
        cands = chunk.get("candidates") or []
        if not cands:
            continue
        parts = (cands[0].get("content") or {}).get("parts") or []
        for p in parts:
            if not isinstance(p, dict):
                continue
            txt = p.get("text") or ""
            if not txt:
                continue
            if p.get("thought"):
                thought_parts.append(txt)
            else:
                answer_parts.append(txt)

    resp_payload = build_openai_chat_completion(
        model=model_name,
        content="".join(answer_parts),
        reasoning_content="".join(thought_parts),
        usage_metadata=last_usage,
        completion_id=completion_id,
    )
    if guarded_meta is not None:
        resp_payload["x_bridge_meta"] = guarded_meta
    return JSONResponse(resp_payload)


@app.get("/v1beta/models/{model_name}")
@app.get("/v1/models/{model_name}")
async def get_gemini_model(model_name: str, request: Request) -> JSONResponse:
    verify_api_auth(request)
    for m in DEFAULT_MODELS:
        if m["name"] == f"models/{model_name}" or m["name"] == model_name:
            return JSONResponse(m)
    return JSONResponse(
        {
            "name": f"models/{model_name}",
            "version": "1.0",
            "displayName": f"Gemini Web Bridge ({model_name})",
            "inputTokenLimit": 1048576,
            "outputTokenLimit": 65536,
            "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
        }
    )


@app.post("/v1beta/models/{model_action:path}")
@app.post("/v1/models/{model_action:path}")
async def handle_gemini_model_action(model_action: str, request: Request):
    verify_api_auth(request)
    if ":" not in model_action:
        raise HTTPException(status_code=404, detail="Unsupported model endpoint.")
    model_name, action = model_action.rsplit(":", 1)
    body = await request.json()

    if action == "countTokens":
        parsed = extract_latest_user_turn(body)
        return JSONResponse({"totalTokens": estimate_tokens(parsed.text) + len(parsed.images) * 258})

    if action == "streamGenerateContent":
        lifecycle_options = _parse_conversation_lifecycle_options(body, request.headers)
        alt = (request.query_params.get("alt") or "").lower()
        if alt == "sse":
            async def sse_gen() -> AsyncGenerator[str, None]:
                async for chunk in stream_turn_chunks(body, model_name, lifecycle_options=lifecycle_options):
                    yield format_sse_frame(chunk)

            return StreamingResponse(
                sse_gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        else:
            # JSON array stream fallback
            async def json_arr_gen() -> AsyncGenerator[str, None]:
                yield "["
                first = True
                async for chunk in stream_turn_chunks(body, model_name, lifecycle_options=lifecycle_options):
                    if not first:
                        yield ",\n"
                    first = False
                    yield json.dumps(chunk, ensure_ascii=False)
                yield "]"

            return StreamingResponse(json_arr_gen(), media_type="application/json")

    if action == "generateContent":
        lifecycle_options = _parse_conversation_lifecycle_options(body, request.headers)
        texts: List[str] = []
        last_usage: Optional[Dict[str, int]] = None
        async for chunk in stream_turn_chunks(body, model_name, lifecycle_options=lifecycle_options):
            cands = chunk.get("candidates") or []
            if cands:
                parts = (cands[0].get("content") or {}).get("parts") or []
                for p in parts:
                    if isinstance(p, dict) and p.get("text") and not p.get("thought"):
                        texts.append(p["text"])
            if chunk.get("usageMetadata"):
                last_usage = chunk["usageMetadata"]
        return JSONResponse(
            build_gemini_chunk(
                "".join(texts),
                finish_reason="STOP",
                usage_metadata=last_usage,
                model_version=model_name,
            )
        )

    raise HTTPException(status_code=404, detail=f"Unknown Gemini action: {action}")


# --------------------------------------------------------------- Extension WS


@app.websocket("/ws/extension")
async def extension_websocket(ws: WebSocket) -> None:
    token = ws.query_params.get("token") or ""
    if not token or not secrets.compare_digest(token, state.token):
        await ws.close(code=4001, reason="Unauthorized")
        return

    await ws.accept()
    profile_id = ws.query_params.get("profileId") or state.active_profile_id()
    conn = ExtensionConnection(
        ws=ws,
        client_id="ext_" + uuid.uuid4().hex[:8],
        profile_id=profile_id,
    )
    state.extensions[conn.client_id] = conn
    logger.info("Extension connected: client_id=%s profile_id=%s", conn.client_id, conn.profile_id)
    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

    # Post-connect automation:
    # 1) Immediately switch to configured default mode (e.g. Task) on a fresh /app page
    # 2) Auto-sync official Gemini Web Usage limits shortly after connect
    async def _initial_post_connect_sync(c: ExtensionConnection) -> None:
        # Wait briefly for initial HELLO/editor_ready
        for _ in range(15):
            await asyncio.sleep(0.4)
            if c.client_id not in state.extensions:
                return
            if c.editor_ready or c.url:
                break

        desired_mode = str(state.config.get("gemini_mode") or "task").lower()
        if (
            desired_mode in {"chat", "task"}
            and c.chat_mode.lower() != desired_mode
            and not state.turn_lock.locked()
            and (not c.url or c.url.rstrip("/").endswith("/app"))
        ):
            for _attempt in range(4):
                if c.client_id not in state.extensions or state.turn_lock.locked():
                    break
                if c.chat_mode.lower() == desired_mode:
                    break
                try:
                    logger.info("Auto-switching fresh Gemini Web tab to default mode=%s (attempt %d)", desired_mode, _attempt + 1)
                    resp = await state.send_ext_request(c, {"type": "SWITCH_CHAT_MODE", "target": desired_mode}, timeout_s=12.0)
                    if resp and resp.get("ok"):
                        c.chat_mode = str(resp.get("chatMode") or desired_mode.title())
                        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                        break
                except Exception as exc:
                    logger.debug("Initial auto mode switch attempt failed: %s", exc)
                await asyncio.sleep(1.2)

        await asyncio.sleep(2.5)
        if not bool((state.config.get("usage") or {}).get("auto_sync_enabled", False)):
            return
        if c.client_id not in state.extensions:
            return
        pid = c.profile_id or state.active_profile_id()
        if pid in state.official_usage:
            return
        if state.turn_lock.locked():
            return
        try:
            logger.info("Auto-syncing official Usage limits for profile=%s", pid)
            await state.send_ext_request(c, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
        except Exception as exc:
            logger.debug("Initial auto usage sync skipped: %s", exc)

    asyncio.create_task(_initial_post_connect_sync(conn))

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue

            conn.last_seen = time.time()
            mtype = msg.get("type")
            if mtype != "PING":
                logger.info("WS <- ext (%s): type=%s req=%s turn=%s", conn.client_id, mtype, msg.get("requestId"), msg.get("turnId"))

            if mtype == "PING":
                await ws.send_text(json.dumps({"type": "PONG", "ts": time.time()}))
                continue

            if mtype == "HELLO":
                if msg.get("clientId"):
                    # Keep key stable in dict while updating metadata
                    conn.version = str(msg.get("version") or conn.version)
                if msg.get("profileId"):
                    conn.profile_id = str(msg["profileId"])
                if msg.get("tabId") is not None:
                    conn.tab_id = msg.get("tabId")
                if msg.get("url") is not None:
                    conn.url = str(msg.get("url") or "")
                if msg.get("activeModel") is not None:
                    conn.active_model = str(msg.get("activeModel") or "")
                if msg.get("thinkingLevel") is not None:
                    conn.thinking_level = str(msg.get("thinkingLevel") or "")
                if msg.get("chatMode"):
                    incoming_mode = str(msg.get("chatMode"))
                    # Never let a stale fallback "Chat" overwrite "Task" while inside a /app/<id> conversation
                    if not (
                        conn.chat_mode == "Task"
                        and incoming_mode == "Chat"
                        and conn.url
                        and not conn.url.rstrip("/").endswith("/app")
                    ):
                        conn.chat_mode = incoming_mode
                if isinstance(msg.get("availableModels"), list) and msg["availableModels"]:
                    conn.available_models = [str(x) for x in msg["availableModels"]]
                if isinstance(msg.get("availableThinkingLevels"), list) and msg["availableThinkingLevels"]:
                    conn.available_thinking_levels = [str(x) for x in msg["availableThinkingLevels"]]
                if isinstance(msg.get("aaStats"), dict):
                    conn.aa_stats = msg["aaStats"]
                if isinstance(msg.get("userTurns"), int) and msg["userTurns"] > state.session.turn_count:
                    # Auto-recognize existing turns if attached to an already-populated Gemini Web chat
                    state.session.turn_count = msg["userTurns"]
                    if state.session.est_input_tokens == 0:
                        state.session.est_input_tokens = msg["userTurns"] * 1200
                conn.editor_ready = bool(msg.get("editorReady", conn.editor_ready))
                if "pageHealthy" in msg:
                    conn.page_healthy = bool(msg.get("pageHealthy"))
                    conn.page_issue = str(msg.get("pageIssue") or "")
                    conn.page_issue_detail = str(msg.get("pageIssueDetail") or "")
                if isinstance(msg.get("capabilities"), dict):
                    conn.capabilities = dict(msg["capabilities"])
                req_id = msg.get("requestId")
                if req_id and req_id in state.pending_requests and not state.pending_requests[req_id].done():
                    state.pending_requests[req_id].set_result(msg)
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                continue

            if mtype == "OFFICIAL_USAGE":
                pid = conn.profile_id or state.active_profile_id()
                state.official_usage[pid] = msg
                req_id = msg.get("requestId")
                if req_id and req_id in state.pending_requests and not state.pending_requests[req_id].done():
                    state.pending_requests[req_id].set_result(msg)
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                continue

            if mtype == "QUOTA_NOTICE":
                pid = conn.profile_id or state.active_profile_id()
                state.quota_notices[pid] = {
                    "message": msg.get("message", ""),
                    "resetAt": msg.get("resetAt", ""),
                    "ts": datetime.now().isoformat(timespec="seconds"),
                }
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                continue

            if mtype in {"MODELS_LIST", "THINKING_RESULT", "CHAT_MODE_RESULT", "CONVERSATIONS_LIST", "CONVERSATION_OPENED", "CONVERSATION_RENAMED", "CONVERSATION_DELETED", "STOP_TURN_RESULT", "DOM_INSPECT_RESULT", "NEW_CHAT_DONE", "UPLOAD_RESULT", "RELOAD_ACK", "COMMAND_ERROR"}:
                if mtype == "MODELS_LIST":
                    if msg.get("activeModel"):
                        conn.active_model = str(msg["activeModel"])
                    if isinstance(msg.get("models"), list) and msg["models"]:
                        conn.available_models = [str(x) for x in msg["models"]]
                elif mtype == "THINKING_RESULT":
                    if msg.get("thinkingLevel"):
                        conn.thinking_level = str(msg["thinkingLevel"])
                    if msg.get("activeModel"):
                        conn.active_model = str(msg["activeModel"])
                    if isinstance(msg.get("levels"), list) and msg["levels"]:
                        conn.available_thinking_levels = [str(x) for x in msg["levels"]]
                elif mtype == "CHAT_MODE_RESULT" and msg.get("chatMode"):
                    conn.chat_mode = str(msg["chatMode"])
                elif mtype == "DOM_INSPECT_RESULT" and isinstance(msg.get("data"), dict):
                    d = msg["data"]
                    if "pageHealthy" in d:
                        conn.page_healthy = bool(d.get("pageHealthy"))
                        conn.page_issue = str(d.get("pageIssue") or "")
                        conn.page_issue_detail = str(d.get("pageIssueDetail") or "")
                    if "editorFound" in d:
                        conn.editor_ready = bool(d.get("editorFound"))
                    if d.get("url"):
                        conn.url = str(d["url"])
                req_id = msg.get("requestId")
                if req_id and req_id in state.pending_requests and not state.pending_requests[req_id].done():
                    state.pending_requests[req_id].set_result(msg)
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                continue

            # Turn-scoped streaming events
            turn_id = msg.get("turnId")
            if turn_id and turn_id in state.active_turn_queues:
                await state.active_turn_queues[turn_id].put(msg)

    except WebSocketDisconnect:
        logger.info("Extension disconnected: client_id=%s", conn.client_id)
    except Exception as exc:
        logger.warning("Extension WS error (%s): %s", conn.client_id, exc)
    finally:
        state.extensions.pop(conn.client_id, None)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})


# --------------------------------------------------------------- Companion UI


@app.get("/")
async def companion_index() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Companion UI not built yet.")
    return FileResponse(str(index_file))


@app.get("/media/{filename}")
async def serve_media(filename: str) -> FileResponse:
    target = state.media_store.resolve_safe_path(filename)
    if not target:
        raise HTTPException(status_code=404, detail="Media file not found.")
    return FileResponse(str(target))


@app.websocket("/ws/companion")
async def companion_websocket(ws: WebSocket) -> None:
    origin = ws.headers.get("origin")
    if origin and not _trusted_companion_origin(origin):
        await ws.close(code=1008)
        return
    await ws.accept()
    state.companions.append(ws)
    try:
        await ws.send_text(json.dumps({"type": "STATE", "state": state.snapshot()}, ensure_ascii=False))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if ws in state.companions:
            state.companions.remove(ws)


@app.get("/api/health")
async def api_health() -> JSONResponse:
    ext = state.get_active_extension()
    return JSONResponse(
        {
            "ok": True,
            "pid": os.getpid(),
            "version": BRIDGE_VERSION,
            "min_extension_version": MIN_EXTENSION_VERSION,
            "extension_connected": ext is not None,
            "editor_ready": bool(getattr(ext, "editor_ready", False)) if ext is not None else False,
            "page_healthy": bool(getattr(ext, "page_healthy", True)) if ext is not None else False,
            "page_issue": str(getattr(ext, "page_issue", "") or "") if ext is not None else "",
            "page_issue_detail": str(getattr(ext, "page_issue_detail", "") or "") if ext is not None else "",
            "active_profile": state.active_profile_id(),
            "uptime_s": int(time.time() - state.started_at),
            "busy": state.turn_lock.locked(),
            "lock_owner": state.turn_lock_owner,
        }
    )


@app.post("/api/shutdown")
async def api_shutdown(request: Request) -> JSONResponse:
    verify_api_auth(request)
    force = False
    try:
        raw_body = await request.body()
        if raw_body and raw_body.strip():
            parsed = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed, dict):
                force = bool(parsed.get("force", False))
    except Exception:
        pass
    if state.turn_lock.locked() and not force:
        raise HTTPException(status_code=409, detail="Bridge is busy generating a turn.")
    _trigger_graceful_shutdown()
    return JSONResponse({"ok": True, "pid": os.getpid(), "shutting_down": True})


@app.get("/api/update/check")
async def api_update_check(force: bool = False) -> JSONResponse:
    res = await asyncio.to_thread(
        check_for_updates,
        PROJECT_ROOT,
        current_version=BRIDGE_VERSION,
        config=state.config,
        force=force,
    )
    return JSONResponse(res.to_dict())


@app.post("/api/extension/reload")
async def api_reload_extension() -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="No Gemini browser extension connected.")
    old_client_id = ext.client_id
    old_version = ext.version
    try:
        resp = await state.send_ext_request(ext, {"type": "RELOAD_EXTENSION"}, timeout_s=5.0)
    except Exception as exc:
        return JSONResponse(
            {
                "ok": False,
                "reloaded": False,
                "reconnected": False,
                "old_version": old_version,
                "new_version": "",
                "error": t("srv.ext.reload_timeout", lang=get_language(state.config), exc=exc),
            }
        )
    if not resp.get("ok"):
        return JSONResponse(
            {
                "ok": False,
                "reloaded": False,
                "reconnected": False,
                "old_version": old_version,
                "new_version": "",
                "error": str(resp.get("error") or "Extension rejected reload request."),
            }
        )

    deadline = time.monotonic() + 10.0
    reconnected = None
    while time.monotonic() < deadline:
        await asyncio.sleep(0.2)
        cur = state.get_active_extension()
        if cur is not None and cur.client_id != old_client_id and cur.version and cur.version != "unknown":
            reconnected = cur
            break

    if reconnected is not None:
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse(
            {
                "ok": True,
                "reloaded": True,
                "reconnected": True,
                "old_version": old_version,
                "new_version": reconnected.version,
                "extension_outdated": is_extension_outdated(reconnected.version, MIN_EXTENSION_VERSION),
            }
        )
    return JSONResponse(
        {
            "ok": True,
            "reloaded": True,
            "reconnected": False,
            "old_version": old_version,
            "new_version": "",
            "error": t("srv.ext.reload_wait", lang=get_language(state.config)),
        }
    )


@app.get("/api/state")
async def api_state() -> JSONResponse:
    return JSONResponse(state.snapshot())


@app.post("/api/config")
async def api_update_config(request: Request) -> JSONResponse:
    patch = await request.json()
    if not isinstance(patch, dict):
        raise HTTPException(status_code=400, detail="Expected JSON object.")

    for section in ("mcp_prefix", "media", "stream", "context_guard", "ui"):
        if section in patch and isinstance(patch[section], dict):
            cur = dict(state.config.get(section) or {})
            cur.update(patch[section])
            state.config[section] = cur
    if "gemini_mode" in patch and str(patch["gemini_mode"]).lower() in {"chat", "task", "keep"}:
        state.config["gemini_mode"] = str(patch["gemini_mode"]).lower()
    if "gemini_model" in patch and isinstance(patch["gemini_model"], str):
        state.config["gemini_model"] = patch["gemini_model"].strip()[:64]
    if "thinking_level" in patch and isinstance(patch["thinking_level"], str):
        tl = patch["thinking_level"].strip().lower()
        if tl in {"", "keep", "minimal", "low", "medium", "high", "max", "auto", "极简", "低", "中", "高", "最高", "自动"}:
            state.config["thinking_level"] = tl

    # Keep active profile's app_name/chip_query aligned if edited
    if "mcp_prefix" in patch:
        pid = state.active_profile_id()
        items = (state.config.get("profiles") or {}).get("items") or {}
        if pid in items and isinstance(items[pid], dict):
            if "app_name" in patch["mcp_prefix"]:
                items[pid]["mcp_app_name"] = patch["mcp_prefix"]["app_name"]
            if "chip_query" in patch["mcp_prefix"]:
                items[pid]["chip_query"] = patch["mcp_prefix"]["chip_query"]

    save_config(state.config)
    snap = state.snapshot()
    await state.broadcast_companion({"type": "STATE", "state": snap})
    return JSONResponse(snap)


@app.post("/api/profiles/add")
async def api_add_profile(request: Request) -> JSONResponse:
    body = await request.json()
    raw_id = str(body.get("id") or "").strip()
    label = str(body.get("label") or raw_id).strip()
    if not raw_id or not re.match(r"^[a-zA-Z0-9_-]{1,32}$", raw_id):
        raise HTTPException(status_code=400, detail="Profile ID must match ^[a-zA-Z0-9_-]{1,32}$.")

    profiles = state.config.setdefault("profiles", {"root_dir": str(PROFILES_DIR), "active": "default", "items": {}})
    items = profiles.setdefault("items", {})
    mcp = state.config.get("mcp_prefix") or {}
    items[raw_id] = {
        "label": label or raw_id,
        "mcp_app_name": str(body.get("mcp_app_name") or mcp.get("app_name") or "Local Shell Mcp"),
        "chip_query": str(body.get("chip_query") or mcp.get("chip_query") or "Local"),
    }
    (PROFILES_DIR / raw_id).mkdir(parents=True, exist_ok=True)
    save_config(state.config)
    snap = state.snapshot()
    await state.broadcast_companion({"type": "STATE", "state": snap})
    return JSONResponse(snap)


@app.post("/api/profiles/delete")
async def api_delete_profile(request: Request) -> JSONResponse:
    body = await request.json()
    raw_id = str(body.get("id") or "").strip()
    if not raw_id or not re.match(r"^[a-zA-Z0-9_-]{1,32}$", raw_id):
        raise HTTPException(status_code=400, detail="Profile ID must match ^[a-zA-Z0-9_-]{1,32}$.")
    if raw_id.lower() == "default":
        raise HTTPException(status_code=400, detail="Cannot delete default profile.")
    profiles = state.config.setdefault("profiles", {"root_dir": str(PROFILES_DIR), "active": "default", "items": {}})
    items = profiles.setdefault("items", {})
    matched_keys = [k for k in list(items.keys()) if str(k).lower() == raw_id.lower()]
    for k in matched_keys:
        items.pop(k, None)
    if str(profiles.get("active") or "").strip().lower() == raw_id.lower():
        profiles["active"] = "default"
    save_config(state.config)
    snap = state.snapshot()
    await state.broadcast_companion({"type": "STATE", "state": snap})
    return JSONResponse({"ok": True, "deleted": raw_id, "state": snap})


@app.post("/api/profiles/switch")
async def api_switch_profile(request: Request) -> JSONResponse:
    body = await request.json()
    profile_id = str(body.get("id") or "").strip()
    launch_browser = bool(body.get("launch", True))
    if state.turn_lock.locked():
        raise HTTPException(status_code=409, detail="Wait for the current response before switching accounts.")
    profiles = state.config.get("profiles") or {}
    items = profiles.get("items") or {}
    if profile_id not in items:
        raise HTTPException(status_code=404, detail=f"Unknown profile '{profile_id}'.")

    if profile_id != state.active_profile_id():
        # Reset session metrics & pending handoff brief so context never leaks across accounts.
        state.session = SessionMetrics()
    profiles["active"] = profile_id
    state.config["profiles"] = profiles
    (PROFILES_DIR / profile_id).mkdir(parents=True, exist_ok=True)
    save_config(state.config)

    launched = False
    if launch_browser and sys.platform == "darwin":
        switch_script = PROJECT_ROOT / "scripts" / "mac" / "switch-profile.sh"
        if switch_script.exists():
            try:
                subprocess.Popen(
                    [
                        "bash",
                        str(switch_script),
                        "--profile",
                        profile_id,
                        "--skip-config-write",
                    ],
                    cwd=str(PROJECT_ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                launched = True
            except Exception as exc:
                logger.warning("Failed to launch switch-profile.sh: %s", exc)
    elif launch_browser and sys.platform.startswith("linux"):
        switch_script = PROJECT_ROOT / "scripts" / "linux" / "switch-profile.sh"
        if switch_script.exists():
            try:
                subprocess.Popen(
                    [
                        "bash",
                        str(switch_script),
                        "--profile",
                        profile_id,
                        "--skip-config-write",
                    ],
                    cwd=str(PROJECT_ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                launched = True
            except Exception as exc:
                logger.warning("Failed to launch switch-profile.sh: %s", exc)
    else:
        switch_script = PROJECT_ROOT / "scripts" / "Switch-Profile.ps1"
        if launch_browser and switch_script.exists():
            try:
                subprocess.Popen(
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(switch_script),
                        "-Profile",
                        profile_id,
                        "-SkipConfigWrite",
                    ],
                    cwd=str(PROJECT_ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                launched = True
            except Exception as exc:
                logger.warning("Failed to launch Switch-Profile.ps1: %s", exc)

    snap = state.snapshot()
    await state.broadcast_companion({"type": "STATE", "state": snap})
    return JSONResponse({"ok": True, "launched": launched, "state": snap})


@app.post("/api/models/list")
async def api_list_models() -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    resp = await state.send_ext_request(ext, {"type": "LIST_MODELS"}, timeout_s=15.0)
    return JSONResponse({"ok": True, "result": resp, "state": state.snapshot()})


@app.post("/api/models/switch")
async def api_switch_model(request: Request) -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    body = await request.json()
    target = str(body.get("target") or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="Missing target model name.")
    resp = await state.send_ext_request(ext, {"type": "SWITCH_MODEL", "target": target}, timeout_s=15.0)
    return JSONResponse({"ok": bool(resp.get("switched")), "result": resp, "state": state.snapshot()})


@app.post("/api/thinking/switch")
async def api_switch_thinking(request: Request) -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    body = await request.json() if request.headers.get("content-length") else {}
    target = str(body.get("target") or "").strip()
    resp = await state.send_ext_request(ext, {"type": "SWITCH_THINKING", "target": target}, timeout_s=15.0)
    return JSONResponse({"ok": bool(resp.get("ok")), "result": resp, "state": state.snapshot()})


@app.post("/api/mode/switch")
async def api_switch_chat_mode(request: Request) -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    body = await request.json()
    target = str(body.get("target") or "").strip().lower()
    if target not in {"chat", "task"}:
        raise HTTPException(status_code=400, detail="Mode must be 'chat' or 'task'.")
    resp = await state.send_ext_request(ext, {"type": "SWITCH_CHAT_MODE", "target": target}, timeout_s=12.0)
    if resp.get("ok"):
        ext.chat_mode = str(resp.get("chatMode") or target.title())
        state.config["gemini_mode"] = target
        save_config(state.config)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
    return JSONResponse({"ok": bool(resp.get("ok")), "result": resp, "state": state.snapshot()})


def _find_macos_browser_pids(profile_dir: str) -> List[int]:
    """Find main browser PIDs strictly matching --user-data-dir=<profile_dir> without --type=."""
    from bridge.mac_proc import find_browser_pids_from_ps

    try:
        proc = subprocess.run(
            ["ps", "-ax", "-o", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception as exc:
        logger.warning("Failed to list processes on macOS: %s", exc)
        return []

    return find_browser_pids_from_ps(proc.stdout or "", profile_dir=Path(profile_dir))


def _control_macos_browser_visibility(profile_dir: str, action: str) -> Dict[str, Any]:
    """Hide/show/toggle dedicated Gemini browser windows on macOS via AppleScript (System Events)."""
    pids = _find_macos_browser_pids(profile_dir)
    lang = get_language(state.config)
    if not pids:
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": t("srv.browser.no_proc", lang=lang),
        }

    pid_list_as = ", ".join(str(p) for p in pids)
    applescript = f"""
set targetPids to {{{pid_list_as}}}
set act to "{action}"
set matchedProcs to 0
set winCount to 0
set hiddenNow to false
tell application "System Events"
    set matchingProcesses to {{}}
    repeat with pidRef in targetPids
        set targetPid to contents of pidRef
        set matchingProcesses to matchingProcesses & (every application process whose unix id is targetPid)
    end repeat
    repeat with p in matchingProcesses
        set matchedProcs to matchedProcs + 1
        set isVis to visible of p
        if act is "hide" or (act is "toggle" and isVis is true) then
            set winCount to winCount + (count of windows of p)
            set visible of p to false
            set hiddenNow to true
        else
            set visible of p to true
            set frontmost of p to true
            set winCount to winCount + (count of windows of p)
            try
                repeat with w in windows of p
                    set pos to position of w
                    if (item 1 of pos) < -500 or (item 2 of pos) < -500 then
                        set position of w to {{120, 60}}
                    end if
                end repeat
            end try
            set hiddenNow to false
        end if
    end repeat
end tell
return "PROCS=" & matchedProcs & ";COUNT=" & winCount & ";HIDDEN=" & hiddenNow
"""
    try:
        proc = subprocess.run(
            ["osascript", "-e", applescript],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception as exc:
        return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}

    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        low_err = stderr.lower()
        if any(
            tok in low_err
            for tok in ("-1719", "-25211", "not allowed assistive access", "assistive", "1002")
        ):
            return {
                "ok": False,
                "windows": 0,
                "hidden": False,
                "error": t("srv.browser.mac_accessibility", lang=lang),
            }
        if any(tok in low_err for tok in ("-1743", "not authorized to send apple events", "not permitted")):
            return {
                "ok": False,
                "windows": 0,
                "hidden": False,
                "error": t("srv.browser.mac_automation", lang=lang),
            }
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": stderr or f"osascript exited with code {proc.returncode}",
        }

    out = (proc.stdout or "").strip()
    m_procs = re.search(r"PROCS=(\d+)", out)
    m_cnt = re.search(r"COUNT=(\d+)", out)
    m_hid = re.search(r"HIDDEN=(true|false)", out, re.IGNORECASE)
    procs = int(m_procs.group(1)) if m_procs else (int(m_cnt.group(1)) if m_cnt else 0)
    win_count = int(m_cnt.group(1)) if m_cnt else 0
    hidden = (m_hid.group(1).lower() == "true") if m_hid else False

    if procs == 0:
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": t("srv.browser.mac_no_gui", lang=lang),
        }
    if win_count == 0:
        return {
            "ok": False,
            "windows": 0,
            "hidden": hidden,
            "error": t("srv.browser.mac_no_window", lang=lang),
        }
    return {
        "ok": True,
        "windows": win_count,
        "hidden": hidden,
        "error": "",
    }


def _control_linux_browser_visibility(profile_dir: str, action: str) -> Dict[str, Any]:
    """Hide/show/toggle dedicated Gemini browser windows on Linux (X11 via xdotool or wmctrl)."""
    from bridge.mac_proc import list_macos_browser_pids

    pids = list_macos_browser_pids(profile_dir=Path(profile_dir))
    if not pids:
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": "No matching Gemini browser process found for the active profile.",
        }

    wayland_display = os.environ.get("WAYLAND_DISPLAY", "").strip()
    x_display = os.environ.get("DISPLAY", "").strip()
    if wayland_display and not x_display:
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": "Window visibility control is not supported on pure Wayland sessions without an X11 DISPLAY.",
        }

    xdotool_bin = shutil.which("xdotool")
    wmctrl_bin = shutil.which("wmctrl")
    if not xdotool_bin and not wmctrl_bin:
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": "Neither xdotool nor wmctrl is installed. Install xdotool or wmctrl to control browser visibility on X11.",
        }

    if xdotool_bin:
        wids: List[str] = []
        seen: set[str] = set()
        for pid in pids:
            try:
                proc = subprocess.run(
                    [xdotool_bin, "search", "--pid", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
            except Exception as exc:
                return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}
            for line in (proc.stdout or "").splitlines():
                wid = line.strip()
                if wid and wid not in seen:
                    seen.add(wid)
                    wids.append(wid)

        if not wids:
            return {
                "ok": False,
                "windows": 0,
                "hidden": False,
                "error": "Browser process is running, but no controllable X11 window was found.",
            }

        resolved_action = action
        if action == "toggle":
            xprop_bin = shutil.which("xprop")
            is_hidden = False
            if xprop_bin:
                try:
                    xp = subprocess.run(
                        [xprop_bin, "-id", wids[0], "_NET_WM_STATE"],
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                    if "_NET_WM_STATE_HIDDEN" in (xp.stdout or ""):
                        is_hidden = True
                except Exception:
                    pass
            resolved_action = "show" if is_hidden else "hide"

        for wid in wids:
            try:
                if resolved_action == "hide":
                    subprocess.run([xdotool_bin, "windowminimize", wid], capture_output=True, text=True, timeout=5)
                else:
                    subprocess.run([xdotool_bin, "windowmap", wid], capture_output=True, text=True, timeout=5)
                    subprocess.run([xdotool_bin, "windowactivate", wid], capture_output=True, text=True, timeout=5)
            except Exception as exc:
                return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}

        return {
            "ok": True,
            "windows": len(wids),
            "hidden": resolved_action == "hide",
            "error": "",
        }

    # Fallback: wmctrl
    assert wmctrl_bin is not None
    try:
        proc = subprocess.run([wmctrl_bin, "-lp"], capture_output=True, text=True, timeout=5)
    except Exception as exc:
        return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}

    pid_set = set(pids)
    wids = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2].isdigit() and int(parts[2]) in pid_set:
            wids.append(parts[0])

    if not wids:
        return {
            "ok": False,
            "windows": 0,
            "hidden": False,
            "error": "Browser process is running, but no controllable X11 window was found.",
        }

    resolved_action = "hide" if action == "toggle" else action
    for wid in wids:
        try:
            if resolved_action == "hide":
                subprocess.run([wmctrl_bin, "-i", "-r", wid, "-b", "add,hidden"], capture_output=True, text=True, timeout=5)
            else:
                subprocess.run([wmctrl_bin, "-i", "-r", wid, "-b", "remove,hidden"], capture_output=True, text=True, timeout=5)
                subprocess.run([wmctrl_bin, "-i", "-a", wid], capture_output=True, text=True, timeout=5)
        except Exception as exc:
            return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}

    return {
        "ok": True,
        "windows": len(wids),
        "hidden": resolved_action == "hide",
        "error": "",
    }


@app.post("/api/browser/visibility")
async def api_browser_visibility(request: Request) -> JSONResponse:
    """Hide or show the dedicated Gemini Engine browser window (Win32 on Windows, AppleScript on macOS, X11 on Linux)."""
    body = await request.json() if request.headers.get("content-length") else {}
    action = str(body.get("action") or "toggle").lower()
    if action not in {"hide", "show", "toggle"}:
        raise HTTPException(status_code=400, detail="action must be hide, show, or toggle")

    profile_id = state.active_profile_id()
    configured_root = str((state.config.get("profiles") or {}).get("root_dir") or "").strip()
    profiles_base = Path(configured_root) if configured_root else PROFILES_DIR
    profile_dir = str((profiles_base / profile_id).resolve())

    if sys.platform == "darwin":
        return JSONResponse(await asyncio.to_thread(_control_macos_browser_visibility, profile_dir, action))

    if sys.platform.startswith("linux"):
        return JSONResponse(await asyncio.to_thread(_control_linux_browser_visibility, profile_dir, action))

    if os.name != "nt":
        return JSONResponse({"ok": False, "windows": 0, "hidden": False, "error": "Window visibility control is supported on Windows, macOS, and Linux (X11) only."})

    # Find top-level windows belonging to msedge/chrome processes launched with this profile dir
    ps_code = f"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public class WinVis {{
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll", EntryPoint="GetWindowLongPtr")] public static extern IntPtr GetWindowLongPtr64(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll", EntryPoint="SetWindowLongPtr")] public static extern IntPtr SetWindowLongPtr64(IntPtr hWnd, int nIndex, IntPtr dwNewLong);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);
    public struct RECT {{ public int Left; public int Top; public int Right; public int Bottom; }}
    public static void SetTaskbarVisible(IntPtr hWnd, bool showOnTaskbar) {{
        const int GWL_EXSTYLE = -20;
        const long WS_EX_TOOLWINDOW = 0x00000080L;
        const long WS_EX_APPWINDOW = 0x00040000L;
        long ex = GetWindowLongPtr64(hWnd, GWL_EXSTYLE).ToInt64();
        if (showOnTaskbar) {{
            ex = (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW;
        }} else {{
            ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW;
        }}
        ShowWindow(hWnd, 0);
        SetWindowLongPtr64(hWnd, GWL_EXSTYLE, new IntPtr(ex));
        ShowWindow(hWnd, showOnTaskbar ? 9 : 4);
    }}
    public static List<IntPtr> FindForPids(HashSet<uint> pids) {{
        var res = new List<IntPtr>();
        EnumWindows((hWnd, lp) => {{
            uint pid;
            GetWindowThreadProcessId(hWnd, out pid);
            if (pids.Contains(pid) && GetWindow(hWnd, 4) == IntPtr.Zero && GetWindowTextLength(hWnd) > 0) {{
                var cls = new StringBuilder(128);
                GetClassName(hWnd, cls, cls.Capacity);
                if (!string.Equals(cls.ToString(), "Chrome_WidgetWin_1", StringComparison.Ordinal)) {{
                    return true;
                }}
                // Require standard top-level frame style (WS_CAPTION) to exclude borderless IME/helper overlays
                const int GWL_STYLE = -16;
                const long WS_CAPTION = 0x00C00000L;
                if ((GetWindowLongPtr64(hWnd, GWL_STYLE).ToInt64() & WS_CAPTION) != WS_CAPTION) {{
                    return true;
                }}
                var title = new StringBuilder(256);
                GetWindowText(hWnd, title, title.Capacity);
                var titleStr = title.ToString();
                if (titleStr.IndexOf("UIProxy", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    titleStr.IndexOf("Default IME", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    titleStr.IndexOf("MSCTFIME", StringComparison.OrdinalIgnoreCase) >= 0) {{
                    return true;
                }}
                res.Add(hWnd);
            }}
            return true;
        }}, IntPtr.Zero);
        return res;
    }}
}}
"@
$target = '{profile_dir.replace("'", "''")}'
$targetRe = [regex]::Escape($target) + '(?=["\\s]|$)'
$pids = New-Object 'System.Collections.Generic.HashSet[uint32]'
Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" | Where-Object {{
    $_.CommandLine -and ($_.CommandLine -imatch $targetRe) -and $_.CommandLine -notlike '*--type=*'
}} | ForEach-Object {{ [void]$pids.Add([uint32]$_.ProcessId) }}
$wins = [WinVis]::FindForPids($pids)
$act = '{action}'
$shouldHide = ($act -eq 'hide')
if ($act -eq 'toggle') {{
    $anyOnScreen = $false
    foreach ($h in $wins) {{
        $r = New-Object WinVis+RECT
        [void][WinVis]::GetWindowRect($h, [ref]$r)
        # Only treat as off-screen when BOTH X and Y are pushed far negative (safe with left-side secondary monitors)
        $isOffScreen = ($r.Left -lt -2000) -and ($r.Top -lt -2000)
        if ((-not $isOffScreen) -and [WinVis]::IsWindowVisible($h)) {{
            $anyOnScreen = $true
            break
        }}
    }}
    $shouldHide = $anyOnScreen
}}
$hiddenNow = $false
foreach ($h in $wins) {{
    if ($shouldHide) {{
        # Hide completely from desktop AND Windows Taskbar (WS_EX_TOOLWINDOW) while keeping non-minimized/visible off-screen
        # so Chromium stays 100% unthrottled in the background!
        [WinVis]::SetTaskbarVisible($h, $false)
        [void][WinVis]::SetWindowPos($h, [IntPtr]::Zero, -2400, -2400, 1280, 900, 0x0014)
        $hiddenNow = $true
    }} else {{
        [WinVis]::SetTaskbarVisible($h, $true)
        [void][WinVis]::SetWindowPos($h, [IntPtr]::Zero, 120, 60, 1280, 900, 0x0040)
        [void][WinVis]::SetForegroundWindow($h)
        $hiddenNow = $false
    }}
}}
Write-Output ("COUNT=" + $wins.Count + ";HIDDEN=" + $hiddenNow)
"""
    try:
        # Use UTF-16LE Base64 -EncodedCommand so Chinese paths (e.g. 网页端) are 100% encoding-safe on Windows
        encoded = base64.b64encode(ps_code.encode("utf-16-le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        m_cnt = re.search(r"COUNT=(\d+)", out)
        m_hid = re.search(r"HIDDEN=(True|False)", out, re.IGNORECASE)
        count = int(m_cnt.group(1)) if m_cnt else 0
        hidden = (m_hid.group(1).lower() == "true") if m_hid else False
        return JSONResponse({"ok": count > 0, "windows": count, "hidden": hidden, "error": "" if count > 0 else "No matching Gemini browser window found."})
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)})


@app.post("/api/turn/stop")
async def api_stop_turn() -> JSONResponse:
    """Force-abort the active Gemini Web generation (clicks Stop button + unblocks active turn)."""
    ext = state.get_active_extension()
    # Immediately wake any waiting turn queue with TURN_ERROR so turn_lock releases cleanly
    for tid, q in list(state.active_turn_queues.items()):
        try:
            await q.put({"type": "TURN_ERROR", "turnId": tid, "code": "interrupted", "error": "Interrupted by user"})
        except Exception:
            pass
    clicked = False
    if ext is not None:
        try:
            resp = await state.send_ext_request(ext, {"type": "STOP_TURN"}, timeout_s=5.0)
            clicked = bool(resp.get("clickedStop"))
        except Exception:
            pass
    return JSONResponse({"ok": True, "clicked_stop": clicked})


@app.post("/api/debug/dom")
async def api_debug_dom(request: Request) -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    body = await request.json() if request.headers.get("content-length") else {}
    resp = await state.send_ext_request(ext, {"type": "INSPECT_DOM", "action": body.get("action", "summary")}, timeout_s=15.0)
    return JSONResponse(resp)


@app.post("/api/usage/refresh")
async def api_refresh_usage() -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    resp = await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
    return JSONResponse({"ok": True, "official_usage": resp, "state": state.snapshot()})


@app.post("/api/session/new")
async def api_new_chat(request: Request) -> JSONResponse:
    require_existing_tab = False
    try:
        raw_body = await request.body()
        if raw_body and raw_body.strip():
            parsed_body = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed_body, dict) and "require_existing_tab" in parsed_body:
                val = parsed_body["require_existing_tab"]
                if not isinstance(val, bool):
                    raise HTTPException(status_code=400, detail="Field 'require_existing_tab' must be a boolean.")
                require_existing_tab = val
    except HTTPException:
        raise
    except Exception:
        pass
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    async with state.turn_lock:
        payload: Dict[str, Any] = {"type": "NEW_CHAT"}
        if require_existing_tab:
            payload["requireExistingTab"] = True
        resp = await state.send_ext_request(ext, payload, timeout_s=20.0)
        if resp.get("type") == "COMMAND_ERROR" or resp.get("code") == "no_tab":
            return JSONResponse(
                {
                    "ok": False,
                    "error_code": str(resp.get("code") or "no_tab"),
                    "error": str(resp.get("error") or "No existing Gemini tab found."),
                },
                status_code=503,
            )
        state.session.reset()
        state.session.pending_handoff_brief = ""
    snap = state.snapshot()
    await state.broadcast_companion({"type": "STATE", "state": snap})
    return JSONResponse({"ok": bool(resp.get("ok")), "state": snap})


@app.post("/api/conversation/rename")
async def api_rename_conversation(request: Request) -> JSONResponse:
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
    raw_title = body.get("title")
    raw_prefix = body.get("prefix")
    raw_caller = body.get("caller")
    raw_conv_id = body.get("conversation_id")
    for fname, fval in (("title", raw_title), ("prefix", raw_prefix), ("caller", raw_caller), ("conversation_id", raw_conv_id)):
        if fval is not None and not isinstance(fval, str):
            raise HTTPException(status_code=400, detail=f"Field '{fname}' must be a string.")
    title = _sanitize_title_text(raw_title or "", max_len=120)
    prefix = _format_title_prefix(raw_prefix or "", raw_caller or "")
    conv_id = str(raw_conv_id or "").strip()
    if conv_id and (not re.fullmatch(r"[a-zA-Z0-9_-]{6,128}", conv_id) or conv_id in _RESERVED_APP_SEGMENTS):
        raise HTTPException(status_code=400, detail="Invalid 'conversation_id' format.")
    if not title and not prefix:
        raise HTTPException(status_code=400, detail="Provide 'title', 'prefix', or 'caller'.")
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    if state.turn_lock.locked():
        raise HTTPException(status_code=409, detail="Busy generating another turn.")
    async with state.turn_lock:
        payload: Dict[str, Any] = {"type": "RENAME_CONVERSATION"}
        if title:
            payload["title"] = title
        if prefix:
            payload["prefix"] = prefix
        if conv_id:
            payload["conversationId"] = conv_id
        resp = await state.send_ext_request(ext, payload, timeout_s=15.0)
    ok = bool(resp.get("type") == "CONVERSATION_RENAMED" and resp.get("ok"))
    return JSONResponse({"ok": ok, "result": resp, "state": state.snapshot()}, status_code=200 if ok else 502)


@app.post("/api/conversation/delete")
async def api_delete_conversation(request: Request) -> JSONResponse:
    body: Dict[str, Any] = {}
    try:
        raw_body = await request.body()
        if raw_body and raw_body.strip():
            parsed_body = json.loads(raw_body.decode("utf-8"))
            if not isinstance(parsed_body, dict):
                raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
            body = parsed_body
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body.")
    raw_conv_id = body.get("conversation_id")
    if raw_conv_id is not None and not isinstance(raw_conv_id, str):
        raise HTTPException(status_code=400, detail="Field 'conversation_id' must be a string.")
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    if state.turn_lock.locked():
        raise HTTPException(status_code=409, detail="Busy generating another turn.")
    conv_id = str(raw_conv_id or "").strip()
    if conv_id and (not re.fullmatch(r"[a-zA-Z0-9_-]{6,128}", conv_id) or conv_id in _RESERVED_APP_SEGMENTS):
        raise HTTPException(status_code=400, detail="Invalid 'conversation_id' format.")
    async with state.turn_lock:
        del_payload: Dict[str, Any] = {"type": "DELETE_CONVERSATION"}
        if conv_id:
            del_payload["conversationId"] = conv_id
        resp = await state.send_ext_request(
            ext,
            del_payload,
            timeout_s=15.0,
        )
        ok = bool(resp.get("type") == "CONVERSATION_DELETED" and resp.get("ok"))
        deleted_id = str(resp.get("conversationId") or conv_id)
        if ok and _extract_conv_id(ext.url) in {"", deleted_id}:
            state.session.reset()
            state.session.pending_handoff_brief = ""
            ext.url = str(resp.get("url") or "https://gemini.google.com/app")
    snap = state.snapshot()
    if ok:
        await state.broadcast_companion({"type": "STATE", "state": snap})
    return JSONResponse({"ok": ok, "result": resp, "state": snap}, status_code=200 if ok else 502)


@app.post("/api/session/handoff")
async def api_handoff() -> JSONResponse:
    ext = state.get_active_extension()
    if not ext:
        raise HTTPException(status_code=503, detail="Extension not connected.")
    if state.turn_lock.locked():
        raise HTTPException(status_code=429, detail="Busy generating another turn.")
    async with state.turn_lock:
        ok, summary_or_err, handoff_path = await perform_handoff(ext)
    return JSONResponse(
        {
            "ok": ok,
            "summary": summary_or_err if ok else "",
            "error": "" if ok else summary_or_err,
            "handoff_path": handoff_path,
            "state": state.snapshot(),
        }
    )


@app.post("/api/callback")
async def api_callback(request: Request) -> JSONResponse:
    """Directed conversation callback with anti-collision turn_lock."""
    verify_api_auth(request)
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body.")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object.")
    return await run_directed_callback(state, execute_web_turn, body)


@app.get("/api/media")
async def api_list_media() -> JSONResponse:
    return JSONResponse({"items": state.media_store.list_media()})


@app.post("/api/media/upload")
async def api_upload_media(
    file: UploadFile = File(...),
    inject: bool = Form(True),
) -> JSONResponse:
    mime = _normalize_media_mime(file.content_type, file.filename or "")
    if not mime:
        raise HTTPException(
            status_code=400,
            detail="Unsupported media type. Allowed: PNG, JPEG, WebP, GIF, MP4, WebM.",
        )
    is_video = mime in _ALLOWED_INLINE_VIDEO_MIMES
    max_bytes = _MAX_INLINE_VIDEO_BYTES if is_video else _MAX_INLINE_IMAGE_BYTES
    chunks: List[bytes] = []
    total_read = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            kind = "Video" if is_video else "Image"
            raise HTTPException(
                status_code=400,
                detail=f"{kind} exceeds {max_bytes} byte limit.",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload.")
    rec = state.media_store.save_bytes(raw, mime_type=mime, source="upload", alt=file.filename or "upload")
    await state.broadcast_companion({"type": "MEDIA_ADDED", "item": rec})

    injected = False
    inject_error = ""
    if inject:
        ext = state.get_active_extension()
        if ext:
            try:
                resp = await state.send_ext_request(
                    ext,
                    {
                        "type": "UPLOAD_ONLY",
                        "images": [
                            {
                                "mimeType": mime,
                                "dataBase64": base64.b64encode(raw).decode("ascii"),
                                "filename": rec["filename"],
                            }
                        ],
                    },
                    timeout_s=105.0 if is_video else 25.0,
                )
                injected = bool(resp.get("ok"))
                inject_error = str(resp.get("error") or "")
            except Exception as exc:
                inject_error = str(exc)
        else:
            inject_error = "Extension not connected."

    path_str = rec["path"]
    tag = "@video" if is_video else "@img"
    directive = f'{tag}:"{path_str}"' if " " in path_str else f"{tag}:{path_str}"
    return JSONResponse(
        {
            "ok": True,
            "item": rec,
            "injected": injected,
            "inject_error": inject_error,
            "img_directive": directive,
        }
    )


def open_local_path(path: Path) -> Tuple[bool, str]:
    """Cross-platform helper to open a local file with the OS default application."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, ""
        if os.name == "nt" or hasattr(os, "startfile"):
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True, ""
        if sys.platform.startswith("linux"):
            subprocess.Popen(
                ["xdg-open", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, ""
        return False, f"Unsupported platform for opening local files: {sys.platform}"
    except Exception as exc:
        return False, str(exc)


@app.post("/api/media/open")
async def api_open_media(request: Request) -> JSONResponse:
    body = await request.json()
    filename = str(body.get("filename") or "")
    target = state.media_store.resolve_safe_path(filename)
    if not target:
        raise HTTPException(status_code=404, detail="Media file not found.")
    ok, err = open_local_path(target)
    if ok:
        return JSONResponse({"ok": True})
    return JSONResponse({"ok": False, "error": err or "Failed to open media file"})


if __name__ == "__main__":
    import uvicorn

    cfg = load_config()
    host = str(cfg.get("host") or "127.0.0.1")
    port = int(cfg.get("port") or 18765)
    pid_path = LOGS_DIR / "bridge.pid"
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    # Disable Uvicorn access_log so WebSocket URLs containing ?token=... are never logged.
    uvi_config = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False)
    uvi_server = uvicorn.Server(uvi_config)
    state.uvicorn_server = uvi_server
    uvi_server.run()
