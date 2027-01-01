"""Zero-dependency MCP stdio tool server for Gemini Web Bridge CLI (127.0.0.1:18765).

Lets any MCP-compatible coding agent or chat client (Claude Code, Codex,
DeepSeek Harness, Cherry Studio, etc.) call your local Gemini Web Bridge on
demand for high-density consults, native Google Search, media analysis, and
directed conversation callbacks while keeping the primary model unchanged.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SERVER_VERSION = "1.3.0"
DEFAULT_SERVER_NAME = "gemini-web-bridge"
SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")

_MCP_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_MCP_VIDEO_EXTS = {".mp4", ".webm"}
_MCP_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_MCP_MAX_VIDEO_BYTES = 25 * 1024 * 1024
_MCP_MAX_TOTAL_BYTES = 30 * 1024 * 1024

_SLASH_CMD_RE = re.compile(r"^/(raw|web|mcp)\s+", re.IGNORECASE)
_ANY_BRACKET_PREFIX_RE = re.compile(r"^(?:\[[^\]\r\n]{1,40}\]|【[^】\r\n]{1,40}】|［[^］\r\n]{1,40}］)")

PROJECT_ROOT = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
CONFIG_PATH = PROJECT_ROOT / "config.json"
SECRETS_PATH = PROJECT_ROOT / "secrets.json"
DEFAULT_OVERFLOW_DIR = PROJECT_ROOT / "logs" / "mcp_overflow"

BRIDGE_ERROR_SNIPPETS = (
    "gemini web bridge is not connected",
    "not connected to chrome extension",
    "launch the gemini engine",
    "gemini web error (",
)


@dataclass(frozen=True)
class ServerConfig:
    server_name: str = DEFAULT_SERVER_NAME
    default_caller: str = ""
    default_title_prefix: str = ""
    bracket_style: str = "ascii"  # "ascii" or "fullwidth"
    default_ephemeral: bool = False
    max_utf16_chars: int = 0
    overflow_dir: Path = DEFAULT_OVERFLOW_DIR
    default_include_reasoning: bool = False


_CFG = ServerConfig()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = str(os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _local_now() -> _dt.datetime:
    return _dt.datetime.now().astimezone()


def utf16_len(text: str) -> int:
    """Measure string length in UTF-16 code units (matching JS/Dart length limits)."""
    return len(text.encode("utf-16-le")) // 2


def _char_utf16_units(ch: str) -> int:
    return 2 if ord(ch) > 0xFFFF else 1


def _clip_utf16_prefix(text: str, max_u16: int, suffix: str = "...") -> str:
    """Single-pass O(n) prefix clip measured in UTF-16 code units without splitting surrogates."""
    if max_u16 <= 0:
        return ""
    if utf16_len(text) <= max_u16:
        return text
    suffix_u16 = utf16_len(suffix)
    if suffix_u16 >= max_u16:
        budget = max_u16
        suffix_use = ""
    else:
        budget = max_u16 - suffix_u16
        suffix_use = suffix
    used = 0
    out_chars: List[str] = []
    for ch in text:
        w = _char_utf16_units(ch)
        if used + w > budget:
            break
        out_chars.append(ch)
        used += w
    return "".join(out_chars) + suffix_use


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _save_overflow_markdown(full_text: str, overflow_dir: Path, label: str = "gemini_web") -> Path:
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", label).strip("_")[:24] or "gemini_web"
    ts = _local_now().strftime("%Y%m%d-%H%M%S")
    path = overflow_dir / f"{ts}_{safe_label}_{secrets.token_hex(3)}.md"
    _atomic_write_text(path, full_text)
    return path


def _apply_utf16_budget(
    text: str,
    *,
    max_utf16_chars: int,
    overflow_dir: Path,
    label: str = "gemini_web",
) -> str:
    """Enforce strict < max_utf16_chars UTF-16 budget, spilling full text to overflow_dir."""
    if max_utf16_chars <= 0:
        return text
    if utf16_len(text) < max_utf16_chars:
        return text
    try:
        saved_path = _save_overflow_markdown(text, overflow_dir, label=label)
        footer = f"\n\n---\n[Full output saved to] {saved_path}"
    except Exception as exc:
        footer = f"\n\n---\n[Output truncated; failed to save full text: {exc}]"
    # Reserve 1 code unit margin so result stays strictly < max_utf16_chars.
    allowed_body = max(0, max_utf16_chars - 1 - utf16_len(footer))
    if allowed_body <= 0:
        return _clip_utf16_prefix(footer.lstrip(), max_utf16_chars - 1, suffix="...")
    body = _clip_utf16_prefix(text, allowed_body, suffix="…")
    out = body + footer
    if utf16_len(out) >= max_utf16_chars:
        out = _clip_utf16_prefix(out, max_utf16_chars - 1, suffix="…")
    return out


def _load_conn() -> Tuple[str, str]:
    host, port = "127.0.0.1", 18765
    if CONFIG_PATH.is_file():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            raw_host = str(cfg.get("host") or host).strip()
            if raw_host == "0.0.0.0":
                host = "127.0.0.1"
            elif raw_host in ("::", "[::]"):
                host = "[::1]"
            elif ":" in raw_host and not raw_host.startswith("["):
                host = f"[{raw_host}]"
            elif raw_host:
                host = raw_host
            port = int(cfg.get("port") or port)
        except Exception:
            pass
    token = ""
    if SECRETS_PATH.is_file():
        try:
            sec = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            token = str(sec.get("bridge_token") or "").strip()
        except Exception:
            pass
    return f"http://{host}:{port}", token


def _http_json(
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    token: str = "",
    timeout: int = 180,
) -> Dict[str, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code}: {body[:300]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to reach local Gemini Web Bridge ({url}): {exc.reason}") from exc


def _check_bridge_health(base_url: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Fail-fast health check verifying ok, extension_connected, and page_healthy."""
    try:
        health = _http_json(f"{base_url}/api/health", timeout=5)
    except Exception as exc:
        return None, (
            f"Gemini Web Bridge is not running or unreachable ({base_url}): {exc}\n"
            "Start the local bridge service first and try again."
        )
    if health.get("ok") is False:
        return health, f"Gemini Web Bridge reported unhealthy status ({base_url}): ok=false."
    if not health.get("extension_connected"):
        return health, (
            "Gemini Web Bridge backend is online, but the browser extension is not connected. "
            "Confirm the dedicated browser has gemini.google.com/app open and try again."
        )
    if health.get("page_healthy") is False:
        issue = str(health.get("page_issue") or "unhealthy")
        detail = str(health.get("page_issue_detail") or "").strip()
        suffix = f" ({detail})" if detail else ""
        return health, (
            f"Gemini Web Bridge extension is connected, but the page is unhealthy "
            f"(page_healthy=false, issue={issue}){suffix}. "
            "Inspect the Gemini tab in the bridge browser and try again."
        )
    return health, None


def _tool_status() -> Dict[str, Any]:
    base_url, token = _load_conn()
    try:
        health = _http_json(f"{base_url}/api/health", timeout=5)
        state = _http_json(f"{base_url}/api/state", timeout=5)
    except Exception as exc:
        return {
            "content": [{
                "type": "text",
                "text": (
                    f"Gemini Web Bridge is not running or unreachable ({base_url}): {exc}\n"
                    "Start the local Gemini Web Bridge service and try again."
                ),
            }],
            "isError": True,
        }

    ext = state.get("extension") or {}
    connected = bool(health.get("extension_connected"))
    page_healthy = health.get("page_healthy")
    healthy_ok = connected and (page_healthy is not False) and (health.get("ok") is not False)
    page_issue = str(health.get("page_issue") or "").strip()
    page_status = (
        "healthy"
        if healthy_ok
        else (f"unhealthy ({page_issue or 'page_healthy=false'})" if connected else "disconnected")
    )
    lines = [
        f"- Endpoint: {base_url}",
        f"- Bridge Version: {health.get('version') or 'unknown'}",
        f"- Extension: {'connected' if connected else 'disconnected'}",
        f"- Page Health: {page_status}",
        f"- Busy: {'yes' if health.get('busy') else 'no'}",
        f"- Active Profile: {health.get('active_profile') or 'default'}",
        f"- Active Model: {ext.get('active_model') or 'unknown'}",
        f"- Thinking Level: {ext.get('thinking_level') or 'default'}",
        f"- Chat Mode: {ext.get('chat_mode') or 'unknown'}",
        f"- Local Token: {'ready' if bool(token) else 'missing (secrets.json not found)'}",
    ]
    return {"content": [{"type": "text", "text": "\n".join(lines)}], "isError": not healthy_ok}


def _build_media_directives(media_paths: Optional[List[str]]) -> Tuple[List[str], Optional[str]]:
    if not media_paths:
        return [], None
    if not isinstance(media_paths, list):
        return [], "Error: media_paths must be a list of file path strings."
    if len(media_paths) > 4:
        return [], "Error: media_paths supports at most 4 files per turn."
    directives: List[str] = []
    total_bytes = 0
    for raw in media_paths:
        s = str(raw or "").strip()
        if not s:
            continue
        p = Path(s).expanduser()
        if not p.is_file():
            return [], f"Error: media file not found: `{s}`."
        ext = p.suffix.lower()
        size = p.stat().st_size
        if size <= 0:
            return [], f"Error: media file is empty: `{s}`."
        if ext in _MCP_VIDEO_EXTS:
            if size > _MCP_MAX_VIDEO_BYTES:
                return [], f"Error: video exceeds 25 MB limit ({size / (1024 * 1024):.1f} MB): `{s}`."
            tag = "@video"
        elif ext in _MCP_IMAGE_EXTS:
            if size > _MCP_MAX_IMAGE_BYTES:
                return [], f"Error: image exceeds 10 MB limit ({size / (1024 * 1024):.1f} MB): `{s}`."
            tag = "@img"
        else:
            return [], f"Error: unsupported media extension `{ext}` (allowed: images and .mp4/.webm): `{s}`."
        if total_bytes + size > _MCP_MAX_TOTAL_BYTES:
            return [], f"Error: total media size exceeds 30 MB per-turn limit: `{s}`."
        total_bytes += size
        resolved = str(p.resolve())
        directives.append(f'{tag}:"{resolved}"')
    return directives, None


def _sanitize_topic(topic: str, fallback_prompt: str = "") -> str:
    raw = str(topic or "").strip()
    if not raw and fallback_prompt:
        first_line = fallback_prompt.splitlines()[0].strip()
        raw = re.sub(r"[`*_#>]+", "", first_line).strip()
    raw = re.sub(r"[\r\n\t]+", " ", raw)
    raw = raw.replace("【", "[").replace("】", "]").replace("［", "[").replace("］", "]").strip(" ：:-\u3000")
    if not raw:
        return "consult"
    return _clip_utf16_prefix(raw, 28, suffix="")


def _build_bracket_head(
    caller: str,
    topic: str,
    *,
    bracket_style: str = "ascii",
    now: Optional[_dt.datetime] = None,
) -> Tuple[str, str, str]:
    """Build timestamped bracket header.

    - ascii:     tag='[<caller>·MMDD-HHMM]', head='[<caller>·MMDD-HHMM] <topic>', sep=': '
    - fullwidth: tag='【<caller>·MMDD-HHMM】', head='【<caller>·MMDD-HHMM】<topic>', sep='：'
      (strictly NO space, newline, or '---' after closing '】')
    """
    clean_caller = re.sub(r"[\r\n\t\[\]【】［］\s]+", "", str(caller or "").strip()) or "Agent"
    ts = (now or _local_now()).strftime("%m%d-%H%M")
    clean_topic = _sanitize_topic(topic)
    style = (bracket_style or "ascii").strip().lower()
    if style == "fullwidth":
        tag = f"【{clean_caller}·{ts}】"
        return tag, f"{tag}{clean_topic}", "："
    tag = f"[{clean_caller}·{ts}]"
    return tag, f"{tag} {clean_topic}", ": "


def _format_bridge_prompt(
    prompt: str,
    *,
    mode: str,
    directives: List[str],
    auto_bracket_prefix: bool = False,
    bracket_style: str = "ascii",
    caller: str = "",
    topic: str = "",
    now: Optional[_dt.datetime] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    """Compose slash command, optional bracket header, body, and media directives."""
    p = prompt.strip()
    slash_prefix = ""
    body = p
    m_slash = _SLASH_CMD_RE.match(p)
    if m_slash:
        slash_prefix = f"/{m_slash.group(1).lower()} "
        body = p[m_slash.end():].lstrip()
    elif p.startswith("/"):
        # Unknown slash directive (e.g. /handoff): pass through unchanged.
        return ((p + "\n" + " ".join(directives)) if directives else p), None, None
    else:
        m = (mode or "raw").strip().lower()
        if m == "raw":
            slash_prefix = "/raw "
        elif m == "web":
            slash_prefix = "/web "
        elif m == "mcp":
            slash_prefix = "/mcp "

    bracket_tag: Optional[str] = None
    locked_title: Optional[str] = None
    if auto_bracket_prefix and not _ANY_BRACKET_PREFIX_RE.match(body):
        eff_topic = topic or _sanitize_topic("", fallback_prompt=body)
        bracket_tag, locked_title, sep = _build_bracket_head(
            caller,
            eff_topic,
            bracket_style=bracket_style,
            now=now,
        )
        body = f"{locked_title}{sep}{body}"

    if directives:
        body = f"{body}\n" + " ".join(directives)
    return f"{slash_prefix}{body}", locked_title, bracket_tag


def _ask_bridge(
    prompt: str,
    mode: str = "raw",
    timeout_sec: int = 180,
    media_paths: Optional[List[str]] = None,
    caller: Optional[str] = None,
    title_prefix: Optional[str] = None,
    ephemeral: Optional[bool] = None,
    new_chat: bool = False,
    *,
    topic: str = "",
    auto_bracket_prefix: bool = False,
    include_reasoning: bool = True,
    max_utf16_chars: Optional[int] = None,
    overflow_label: str = "gemini_web",
) -> Dict[str, Any]:
    prompt = str(prompt or "").strip()
    if not prompt:
        return {"content": [{"type": "text", "text": "Error: prompt cannot be empty."}], "isError": True}

    directives, media_err = _build_media_directives(media_paths)
    if media_err:
        return {"content": [{"type": "text", "text": media_err}], "isError": True}

    base_url, token = _load_conn()
    _, health_err = _check_bridge_health(base_url)
    if health_err:
        return {"content": [{"type": "text", "text": health_err}], "isError": True}

    has_video = any(d.startswith("@video:") for d in directives)

    eff_caller = str(
        caller
        if caller is not None and str(caller).strip()
        else (_CFG.default_caller or os.environ.get("GEMINI_WEB_CALLER", ""))
    ).strip()
    eff_prefix = str(
        title_prefix
        if title_prefix is not None
        else (_CFG.default_title_prefix or os.environ.get("GEMINI_WEB_TITLE_PREFIX", ""))
    ).strip()
    if ephemeral is not None:
        eff_ephemeral = bool(ephemeral)
    else:
        eff_ephemeral = bool(_CFG.default_ephemeral or _env_bool("GEMINI_WEB_EPHEMERAL", False))

    final_prompt, locked_title, bracket_tag = _format_bridge_prompt(
        prompt,
        mode=mode,
        directives=directives,
        auto_bracket_prefix=auto_bracket_prefix,
        bracket_style=_CFG.bracket_style,
        caller=eff_caller,
        topic=topic,
    )

    if new_chat and not eff_ephemeral:
        try:
            _http_json(f"{base_url}/api/session/new", payload={}, token=token, timeout=25)
        except Exception as exc:
            return {
                "content": [{
                    "type": "text",
                    "text": f"Failed to start a new chat; aborted send to avoid polluting the current tab: {exc}",
                }],
                "isError": True,
            }

    eff_timeout = int(timeout_sec or 180)
    if has_video and eff_timeout == 180:
        eff_timeout = 240
    tmo = max(15, min(600, eff_timeout))
    req_payload: Dict[str, Any] = {
        "model": "gemini-web",
        "stream": False,
        "messages": [{"role": "user", "content": final_prompt}],
    }
    if eff_prefix:
        req_payload["x_title_prefix"] = eff_prefix
    elif bracket_tag and new_chat and not eff_ephemeral:
        req_payload["x_title_prefix"] = bracket_tag
    if locked_title and new_chat and not eff_ephemeral:
        # Optional extension field supported by bridges with explicit title locking.
        req_payload["x_title"] = locked_title
    if eff_caller:
        req_payload["x_caller"] = eff_caller
    if eff_ephemeral:
        req_payload["x_ephemeral"] = True

    resp = _http_json(
        f"{base_url}/v1/chat/completions",
        payload=req_payload,
        token=token,
        timeout=tmo,
    )
    choices = resp.get("choices") or []
    if not choices:
        return {"content": [{"type": "text", "text": "Gemini Web returned no choices."}], "isError": True}

    msg = choices[0].get("message") or {}
    content = str(msg.get("content") or "").strip()
    reasoning = str(msg.get("reasoning_content") or "").strip()

    low = content.lower()
    if any(mk in low for mk in BRIDGE_ERROR_SNIPPETS):
        return {"content": [{"type": "text", "text": content}], "isError": True}

    out_parts: List[str] = []
    if include_reasoning and reasoning:
        out_parts.append(
            f"<details><summary>Gemini Web reasoning ({utf16_len(reasoning)} UTF-16 chars)</summary>\n\n"
            f"{reasoning}\n\n</details>\n"
        )
    out_parts.append(content or "(empty reply)")
    final_text = "\n".join(out_parts)

    eff_max_u16 = _CFG.max_utf16_chars if max_utf16_chars is None else int(max_utf16_chars)
    final_text = _apply_utf16_budget(
        final_text,
        max_utf16_chars=eff_max_u16,
        overflow_dir=_CFG.overflow_dir,
        label=overflow_label,
    )
    return {"content": [{"type": "text", "text": final_text}], "isError": False}


def _callback_bridge(
    target: str,
    message: str,
    caller: Optional[str] = None,
    caller_prefix: Optional[str] = None,
    wait_lock_sec: float = 30.0,
    restore_url: bool = False,
    apply_prefix: bool = False,
    count_in_session: bool = False,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    tgt = str(target or "").strip()
    msg = str(message or "").strip()
    if not tgt:
        return {"content": [{"type": "text", "text": "Error: target cannot be empty."}], "isError": True}
    if not msg:
        return {"content": [{"type": "text", "text": "Error: message cannot be empty."}], "isError": True}

    try:
        wait_val = float(30.0 if wait_lock_sec is None else wait_lock_sec)
    except (TypeError, ValueError):
        return {"content": [{"type": "text", "text": "Error: wait_lock_sec must be a number."}], "isError": True}
    if not math.isfinite(wait_val):
        return {"content": [{"type": "text", "text": "Error: wait_lock_sec must be finite."}], "isError": True}
    wait_val = max(0.0, min(300.0, wait_val))

    base_url, token = _load_conn()
    _, health_err = _check_bridge_health(base_url)
    if health_err:
        return {"content": [{"type": "text", "text": health_err}], "isError": True}

    eff_caller = str(
        caller
        if caller is not None and str(caller).strip()
        else (_CFG.default_caller or os.environ.get("GEMINI_WEB_CALLER", ""))
    ).strip()
    eff_prefix = "CLI" if caller_prefix is None else str(caller_prefix)

    req_payload: Dict[str, Any] = {
        "target": tgt,
        "message": msg,
        "caller": eff_caller,
        "caller_prefix": eff_prefix,
        "wait_lock_sec": wait_val,
        "restore_url": bool(restore_url),
        "apply_prefix": bool(apply_prefix),
        "count_in_session": bool(count_in_session),
    }

    tmo = max(15, min(600, max(int(timeout_sec or 180), int(wait_val) + 60)))
    try:
        resp = _http_json(
            f"{base_url}/api/callback",
            payload=req_payload,
            token=token,
            timeout=tmo,
        )
    except Exception as exc:
        return {"content": [{"type": "text", "text": f"Callback failed: {exc}"}], "isError": True}

    if not resp.get("ok"):
        err = str(resp.get("error") or "callback_failed")
        return {
            "content": [{"type": "text", "text": f"Callback failed ({err}): target={tgt}"}],
            "isError": True,
        }

    resolved_target = str(resp.get("target") or tgt)
    restored = bool(resp.get("restored", False))
    reply = str(resp.get("reply") or "").strip() or "(empty reply)"
    header = f"Target: {resolved_target} | Restored: {'true' if restored else 'false'}"
    final_text = f"{header}\n\n{reply}"
    final_text = _apply_utf16_budget(
        final_text,
        max_utf16_chars=_CFG.max_utf16_chars,
        overflow_dir=_CFG.overflow_dir,
        label="callback",
    )
    return {"content": [{"type": "text", "text": final_text}], "isError": False}


TOOLS = [
    {
        "name": "gemini_web_consult",
        "description": (
            "Single-turn high-density consultation via local Gemini Web Bridge (127.0.0.1:18765, zero API fee). "
            "Ideal for architecture/diff review, long-document analysis, native Google Search (mode='web'), and "
            "image/video inspection (media_paths). Starts a new chat by default with a timestamped bracket header, "
            "omits reasoning unless requested, and spills oversized replies when --max-utf16-chars is configured. "
            "Do not use for high-frequency loops or pass secrets/.env files."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Complete self-contained question, code snippet, or review packet.",
                },
                "topic": {
                    "type": "string",
                    "description": "Optional short topic label included in the auto-generated bracket header.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["raw", "web", "mcp", "default"],
                    "default": "raw",
                    "description": "raw=plain advisor turn (default); web=native Google Search; mcp=web MCP; default=bridge default.",
                },
                "media_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 4,
                    "description": "Optional local image (<=10 MB) or .mp4/.webm video (<=25 MB) paths, up to 4 files.",
                },
                "new_chat": {
                    "type": "boolean",
                    "default": True,
                    "description": "Start a fresh conversation before sending (default true).",
                },
                "ephemeral": {
                    "type": "boolean",
                    "default": False,
                    "description": "Delete the temporary chat from the sidebar after returning.",
                },
                "include_reasoning": {
                    "type": "boolean",
                    "description": "Optionally include <details> reasoning output (defaults to --include-reasoning flag).",
                },
                "timeout_sec": {
                    "type": "integer",
                    "default": 240,
                    "minimum": 15,
                    "maximum": 600,
                    "description": "Request timeout in seconds (default 240).",
                },
                "caller": {
                    "type": "string",
                    "description": "Optional caller label override (defaults to --caller flag).",
                },
                "title_prefix": {
                    "type": "string",
                    "description": "Optional explicit title prefix override.",
                },
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_web_callback",
        "description": (
            "Send a directed callback message back to an existing Gemini Web conversation via POST /api/callback "
            "(protected by the bridge anti-collision turn lock). Accepts a full conversation URL, bare or c_ "
            "conversation ID, or title target. Do not pass secrets or API keys."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Target conversation URL, bare/c_ conversation ID, or sidebar title.",
                },
                "message": {
                    "type": "string",
                    "description": "Callback message text to deliver to the target conversation.",
                },
                "caller": {
                    "type": "string",
                    "description": "Optional caller identifier tag (defaults to --caller flag).",
                },
                "caller_prefix": {
                    "type": "string",
                    "default": "CLI",
                    "description": "Prefix before caller tag (default 'CLI'; pass empty string '' for [<caller>]).",
                },
                "wait_lock_sec": {
                    "type": "number",
                    "default": 30,
                    "minimum": 0,
                    "maximum": 300,
                    "description": "Seconds to wait for the bridge turn lock if busy (default 30).",
                },
                "restore_url": {
                    "type": "boolean",
                    "default": False,
                    "description": "Return the browser tab to the previously open conversation after sending.",
                },
                "apply_prefix": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to apply the bridge default prompt prefix.",
                },
                "count_in_session": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to increment the active CLI session turn counter.",
                },
                "timeout_sec": {
                    "type": "integer",
                    "default": 180,
                    "minimum": 15,
                    "maximum": 600,
                    "description": "Request timeout in seconds (automatically raised to cover wait_lock_sec + 60).",
                },
            },
            "required": ["target", "message"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_web_status",
        "description": "Check local Gemini Web Bridge (127.0.0.1:18765) health, extension connection, page_healthy, model, and mode.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_web_ask",
        "description": (
            "Query the local Gemini Web session as a zero-API-fee advisor "
            "(legacy alias kept for backward compatibility; prefer gemini_web_consult for new callers). "
            "Do not use for high-frequency loops or pass secrets/.env files."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Prompt, code snippet, or review context to send.",
                },
                "media_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 4,
                    "description": "Optional local image (.png/.jpg/.webp/.gif) or video (.mp4/.webm, <=25 MB) paths.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["raw", "mcp", "default"],
                    "default": "raw",
                    "description": "raw=plain advisor turn; mcp=web MCP; default=bridge default.",
                },
                "timeout_sec": {
                    "type": "integer",
                    "default": 180,
                    "minimum": 15,
                    "maximum": 600,
                },
                "caller": {
                    "type": "string",
                    "description": "Optional caller identifier tag.",
                },
                "title_prefix": {
                    "type": "string",
                    "description": "Optional custom conversation title prefix (overrides caller).",
                },
                "ephemeral": {
                    "type": "boolean",
                    "default": False,
                    "description": "Temporary chat mode (auto-deleted after reply).",
                },
                "new_chat": {
                    "type": "boolean",
                    "default": False,
                    "description": "Start a new conversation before sending.",
                },
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "gemini_web_search",
        "description": "Run native Google Search via the local Gemini Web session (uses /web prefix) and return a cited summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query or topic.",
                },
                "timeout_sec": {
                    "type": "integer",
                    "default": 180,
                    "minimum": 15,
                    "maximum": 600,
                },
                "caller": {
                    "type": "string",
                    "description": "Optional caller identifier tag.",
                },
                "title_prefix": {
                    "type": "string",
                    "description": "Optional custom conversation title prefix.",
                },
                "ephemeral": {
                    "type": "boolean",
                    "default": False,
                    "description": "Temporary chat mode (auto-deleted after reply).",
                },
                "new_chat": {
                    "type": "boolean",
                    "default": False,
                    "description": "Start a new conversation before searching.",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def _handle_request(req: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(req, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
        }

    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or SUPPORTED_PROTOCOLS[0])
        proto = client_ver if client_ver in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": _CFG.server_name, "version": SERVER_VERSION},
            },
        }

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            if name == "gemini_web_status":
                res = _tool_status()
            elif name == "gemini_web_consult":
                inc_reason = (
                    bool(args["include_reasoning"])
                    if "include_reasoning" in args and args["include_reasoning"] is not None
                    else _CFG.default_include_reasoning
                )
                res = _ask_bridge(
                    args.get("prompt", ""),
                    mode=str(args.get("mode") or "raw"),
                    timeout_sec=int(args.get("timeout_sec") or 240),
                    media_paths=args.get("media_paths"),
                    caller=args.get("caller"),
                    title_prefix=args.get("title_prefix"),
                    ephemeral=args.get("ephemeral"),
                    new_chat=bool(args.get("new_chat", True)),
                    topic=str(args.get("topic") or ""),
                    auto_bracket_prefix=True,
                    include_reasoning=inc_reason,
                    overflow_label=str(args.get("topic") or "consult"),
                )
            elif name == "gemini_web_callback":
                res = _callback_bridge(
                    target=args.get("target", ""),
                    message=args.get("message", ""),
                    caller=args.get("caller"),
                    caller_prefix=args.get("caller_prefix") if "caller_prefix" in args else None,
                    wait_lock_sec=args.get("wait_lock_sec", 30.0),
                    restore_url=bool(args.get("restore_url", False)),
                    apply_prefix=bool(args.get("apply_prefix", False)),
                    count_in_session=bool(args.get("count_in_session", False)),
                    timeout_sec=int(args.get("timeout_sec") or 180),
                )
            elif name == "gemini_web_ask":
                res = _ask_bridge(
                    args.get("prompt", ""),
                    mode=str(args.get("mode") or "raw"),
                    timeout_sec=int(args.get("timeout_sec") or 180),
                    media_paths=args.get("media_paths"),
                    caller=args.get("caller"),
                    title_prefix=args.get("title_prefix"),
                    ephemeral=args.get("ephemeral"),
                    new_chat=bool(args.get("new_chat", False)),
                    auto_bracket_prefix=bool(args.get("new_chat", False)),
                    include_reasoning=True,
                    overflow_label="gemini_ask",
                )
            elif name == "gemini_web_search":
                res = _ask_bridge(
                    args.get("query", ""),
                    mode="web",
                    timeout_sec=int(args.get("timeout_sec") or 180),
                    caller=args.get("caller"),
                    title_prefix=args.get("title_prefix"),
                    ephemeral=args.get("ephemeral"),
                    new_chat=bool(args.get("new_chat", False)),
                    auto_bracket_prefix=bool(args.get("new_chat", False)),
                    include_reasoning=True,
                    overflow_label="gemini_search",
                )
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": res}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Tool execution failed: {exc}"}], "isError": True},
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


_MAX_MCP_MESSAGE_BYTES = 64 * 1024 * 1024


def _read_message() -> Optional[Tuple[Any, bool]]:
    """Read one JSON-RPC message (supports newline-delimited JSON and Content-Length framing)."""
    buf = sys.stdin.buffer
    while True:
        raw_line = buf.readline()
        if not raw_line:
            return None
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            if length < 0 or length > _MAX_MCP_MESSAGE_BYTES:
                raise ValueError(f"Invalid Content-Length: {length}")
            while True:
                hdr = buf.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = buf.read(length)
            if not body:
                return None
            return json.loads(body.decode("utf-8")), True
        return json.loads(stripped.decode("utf-8")), False


def _write_message(obj: Dict[str, Any], use_content_length: bool) -> None:
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    out = sys.stdout.buffer
    if use_content_length:
        header = f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
        out.write(header + payload)
    else:
        out.write(payload + b"\n")
    out.flush()


def _parse_cli_args(argv: Optional[List[str]] = None) -> ServerConfig:
    parser = argparse.ArgumentParser(
        prog="mcp_tool_server.py",
        description="Zero-dependency MCP stdio server wrapping Gemini Web Bridge CLI (127.0.0.1:18765)",
    )
    parser.add_argument("--server-name", default=DEFAULT_SERVER_NAME, help="MCP serverInfo.name")
    parser.add_argument("--caller", default="", help="Default caller tag (e.g. ClaudeCode, Codex, Agent)")
    parser.add_argument("--title-prefix", default="", help="Optional fallback title prefix")
    parser.add_argument(
        "--bracket-style",
        choices=("ascii", "fullwidth"),
        default="ascii",
        help="Bracket header style for auto-titled consults (default: ascii)",
    )
    parser.add_argument("--ephemeral", action="store_true", help="Default ephemeral mode (auto-delete chat)")
    parser.add_argument(
        "--max-utf16-chars",
        type=int,
        default=0,
        help="Strict UTF-16 output budget (< N chars; 0 disables truncation)",
    )
    parser.add_argument(
        "--overflow-dir",
        default=str(DEFAULT_OVERFLOW_DIR),
        help="Directory where full replies are spilled when exceeding --max-utf16-chars",
    )
    parser.add_argument(
        "--include-reasoning",
        action="store_true",
        help="Include <details> reasoning block by default in gemini_web_consult",
    )
    ns = parser.parse_args(argv)
    return ServerConfig(
        server_name=str(ns.server_name or DEFAULT_SERVER_NAME).strip() or DEFAULT_SERVER_NAME,
        default_caller=str(ns.caller or "").strip(),
        default_title_prefix=str(ns.title_prefix or "").strip(),
        bracket_style=str(ns.bracket_style or "ascii").strip().lower(),
        default_ephemeral=bool(ns.ephemeral),
        max_utf16_chars=max(0, int(ns.max_utf16_chars or 0)),
        overflow_dir=Path(os.path.abspath(str(ns.overflow_dir or DEFAULT_OVERFLOW_DIR))),
        default_include_reasoning=bool(ns.include_reasoning),
    )


def main(argv: Optional[List[str]] = None) -> None:
    global _CFG
    _CFG = _parse_cli_args(argv)
    while True:
        try:
            msg_pack = _read_message()
        except Exception as exc:
            sys.stderr.write(f"[gemini-web-mcp] parse error: {exc}\n")
            sys.stderr.flush()
            continue
        if msg_pack is None:
            break
        req, framed = msg_pack
        try:
            resp = _handle_request(req)
        except Exception as exc:
            rid = req.get("id") if isinstance(req, dict) else None
            resp = {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32603, "message": f"internal error: {exc}"},
            }
        if resp is not None:
            _write_message(resp, framed)


if __name__ == "__main__":
    main()
