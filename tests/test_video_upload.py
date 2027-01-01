"""Unit tests for local MP4/WebM video upload support across bridge, protocol, and MCP tool server."""

from __future__ import annotations

import asyncio
import base64
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException, UploadFile

from bridge import gemini_sse, server
from bridge.media_store import MediaStore, estimate_base64_decoded_bytes, normalize_media_mime
from bridge.protocols.openai_chat import openai_chat_to_gemini_body


def test_media_store_saves_and_reloads_video_files(tmp_path: Path) -> None:
    store = MediaStore(tmp_path)
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    webm_bytes = b"\x1a\x45\xdf\xa3webm_sample"

    rec_mp4 = store.save_bytes(mp4_bytes, mime_type="video/mp4", source="upload", alt="demo.mp4")
    rec_webm = store.save_bytes(webm_bytes, mime_type="video/webm", source="upload", alt="demo.webm")

    assert rec_mp4["filename"].endswith(".mp4")
    assert rec_mp4["mime_type"] == "video/mp4"
    assert rec_webm["filename"].endswith(".webm")
    assert rec_webm["mime_type"] == "video/webm"

    # Remove index to force disk rebuild and verify video files are preserved with accurate MIME
    store.index_path.unlink()
    rebuilt = MediaStore(tmp_path)
    by_name = {item["filename"]: item for item in rebuilt.list_media()}
    assert rec_mp4["filename"] in by_name
    assert by_name[rec_mp4["filename"]]["mime_type"] == "video/mp4"
    assert rec_webm["filename"] in by_name
    assert by_name[rec_webm["filename"]]["mime_type"] == "video/webm"

    # Reject unknown MIME with unknown extension instead of silently saving as .png
    with pytest.raises(ValueError):
        store.save_bytes(b"hello", mime_type="application/octet-stream", alt="payload.bin")

    # Fallback by filename extension when browser sends application/octet-stream for .mp4
    rec_fallback = store.save_bytes(mp4_bytes, mime_type="application/octet-stream", alt="fallback.mp4")
    assert rec_fallback["filename"].endswith(".mp4")
    assert rec_fallback["mime_type"] == "video/mp4"


def test_normalize_mime_and_base64_estimate() -> None:
    assert normalize_media_mime("image/jpg") == "image/jpeg"
    assert normalize_media_mime("video/mp4; codecs=avc1") == "video/mp4"
    assert normalize_media_mime("application/octet-stream", "clip.webm") == "video/webm"
    assert normalize_media_mime("application/octet-stream", "notes.txt") is None

    raw = b"0123456789abcdef"
    b64 = base64.b64encode(raw).decode("ascii")
    assert estimate_base64_decoded_bytes(b64) == len(raw)


def test_parse_video_and_media_directives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mp4_path = tmp_path / "clip 01.mp4"
    mp4_bytes = b"\x00\x00\x00\x18ftypisom"
    mp4_path.write_bytes(mp4_bytes)

    webm_path = tmp_path / "clip.webm"
    webm_path.write_bytes(b"\x1a\x45\xdf\xa3")

    cleaned, media, errors = gemini_sse.parse_img_directives(
        f'Analyze @video:"{mp4_path}" and @media:{webm_path} carefully'
    )
    assert errors == []
    assert cleaned == "Analyze and carefully"
    assert len(media) == 2
    assert media[0]["mimeType"] == "video/mp4"
    assert media[0]["filename"] == "clip 01.mp4"
    assert base64.b64decode(media[0]["dataBase64"]) == mp4_bytes
    assert media[1]["mimeType"] == "video/webm"

    # @img should still reject .mp4 to preserve existing contract
    _, media_bad, errs_bad = gemini_sse.parse_img_directives(f'@img:"{mp4_path}" test')
    assert media_bad == []
    assert any("Unsupported image type `.mp4`" in e for e in errs_bad)

    # Oversized video should be rejected via stat() before reading
    monkeypatch.setattr(gemini_sse, "MAX_LOCAL_VIDEO_BYTES", 8)
    _, media_big, errs_big = gemini_sse.parse_img_directives(f'@video:"{mp4_path}"')
    assert media_big == []
    assert any("Video too large" in e for e in errs_big)

    # Total turn media byte limit enforced across multiple files
    monkeypatch.setattr(gemini_sse, "MAX_LOCAL_VIDEO_BYTES", 1024)
    monkeypatch.setattr(gemini_sse, "MAX_TURN_TOTAL_MEDIA_BYTES", 14)
    _, media_tot, errs_tot = gemini_sse.parse_img_directives(
        f'@video:"{mp4_path}" @video:"{webm_path}"'
    )
    assert len(media_tot) == 1
    assert any("Total media size exceeds" in e for e in errs_tot)

    # Empty video should be rejected
    empty_mp4 = tmp_path / "empty.mp4"
    empty_mp4.write_bytes(b"")
    _, media_empty, errs_empty = gemini_sse.parse_img_directives(f'@video:"{empty_mp4}"')
    assert media_empty == []
    assert any("is empty" in e for e in errs_empty)


def test_openai_chat_converts_video_data_uri_and_enforces_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = b"\x00\x00\x00\x18ftypmp42"
    b64 = base64.b64encode(raw).decode("ascii")
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "What happens in this clip?"},
                    {"type": "video_url", "video_url": {"url": f"data:video/mp4;base64,{b64}"}},
                ],
            }
        ]
    }
    gem = openai_chat_to_gemini_body(body)
    parts = gem["contents"][0]["parts"]
    assert parts[0] == {"text": "What happens in this clip?"}
    assert parts[1] == {"inlineData": {"mimeType": "video/mp4", "data": b64}}

    # extract_latest_user_turn validates inline video size without decoding
    monkeypatch.setattr(gemini_sse, "MAX_LOCAL_VIDEO_BYTES", 4)
    parsed = gemini_sse.extract_latest_user_turn(gem)
    assert parsed.images == []
    assert any("exceeds" in e for e in parsed.image_errors)

    # Unsupported inline MIME type rejected cleanly
    bad_body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": "check"},
                    {"inlineData": {"mimeType": "video/quicktime", "data": b64}},
                ],
            }
        ]
    }
    parsed_bad = gemini_sse.extract_latest_user_turn(bad_body)
    assert parsed_bad.images == []
    assert any("Unsupported inline media MIME type" in e for e in parsed_bad.image_errors)


def test_guarded_mcp_accepts_inline_video_and_enforces_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = b"\x00\x00\x00\x18ftypmp42"
    b64 = base64.b64encode(raw).decode("ascii")
    opts = server._parse_guarded_mcp_options(
        {
            "x_guarded_mcp": True,
            "x_inline_images": [{"mimeType": "video/mp4", "dataBase64": b64}],
        }
    )
    assert opts is not None
    assert len(opts["inline_images"]) == 1
    assert opts["inline_images"][0]["mimeType"] == "video/mp4"
    assert opts["inline_images"][0]["filename"] == "video_1.mp4"

    # Enforce separate video byte cap (pre-decode)
    monkeypatch.setattr(server, "_MAX_INLINE_VIDEO_BYTES", 4)
    with pytest.raises(HTTPException) as exc_info:
        server._parse_guarded_mcp_options(
            {
                "x_guarded_mcp": True,
                "x_inline_images": [{"mimeType": "video/mp4", "dataBase64": b64}],
            }
        )
    assert exc_info.value.status_code == 400

    # Enforce total turn byte cap across multiple videos
    monkeypatch.setattr(server, "_MAX_INLINE_VIDEO_BYTES", 1024)
    monkeypatch.setattr(server, "_MAX_TURN_TOTAL_MEDIA_BYTES", 16)
    with pytest.raises(HTTPException) as exc_tot:
        server._parse_guarded_mcp_options(
            {
                "x_guarded_mcp": True,
                "x_inline_images": [
                    {"mimeType": "video/mp4", "dataBase64": b64},
                    {"mimeType": "video/mp4", "dataBase64": b64},
                ],
            }
        )
    assert exc_tot.value.status_code == 400


def test_api_upload_media_mime_and_streaming_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server.state, "media_store", MediaStore(tmp_path))

    # Reject unknown MIME + unknown extension (no silent .png fallback)
    bad_file = UploadFile(
        file=BytesIO(b"not a media file"),
        filename="evil.exe",
        headers={"content-type": "application/octet-stream"},
    )
    with pytest.raises(HTTPException) as exc_bad:
        asyncio.run(server.api_upload_media(file=bad_file, inject=False))
    assert exc_bad.value.status_code == 400

    # Enforce video size cap even when content-type is application/octet-stream with .mp4 filename
    monkeypatch.setattr(server, "_MAX_INLINE_VIDEO_BYTES", 8)
    big_mp4 = UploadFile(
        file=BytesIO(b"\x00" * 32),
        filename="too_big.mp4",
        headers={"content-type": "application/octet-stream"},
    )
    with pytest.raises(HTTPException) as exc_big:
        asyncio.run(server.api_upload_media(file=big_mp4, inject=False))
    assert exc_big.value.status_code == 400


def test_mcp_tool_server_media_paths_and_slash_commands(tmp_path: Path) -> None:
    mcp_tool_server = pytest.importorskip("bridge.mcp_tool_server", reason="optional mcp_tool_server module not present in this repo")
    mp4 = tmp_path / "sample clip.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")

    captured = {}

    def fake_http_json(url: str, payload=None, token: str = "", timeout: int = 180):
        if url.endswith("/api/health"):
            return {"ok": True, "extension_connected": True}
        captured["url"] = url
        captured["payload"] = payload
        captured["timeout"] = timeout
        return {"choices": [{"message": {"content": "视频里有一只猫在打哈欠。"}}]}

    with patch.object(mcp_tool_server, "_http_json", side_effect=fake_http_json):
        # Default timeout 180 auto-bumps to 240 when video is attached
        res = mcp_tool_server._ask_bridge(
            "看看这段视频",
            mode="raw",
            timeout_sec=180,
            media_paths=[str(mp4), str(png)],
        )

    assert res["isError"] is False
    assert captured["timeout"] == 240
    sent_content = captured["payload"]["messages"][0]["content"]
    assert sent_content.startswith("/raw ")
    assert f'@video:"{mp4.resolve()}"' in sent_content
    assert f'@img:"{png.resolve()}"' in sent_content
    assert "看看这段视频" in sent_content

    # Leading slash command in prompt must stay at index 0, not get prefixed with /raw
    with patch.object(mcp_tool_server, "_http_json", side_effect=fake_http_json):
        res_slash = mcp_tool_server._ask_bridge(
            "/web 看看这段视频",
            mode="raw",
            media_paths=[str(mp4)],
        )
    assert res_slash["isError"] is False
    slash_content = captured["payload"]["messages"][0]["content"]
    assert slash_content.startswith("/web 看看这段视频")
    assert not slash_content.startswith("/raw ")
    assert f'@video:"{mp4.resolve()}"' in slash_content

    # Missing file returns clean MCP error without calling HTTP
    err_res = mcp_tool_server._ask_bridge("test", media_paths=[str(tmp_path / "nope.mp4")])
    assert err_res["isError"] is True
    err_text = err_res["content"][0]["text"]
    assert ("media file not found" in err_text.lower()) or ("找不到媒体文件" in err_text)
