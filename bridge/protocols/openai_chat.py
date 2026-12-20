"""OpenAI Chat Completions local loopback protocol adapter (/v1/chat/completions & /v1/models).

Translates standard OpenAI Chat Completions payloads into the bridge's internal
Gemini-style canonical body so external local clients (Cline, Roo Code, Aider,
Cherry Studio, Open WebUI, Continue, T3 Code, OpenAI SDKs) can connect directly
to http://127.0.0.1:18765/v1 while still executing 100% through the user's own
authenticated local browser session.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional

from bridge.gemini_sse import DEFAULT_MODELS

_DATA_URI_RE = re.compile(r"^data:((?:image|video)/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL | re.IGNORECASE)


def _convert_content_to_gemini_parts(content: Any) -> List[Dict[str, Any]]:
    """Convert OpenAI string or multimodal content array into Gemini-style parts."""
    parts: List[Dict[str, Any]] = []
    if isinstance(content, str):
        if content:
            parts.append({"text": content})
        return parts

    if isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                if item:
                    parts.append({"text": item})
                continue
            if not isinstance(item, dict):
                continue
            itype = str(item.get("type") or "").lower()
            if itype in {"text", "input_text"} and isinstance(item.get("text"), str):
                parts.append({"text": item["text"]})
            elif itype in {"image_url", "input_image", "video_url", "input_video"}:
                media_obj = item.get("image_url") if item.get("image_url") is not None else item.get("video_url")
                if media_obj is None:
                    media_obj = item.get("url")
                url = media_obj.get("url") if isinstance(media_obj, dict) else (media_obj if isinstance(media_obj, str) else "")
                if isinstance(url, str):
                    m = _DATA_URI_RE.match(url.strip())
                    if m:
                        parts.append(
                            {
                                "inlineData": {
                                    "mimeType": m.group(1).lower(),
                                    "data": m.group(2).strip(),
                                }
                            }
                        )
    return parts


def openai_chat_to_gemini_body(body: Dict[str, Any]) -> Dict[str, Any]:
    """Translate an OpenAI /v1/chat/completions request body into internal Gemini body format."""
    messages = body.get("messages") or []
    system_chunks: List[str] = []
    contents: List[Dict[str, Any]] = []

    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "user").lower()
            content = msg.get("content")

            if role in {"system", "developer"}:
                parts = _convert_content_to_gemini_parts(content)
                txt = "\n".join(p["text"] for p in parts if isinstance(p.get("text"), str)).strip()
                if txt:
                    system_chunks.append(txt)
                continue

            if role == "tool":
                name = str(msg.get("name") or msg.get("tool_call_id") or "tool")
                parts = _convert_content_to_gemini_parts(content)
                txt = "\n".join(p["text"] for p in parts if isinstance(p.get("text"), str)).strip()
                if txt:
                    contents.append(
                        {
                            "role": "user",
                            "parts": [{"functionResponse": {"name": name, "response": txt}}],
                        }
                    )
                continue

            gemini_role = "model" if role == "assistant" else "user"
            parts = _convert_content_to_gemini_parts(content)
            if parts:
                contents.append({"role": gemini_role, "parts": parts})

    out: Dict[str, Any] = {"contents": contents}
    if system_chunks:
        out["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_chunks)}]}
    return out


def _usage_to_openai(usage_meta: Optional[Dict[str, int]]) -> Dict[str, int]:
    meta = usage_meta or {}
    pt = int(meta.get("promptTokenCount") or 0)
    ct = int(meta.get("candidatesTokenCount") or 0)
    tt = int(meta.get("totalTokenCount") or (pt + ct))
    return {
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "total_tokens": tt,
    }


def build_openai_models_response() -> Dict[str, Any]:
    """Return a standard OpenAI GET /v1/models list payload."""
    created = 1735689600
    data: List[Dict[str, Any]] = []
    for m in DEFAULT_MODELS:
        mid = str(m.get("name") or "gemini-web").removeprefix("models/")
        data.append(
            {
                "id": mid,
                "object": "model",
                "created": created,
                "owned_by": "gemini-web-bridge",
            }
        )
    return {"object": "list", "data": data}


def build_openai_stream_chunk(
    completion_id: str,
    model: str,
    created: int,
    *,
    content: Optional[str] = None,
    reasoning_content: Optional[str] = None,
    role: Optional[str] = None,
    finish_reason: Optional[str] = None,
    usage_metadata: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """Build one OpenAI chat.completion.chunk SSE JSON frame."""
    delta: Dict[str, Any] = {}
    if role:
        delta["role"] = role
    if reasoning_content:
        delta["reasoning_content"] = reasoning_content
    if content is not None:
        delta["content"] = content

    frame: Dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }
    if usage_metadata is not None:
        frame["usage"] = _usage_to_openai(usage_metadata)
    return frame


def build_openai_chat_completion(
    model: str,
    content: str,
    *,
    reasoning_content: str = "",
    usage_metadata: Optional[Dict[str, int]] = None,
    completion_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a standard non-streaming OpenAI chat.completion response."""
    msg: Dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning_content:
        msg["reasoning_content"] = reasoning_content
    return {
        "id": completion_id or f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": msg,
                "finish_reason": "stop",
            }
        ],
        "usage": _usage_to_openai(usage_metadata),
    }


def format_openai_sse_frame(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def format_openai_sse_done() -> str:
    return "data: [DONE]\n\n"
