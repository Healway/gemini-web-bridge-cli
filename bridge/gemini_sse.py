"""Gemini v1beta API compatibility helpers, SSE framing, @img parser, and slash directives."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
from dataclasses import dataclass, field
from os.path import expanduser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bridge.features.context_inject import LOCAL_CONTEXT_SEPARATOR
from bridge.media_store import (
    ALLOWED_VIDEO_MIMES,
    EXT_TO_MIME,
    MAX_INLINE_IMAGE_BYTES,
    MAX_LOCAL_VIDEO_BYTES,
    MAX_TURN_MEDIA_COUNT,
    MAX_TURN_TOTAL_MEDIA_BYTES,
    MIME_TO_EXT,
    estimate_base64_decoded_bytes,
    normalize_media_mime,
)

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SUPPORTED_VIDEO_EXTS = {".mp4", ".webm"}
SUPPORTED_MEDIA_EXTS = SUPPORTED_IMAGE_EXTS | SUPPORTED_VIDEO_EXTS
_EXPLICIT_MIME_BY_EXT = EXT_TO_MIME

# Model aliases exposed on GET /v1beta/models so agy --model <alias> always resolves cleanly
DEFAULT_MODELS: List[Dict[str, Any]] = [
    {
        "name": "models/gemini-4-hydrogen-low",
        "version": "1.0",
        "displayName": "Gemini Web Bridge (4-hydrogen-low alias)",
        "description": "Local bridge routing to authenticated gemini.google.com session",
        "inputTokenLimit": 1048576,
        "outputTokenLimit": 65536,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    },
    {
        "name": "models/gemini-4-neon-medium",
        "version": "1.0",
        "displayName": "Gemini Web Bridge (4-neon-medium alias)",
        "description": "Local bridge routing to authenticated gemini.google.com session",
        "inputTokenLimit": 1048576,
        "outputTokenLimit": 65536,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    },
    {
        "name": "models/gemini-3.6-flash",
        "version": "1.0",
        "displayName": "Gemini Web Bridge (3.6-flash alias)",
        "description": "Local bridge routing to authenticated gemini.google.com session",
        "inputTokenLimit": 1048576,
        "outputTokenLimit": 65536,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    },
    {
        "name": "models/gemini-2.5-pro",
        "version": "1.0",
        "displayName": "Gemini Web Bridge (2.5-pro alias)",
        "description": "Local bridge routing to authenticated gemini.google.com session",
        "inputTokenLimit": 1048576,
        "outputTokenLimit": 65536,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    },
    {
        "name": "models/gemini-2.5-flash",
        "version": "1.0",
        "displayName": "Gemini Web Bridge (2.5-flash alias)",
        "description": "Local bridge routing to authenticated gemini.google.com session",
        "inputTokenLimit": 1048576,
        "outputTokenLimit": 65536,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    },
    {
        "name": "models/gemini-web",
        "version": "1.0",
        "displayName": "Gemini Web Bridge (default)",
        "description": "Local bridge routing to authenticated gemini.google.com session",
        "inputTokenLimit": 1048576,
        "outputTokenLimit": 65536,
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    },
]

_MEDIA_DIRECTIVE_RE = re.compile(r'@(img|video|media):(?:"([^"]+)"|\'([^\']+)\'|((?:\\.|[^\s\\])+))')
_IMG_DIRECTIVE_RE = _MEDIA_DIRECTIVE_RE
_POSIX_SHELL_UNESCAPE_RE = re.compile(r'\\([ \t\'"()\[\]&;<>|*?$`!])')
_CJK_RE = re.compile(r"[\u3000-\u303f\u3040-\u309f\u30a0-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>")
_AGY_WRAPPER_TAGS_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE|EPHEMERAL_MESSAGE)>[\s\S]*?</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE|EPHEMERAL_MESSAGE)>",
    re.IGNORECASE,
)


def unwrap_agy_user_text(raw: str) -> str:
    """Extract clean user prompt from agy CLI's <USER_REQUEST>...</USER_REQUEST> envelope."""
    if not raw:
        return ""
    matches = _USER_REQUEST_RE.findall(raw)
    if matches:
        return matches[-1].strip()
    cleaned = _AGY_WRAPPER_TAGS_RE.sub("", raw).strip()
    return cleaned


def estimate_tokens(text: str) -> int:
    """Heuristic token estimator: CJK char ≈ 1.5 tokens, ASCII/other ≈ 0.25 tokens/char."""
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    other_count = max(0, len(text) - cjk_count)
    est = int(round(cjk_count * 1.5 + other_count * 0.25))
    return max(1, est)


@dataclass
class ParsedUserTurn:
    text: str
    images: List[Dict[str, Any]] = field(default_factory=list)
    image_errors: List[str] = field(default_factory=list)
    dropped_bytes: int = 0
    is_agy_aux_request: bool = False
    system_text: str = ""
    history_text: str = ""
    history_turns: int = 0


@dataclass
class SlashDirective:
    command: Optional[str]  # status, model, usage, new, handoff, raw, web, mcp, or None
    arg: str


def parse_img_directives(
    text: str,
    *,
    existing_count: int = 0,
    existing_bytes: int = 0,
) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """Extract repeatable @img:<path>, @video:<path>, or @media:<path> directives and load local media bytes."""
    images: List[Dict[str, Any]] = []
    errors: List[str] = []
    total_bytes = max(0, existing_bytes)

    def _replace(match: re.Match[str]) -> str:
        nonlocal total_bytes
        tag = (match.group(1) or "img").lower()
        quoted = match.group(2) or match.group(3)
        unquoted = match.group(4)
        raw_path = (quoted or unquoted or "").strip()
        if not raw_path:
            return ""
        label = "Video" if tag == "video" else ("Media" if tag == "media" else "Image")
        if existing_count + len(images) >= MAX_TURN_MEDIA_COUNT:
            errors.append(f"Too many media attachments (max {MAX_TURN_MEDIA_COUNT} per turn): `{raw_path}`")
            return ""
        expanded_path = expanduser(raw_path)
        if raw_path.startswith("~") and expanded_path == raw_path:
            errors.append(f"{label} not found: `{raw_path}`")
            return ""
        p = Path(expanded_path)
        if (not p.exists() or not p.is_file()) and unquoted and "\\" in raw_path:
            unescaped = _POSIX_SHELL_UNESCAPE_RE.sub(r"\1", raw_path)
            alt = Path(expanduser(unescaped))
            if alt.exists() and alt.is_file():
                p = alt
                raw_path = unescaped
        if not p.exists() or not p.is_file():
            errors.append(f"{label} not found: `{raw_path}`")
            return ""
        ext = p.suffix.lower()
        allowed_exts = (
            SUPPORTED_VIDEO_EXTS
            if tag == "video"
            else (SUPPORTED_MEDIA_EXTS if tag == "media" else SUPPORTED_IMAGE_EXTS)
        )
        if ext not in allowed_exts:
            kind = "video" if tag == "video" else ("media" if tag == "media" else "image")
            errors.append(f"Unsupported {kind} type `{ext}`: `{raw_path}`")
            return ""
        try:
            file_size = p.stat().st_size
            if file_size <= 0:
                errors.append(f"{label} file is empty: `{raw_path}`")
                return ""
            is_video = ext in SUPPORTED_VIDEO_EXTS
            max_file_bytes = MAX_LOCAL_VIDEO_BYTES if is_video else MAX_INLINE_IMAGE_BYTES
            if file_size > max_file_bytes:
                max_mb = max_file_bytes // (1024 * 1024)
                kind_label = "Video" if is_video else "Image"
                errors.append(
                    f"{kind_label} too large ({file_size / (1024 * 1024):.1f} MB > {max_mb} MB limit): `{raw_path}`"
                )
                return ""
            if total_bytes + file_size > MAX_TURN_TOTAL_MEDIA_BYTES:
                max_total_mb = MAX_TURN_TOTAL_MEDIA_BYTES // (1024 * 1024)
                errors.append(
                    f"Total media size exceeds {max_total_mb} MB turn limit at `{raw_path}`"
                )
                return ""
            raw_bytes = p.read_bytes()
            mime_type = _EXPLICIT_MIME_BY_EXT.get(ext) or mimetypes.guess_type(str(p))[0] or f"image/{ext.lstrip('.')}"
            if mime_type == "image/jpg":
                mime_type = "image/jpeg"
            total_bytes += file_size
            images.append(
                {
                    "mimeType": mime_type,
                    "dataBase64": base64.b64encode(raw_bytes).decode("ascii"),
                    "filename": p.name,
                    "sourcePath": str(p),
                }
            )
        except OSError as exc:
            errors.append(f"Failed to read `{raw_path}`: {exc}")
        return ""

    request_text, separator, context = text.partition(LOCAL_CONTEXT_SEPARATOR)
    cleaned = _MEDIA_DIRECTIVE_RE.sub(_replace, request_text)
    # Collapse excessive spaces left behind where directives were stripped, preserving newlines
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    return cleaned + separator + context, images, errors


def _extract_parts_text(parts: Any, *, include_function_responses: bool = True) -> List[str]:
    out: List[str] = []
    if not isinstance(parts, list):
        return out
    for part in parts:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str) and part["text"].strip():
            out.append(part["text"])
        elif include_function_responses:
            fr = part.get("functionResponse") or part.get("function_response")
            if isinstance(fr, dict):
                fname = str(fr.get("name") or "tool")
                resp = fr.get("response")
                try:
                    resp_s = json.dumps(resp, ensure_ascii=False) if not isinstance(resp, str) else resp
                except Exception:
                    resp_s = str(resp)
                if resp_s:
                    out.append(f"[Tool Result `{fname}`]: {resp_s[:4000]}")
    return out


def _extract_system_instruction(body: Dict[str, Any], max_chars: int = 12000) -> str:
    """Extract concise systemInstruction text for external clients (skips giant >24KB agy tool blobs)."""
    raw = body.get("systemInstruction")
    if raw is None:
        raw = body.get("system_instruction")
    if raw is None:
        return ""
    texts: List[str] = []
    if isinstance(raw, str):
        texts.append(raw)
    elif isinstance(raw, dict):
        texts.extend(_extract_parts_text(raw.get("parts"), include_function_responses=False))
        if isinstance(raw.get("text"), str):
            texts.append(raw["text"])
    joined = "\n".join(t.strip() for t in texts if t and t.strip()).strip()
    if not joined:
        return ""
    # Skip massive agy-style internal system prompts (>24KB) so they don't bloat Gemini Web
    if len(joined.encode("utf-8")) > 24000:
        return ""
    if len(joined) > max_chars:
        return joined[:max_chars] + "\n... [system context truncated]"
    return joined


def _format_prior_history(
    contents: List[Any],
    latest_idx: int,
    max_chars: int = 20000,
    *,
    unwrap_agy_envelope: bool = True,
) -> Tuple[str, int]:
    """Format prior conversation turns (before latest_idx) for stateless API clients like T3 Code."""
    if latest_idx <= 0:
        return "", 0
    blocks: List[str] = []
    turn_count = 0
    for item in contents[:latest_idx]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user").lower()
        parts_txt = _extract_parts_text(item.get("parts"), include_function_responses=True)
        joined = "\n".join(t.strip() for t in parts_txt if t and t.strip()).strip()
        if not joined:
            continue
        # Clean agy envelopes if present (skipped for guarded MCP prompts)
        if unwrap_agy_envelope:
            joined = unwrap_agy_user_text(joined)
        if not joined:
            continue
        label = "Assistant" if role in {"model", "assistant"} else "User"
        if len(joined) > 4000:
            joined = joined[:4000] + "\n... [truncated]"
        blocks.append(f"[{label}]\n{joined}")
        turn_count += 1
    if not blocks:
        return "", 0
    # Keep the most recent turns within max_chars budget
    selected: List[str] = []
    total = 0
    for blk in reversed(blocks):
        if total + len(blk) > max_chars and selected:
            break
        selected.append(blk)
        total += len(blk) + 2
    selected.reverse()
    return "\n\n".join(selected), turn_count


def extract_latest_user_turn(
    body: Dict[str, Any],
    *,
    allow_local_attachments: bool = True,
    unwrap_agy_envelope: bool = True,
) -> ParsedUserTurn:
    """Drop tools/toolConfig, extract latest user turn, and preserve concise system/history context."""
    dropped_bytes = 0
    for key in ("tools", "toolConfig", "systemInstruction", "system_instruction"):
        if key in body and body[key] is not None:
            try:
                dropped_bytes += len(json.dumps(body[key], ensure_ascii=False).encode("utf-8"))
            except Exception:
                pass

    contents = body.get("contents") or []
    latest_user: Optional[Dict[str, Any]] = None
    latest_idx = -1
    if isinstance(contents, list):
        for idx in range(len(contents) - 1, -1, -1):
            item = contents[idx]
            if not isinstance(item, dict):
                continue
            role = (item.get("role") or "user").lower()
            if role == "user":
                latest_user = item
                latest_idx = idx
                break
        if latest_user is None and contents:
            last = contents[-1]
            if isinstance(last, dict):
                latest_user = last
                latest_idx = len(contents) - 1

    text_parts: List[str] = []
    images: List[Dict[str, Any]] = []
    inline_errors: List[str] = []
    inline_total_bytes = 0

    if latest_user:
        parts = latest_user.get("parts") or []
        if isinstance(parts, list):
            for idx, part in enumerate(parts):
                if not isinstance(part, dict):
                    continue
                if "text" in part and isinstance(part["text"], str):
                    text_parts.append(part["text"])
                else:
                    fr = part.get("functionResponse") or part.get("function_response")
                    if isinstance(fr, dict):
                        fname = str(fr.get("name") or "tool")
                        resp = fr.get("response")
                        try:
                            resp_s = json.dumps(resp, ensure_ascii=False) if not isinstance(resp, str) else resp
                        except Exception:
                            resp_s = str(resp)
                        if resp_s:
                            text_parts.append(f"[Tool Result `{fname}`]: {resp_s[:6000]}")
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    raw_mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png")
                    norm_mime = normalize_media_mime(raw_mime)
                    if not norm_mime:
                        inline_errors.append(f"Unsupported inline media MIME type `{raw_mime}`")
                        continue
                    if len(images) >= MAX_TURN_MEDIA_COUNT:
                        inline_errors.append(f"Too many inline media attachments (max {MAX_TURN_MEDIA_COUNT} per turn)")
                        continue
                    b64_data = str(inline["data"]).strip()
                    est_bytes = estimate_base64_decoded_bytes(b64_data)
                    is_video = norm_mime in ALLOWED_VIDEO_MIMES
                    max_file_bytes = MAX_LOCAL_VIDEO_BYTES if is_video else MAX_INLINE_IMAGE_BYTES
                    if est_bytes <= 0 or est_bytes > max_file_bytes:
                        max_mb = max_file_bytes // (1024 * 1024)
                        kind_label = "Video" if is_video else "Image"
                        inline_errors.append(
                            f"Inline {kind_label.lower()} exceeds {max_mb} MB limit or is empty ({est_bytes / (1024 * 1024):.1f} MB)"
                        )
                        continue
                    if inline_total_bytes + est_bytes > MAX_TURN_TOTAL_MEDIA_BYTES:
                        max_total_mb = MAX_TURN_TOTAL_MEDIA_BYTES // (1024 * 1024)
                        inline_errors.append(f"Total inline media size exceeds {max_total_mb} MB turn limit")
                        continue
                    inline_total_bytes += est_bytes
                    ext = MIME_TO_EXT[norm_mime]
                    images.append(
                        {
                            "mimeType": norm_mime,
                            "dataBase64": b64_data,
                            "filename": f"inline_{idx + 1}{ext}",
                        }
                    )

    raw_joined = "\n".join(t for t in text_parts if t).strip()
    has_user_req_tag = bool(_USER_REQUEST_RE.search(raw_joined)) if unwrap_agy_envelope else False
    combined_text = unwrap_agy_user_text(raw_joined) if unwrap_agy_envelope else raw_joined
    if allow_local_attachments:
        cleaned_text, file_images, dir_errors = parse_img_directives(
            combined_text,
            existing_count=len(images),
            existing_bytes=inline_total_bytes,
        )
        images.extend(file_images)
        img_errors = inline_errors + dir_errors
    else:
        cleaned_text = combined_text
        img_errors = inline_errors

    # Detect agy CLI's internal background title/summary requests (they carry agy's ~94KB
    # systemInstruction/tools, have NO <USER_REQUEST> envelope, and start with internal prompts
    # like "The following is a..."). Short-circuiting them prevents stealing turn_lock or polluting Gemini Web!
    is_aux = False
    if dropped_bytes >= 20000 and not has_user_req_tag:
        low = raw_joined.lower()
        if (
            low.startswith("the following is a")
            or "conversation title" in low
            or "generate a short title" in low
            or "summarize the following conversation" in low
            or len(cleaned_text) < 25 and low.startswith("the following")
        ):
            is_aux = True

    system_text = "" if has_user_req_tag else _extract_system_instruction(body)
    history_text, history_turns = (
        _format_prior_history(contents, latest_idx, unwrap_agy_envelope=unwrap_agy_envelope)
        if isinstance(contents, list) and latest_idx > 0
        else ("", 0)
    )

    return ParsedUserTurn(
        text=cleaned_text,
        images=images,
        image_errors=img_errors,
        dropped_bytes=dropped_bytes,
        is_agy_aux_request=is_aux,
        system_text=system_text,
        history_text=history_text,
        history_turns=history_turns,
    )


def parse_slash_directive(text: str) -> SlashDirective:
    """Parse leading /, !, or : directive: status, model, think, mode, usage, new, handoff, raw, web, search, mcp."""
    stripped = (text or "").strip()
    if not stripped or stripped[0] not in ("/", "!", ":"):
        return SlashDirective(command=None, arg=stripped)

    m = re.match(r"^[!/:](?:g)?([a-zA-Z0-9_-]+)(?:\s+([\s\S]*))?$", stripped)
    if not m:
        return SlashDirective(command=None, arg=stripped)

    cmd = m.group(1).lower()
    arg = (m.group(2) or "").strip()

    if cmd == "search":
        cmd = "web"
    elif cmd == "thinking":
        cmd = "think"
    elif cmd in {"chats", "resume"}:
        cmd = "history"

    if cmd in {"status", "model", "think", "mode", "usage", "history", "new", "handoff", "raw", "web", "mcp"}:
        return SlashDirective(command=cmd, arg=arg)

    return SlashDirective(command=None, arg=stripped)


def build_gemini_chunk(
    text: str = "",
    *,
    thought: bool = False,
    finish_reason: Optional[str] = None,
    usage_metadata: Optional[Dict[str, int]] = None,
    model_version: str = "gemini-web",
) -> Dict[str, Any]:
    """Build a valid Gemini v1beta GenerateContentResponse frame."""
    part: Dict[str, Any] = {"text": text}
    if thought:
        part["thought"] = True
    candidate: Dict[str, Any] = {
        "content": {
            "role": "model",
            "parts": [part],
        },
        "index": 0,
    }
    if finish_reason:
        candidate["finishReason"] = finish_reason

    payload: Dict[str, Any] = {
        "candidates": [candidate],
        "modelVersion": model_version,
    }
    if usage_metadata:
        payload["usageMetadata"] = usage_metadata
    return payload


def format_sse_frame(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
