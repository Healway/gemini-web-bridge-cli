"""Directed conversation callback helpers & anti-collision lock utilities."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from typing import Any, Callable, Dict, List, Optional

from fastapi.responses import JSONResponse

logger = logging.getLogger("gemini_bridge.callback")

_CONV_URL_RE = re.compile(r"^https?://gemini\.google\.com/(?:app|gem)/", re.IGNORECASE)
_BARE_CONV_ID_RE = re.compile(r"^(?:c_)?([0-9a-f]{10,32})$", re.IGNORECASE)
_EXTRACT_APP_ID_RE = re.compile(r"/app/([0-9a-f]{8,64})", re.IGNORECASE)


def normalize_callback_target(raw: str) -> str:
    """Normalize a conversation target (full URL, bare/c_ conv ID, or title/index)."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if _CONV_URL_RE.match(s):
        return s
    m = _BARE_CONV_ID_RE.match(s)
    if m:
        return f"https://gemini.google.com/app/{m.group(1).lower()}"
    return s


def extract_app_conv_id(url_or_target: str) -> Optional[str]:
    m = _EXTRACT_APP_ID_RE.search(str(url_or_target or ""))
    return m.group(1).lower() if m else None


def urls_match_target(current_url: str, target_norm: str) -> bool:
    """Return True if current_url already points to the normalized target conversation."""
    cur_id = extract_app_conv_id(current_url)
    tgt_id = extract_app_conv_id(target_norm)
    if cur_id and tgt_id:
        return cur_id == tgt_id
    return bool(current_url and target_norm and current_url.rstrip("/") == target_norm.rstrip("/"))


def format_callback_message(message: str, caller: str = "", caller_prefix: str = "CLI") -> str:
    """Prepend [<prefix>·<caller>] (or [<caller>] when prefix is empty) unless already present."""
    msg = str(message or "").strip()
    tag = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(caller or "")).strip()[:48]
    if not msg or not tag:
        return msg
    prefix = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(caller_prefix or "")).strip()[:24]
    header = f"[{prefix}·{tag}]" if prefix else f"[{tag}]"
    if not msg.startswith(header):
        return f"{header} {msg}"
    return msg


async def acquire_lock_with_wait(lock: asyncio.Lock, wait_sec: float = 0.0) -> bool:
    """Acquire an asyncio.Lock with optional bounded wait (anti-collision guard)."""
    wait = max(0.0, min(300.0, float(wait_sec or 0.0)))
    if wait <= 0.0:
        if lock.locked():
            return False
        await lock.acquire()
        return True
    try:
        await asyncio.wait_for(lock.acquire(), timeout=wait)
        return True
    except asyncio.TimeoutError:
        return False


def _parse_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True
        if s in ("false", "0", "no", "off", ""):
            return False
    return default


async def recheck_extension_page_health(state: Any, ext: Any, timeout_s: float = 3.5) -> bool:
    """Return True if ext page is healthy; when marked unhealthy, do one live INSPECT_DOM re-check."""
    if ext is None:
        return False
    if getattr(ext, "page_healthy", True):
        return True
    send_req = getattr(state, "send_ext_request", None)
    if callable(send_req):
        try:
            probe = await send_req(ext, {"type": "INSPECT_DOM", "action": "summary"}, timeout_s=timeout_s)
            data = probe.get("data") if isinstance(probe, dict) else None
            if isinstance(data, dict) and "pageHealthy" in data:
                healthy = bool(data.get("pageHealthy"))
                ext.page_healthy = healthy
                ext.page_issue = "" if healthy else str(data.get("pageIssue") or "")
                ext.page_issue_detail = "" if healthy else str(data.get("pageIssueDetail") or "")
                if "editorFound" in data:
                    ext.editor_ready = bool(data.get("editorFound"))
                if data.get("url"):
                    ext.url = str(data.get("url"))
                if healthy:
                    bcast = getattr(state, "broadcast_companion", None)
                    snap = getattr(state, "snapshot", None)
                    if callable(bcast) and callable(snap):
                        await bcast({"type": "STATE", "state": snap()})
                return healthy
        except Exception as exc:
            import logging
            logging.getLogger("gemini_bridge").warning("Live page health re-check failed: %s", exc)
    return False


async def run_directed_callback(
    state: Any,
    execute_web_turn_fn: Callable[..., Any],
    body: Dict[str, Any],
) -> JSONResponse:
    """Atomically switch to a target conversation and send a callback message under turn_lock."""
    target_norm = normalize_callback_target(str(body.get("target") or ""))
    caller = str(body.get("caller") or "").strip()
    raw_prefix = body.get("caller_prefix", "CLI")
    caller_prefix = "" if raw_prefix is None else str(raw_prefix).strip()
    final_msg = format_callback_message(
        str(body.get("message") or ""),
        caller=caller,
        caller_prefix=caller_prefix,
    )
    if not target_norm:
        return JSONResponse({"ok": False, "error": "missing_target"}, status_code=400)
    if not final_msg:
        return JSONResponse({"ok": False, "error": "missing_message"}, status_code=400)

    raw_wait = body.get("wait_lock_sec", 0.0)
    try:
        wait_lock_sec = float(0.0 if raw_wait is None or raw_wait == "" else raw_wait)
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "invalid_wait_lock_sec"}, status_code=400)
    if not math.isfinite(wait_lock_sec) or wait_lock_sec < 0:
        return JSONResponse({"ok": False, "error": "invalid_wait_lock_sec"}, status_code=400)

    restore_url = _parse_bool(body.get("restore_url"), False)
    apply_prefix = _parse_bool(body.get("apply_prefix"), False)
    count_in_session = _parse_bool(body.get("count_in_session"), False)

    acquired = await acquire_lock_with_wait(state.turn_lock, wait_lock_sec)
    if not acquired:
        return JSONResponse(
            {"ok": False, "error": "busy", "lock_owner": state.turn_lock_owner},
            status_code=409,
        )

    state.turn_lock_owner = {
        "kind": "callback",
        "caller": caller or "CLI",
        "target": target_norm,
        "started_at": round(time.time(), 3),
    }
    try:
        ext = state.get_active_extension()
        if ext is None:
            return JSONResponse({"ok": False, "error": "offline"}, status_code=503)
        if not await recheck_extension_page_health(state, ext, timeout_s=3.5):
            issue = str(getattr(ext, "page_issue", "") or "unhealthy")
            detail = str(getattr(ext, "page_issue_detail", "") or "")
            return JSONResponse({"ok": False, "error": f"page_unhealthy:{issue}", "page_issue": issue, "page_issue_detail": detail}, status_code=503)

        prev_url = ext.url or ""
        opened_item: Dict[str, Any] = {}
        switched_conv = False
        if not urls_match_target(prev_url, target_norm):
            opened = await state.send_ext_request(
                ext,
                {"type": "OPEN_CONVERSATION", "target": target_norm},
                timeout_s=25.0,
            )
            if not opened.get("ok"):
                return JSONResponse(
                    {
                        "ok": False,
                        "error": str(opened.get("error") or "failed_to_open_conversation"),
                        "target": target_norm,
                    },
                    status_code=404,
                )
            switched_conv = True
            opened_item = opened.get("item") or {}
            if opened_item.get("url"):
                ext.url = str(opened_item["url"])

        chunks: List[str] = []
        final_text = ""
        turn_err = ""
        async for ev in execute_web_turn_fn(
            ext,
            final_msg,
            [],
            apply_prefix=apply_prefix,
            new_chat=False,
            count_in_session=count_in_session,
        ):
            kind = ev.get("kind")
            if kind == "delta" and ev.get("text"):
                chunks.append(str(ev["text"]))
            elif kind == "done":
                final_text = str(ev.get("final_text") or "".join(chunks))
            elif kind == "error":
                turn_err = str(ev.get("error") or ev.get("code") or "turn_error")

        if not final_text and chunks:
            final_text = "".join(chunks)

        restored = False
        if restore_url and prev_url and (switched_conv or not urls_match_target(ext.url or "", prev_url)):
            try:
                back = await state.send_ext_request(
                    ext,
                    {"type": "OPEN_CONVERSATION", "target": prev_url},
                    timeout_s=20.0,
                )
                if back.get("ok"):
                    ext.url = prev_url
                    restored = True
            except Exception as exc:
                logger.warning("Callback restore_url failed: %s", exc)

        return JSONResponse(
            {
                "ok": not bool(turn_err),
                "target": target_norm,
                "caller": caller,
                "reply": final_text,
                "error": turn_err,
                "opened": opened_item,
                "restored": restored,
            },
            status_code=200 if not turn_err else 502,
        )
    finally:
        state.turn_lock_owner = None
        state.turn_lock.release()
