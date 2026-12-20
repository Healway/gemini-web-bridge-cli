"""Standalone open-source modern TUI CLI for Gemini Web Local Bridge.

Inspired by Antigravity (agy) CLI aesthetics — 100% open-source Python (rich + prompt_toolkit),
zero dependency on external agy.exe or ~/.gemini/.

Features:
  - Rainbow emblem header + active profile & workspace path
  - Live streaming Markdown rendering with syntax-highlighted code blocks & animated spinner
  - Interactive '/' slash-command autocomplete dropdown with descriptions
  - Sticky bottom status bar showing real-time Gemini Web state:
      ● 网页桥 | 网页余 XX% · 周余 YY% | 上下文 X轮/Y% | Neon·Medium · Chat
  - Persistent command history + clean non-interactive '-p' print mode
"""

from __future__ import annotations

import argparse
import atexit
import codecs
import ctypes
import io
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

import httpx
from pygments import highlight as pygments_highlight
from pygments.formatters import TerminalTrueColorFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from prompt_toolkit import PromptSession
from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style as PTStyle
from rich import box
from rich.cells import cell_len, get_character_cell_size
from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

PROJECT_ROOT = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bridge.features import (
    APP_VERSION,
    FeatureRouter,
    MIN_EXTENSION_VERSION,
    V11_SLASH_COMMANDS,
    expand_prompt_mentions,
    is_extension_outdated,
    read_cached_update_status,
    start_background_update_check,
)

CONFIG_PATH = PROJECT_ROOT / "config.json"
SECRETS_PATH = PROJECT_ROOT / "secrets.json"
HISTORY_PATH = PROJECT_ROOT / "logs" / ".cli_history"

if os.name == "nt":
    os.system("")

CLI_VERSION = APP_VERSION

SLASH_COMMANDS: list[Tuple[str, str]] = [
    *V11_SLASH_COMMANDS,
    ("/history", "列出或切换历史会话 (/history 查看列表，/history 2 切到第2条)"),
    ("/browser", "显示或隐藏后台 Gemini 网页窗口"),
    ("/ui", "唤起伴生小窗控制面板 (账号/额度/媒体/网页显隐)"),
    ("/trace", "查看完整思考轨迹浮层 (Ctrl+T，支持←/→翻轮) · 切换显示 (F2)"),
    ("/mode task", "切换为 Task 自主任务模式"),
    ("/mode chat", "切换为 Chat 默认对话模式"),
    ("/think", "查看或切换思考深度 (/think low | medium | high)"),
    ("/model", "列出或切换网页端模型 (如 /model Auto, /model Everyday help)"),
    ("/usage", "同步官方 Gemini Web 配额 (Usage limits) 与本地账本"),
    ("/new", "在网页端新建空白对话并清零上下文计数"),
    ("/handoff", "总结压缩当前会话 -> 存盘 handoffs/ -> 自动开新对话续接"),
    ("/resume", "切换到指定历史会话 (同 /history，如 /resume 1 或关键词)"),
    ("/web", "绕过 MCP，使用原生 Google Search 并保留引用链接"),
    ("/raw", "仅本轮跳过 @MCP 自动前缀"),
    ("/mcp", "仅本轮强制附加 @MCP 前缀（使用 /ui 中配置的 App 名称）"),
    ("/status", "查看桥接、模型、思考深度、配额与 Always Allow 状态"),
    ("/clear", "清屏并重绘顶部标题"),
    ("/help", "显示全部快捷键与命令帮助"),
    ("/exit", "退出 CLI 并自动关闭桥接与后台浏览器进程"),
]


class SlashCompleter(Completer):
    def __init__(self, extra_provider=None) -> None:
        self._extra_provider = extra_provider

    def get_completions(self, document, complete_event) -> Iterable[Completion]:
        text = document.text_before_cursor.lstrip()
        if not text.startswith("/"):
            return
        low = text.lower()
        entries = list(SLASH_COMMANDS)
        if callable(self._extra_provider):
            try:
                entries.extend(self._extra_provider())
            except Exception:
                pass
        for cmd, desc in entries:
            if cmd.lower().startswith(low):
                yield Completion(
                    cmd,
                    start_position=-len(text),
                    display=cmd,
                    display_meta=desc,
                )


def load_connection() -> Tuple[str, str]:
    host, port = "127.0.0.1", 18765
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            host = str(cfg.get("host") or host)
            port = int(cfg.get("port") or port)
        except Exception:
            pass
    token = ""
    if SECRETS_PATH.exists():
        try:
            sec = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            token = str(sec.get("bridge_token") or "")
        except Exception:
            pass
    return f"http://{host}:{port}", token


def fetch_state(client: httpx.Client, base_url: str) -> Optional[Dict[str, Any]]:
    try:
        r = client.get(f"{base_url}/api/state", timeout=1.2)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def _render_emblem_lines() -> list[Text]:
    """Render a crisp 16x12 half-block colorful crossed Hammer & Sickle emblem (6 terminal rows)."""
    # S=Sickle gold (continuous smooth crescent), H=Hammer head crimson, h=Hammer shaft coral-orange, X=Crossing bright gold
    bitmap = [
        ".....SSSSSS.....",
        "...SSS....SSS...",
        "....HHH.....SS..",
        "...HHHHH....SS..",
        "..HHHH......SS..",
        "...HH.hh....SS..",
        ".......hh..SS...",
        "....SS..XXSS....",
        "...SSSSSXXh.....",
        "..SS..SS..hh....",
        ".SS........hh...",
        "............h...",
    ]
    palette = {
        "S": "#facc15",  # bright gold sickle
        "H": "#ef4444",  # vivid crimson hammer head
        "h": "#fb923c",  # warm orange-red hammer shaft
        "X": "#fde047",  # glowing gold intersection
    }
    rows: list[Text] = []
    for y in range(0, len(bitmap), 2):
        top = bitmap[y]
        bot = bitmap[y + 1]
        t = Text()
        for ch_t, ch_b in zip(top, bot):
            ct = palette.get(ch_t)
            cb = palette.get(ch_b)
            if ct and cb:
                if ct == cb:
                    t.append("█", style=ct)
                else:
                    t.append("▀", style=f"{ct} on {cb}")
            elif ct:
                t.append("▀", style=ct)
            elif cb:
                t.append("▄", style=cb)
            else:
                t.append(" ")
        rows.append(t)
    return rows


def print_banner(console: Console, base_url: str, st: Optional[Dict[str, Any]]) -> None:
    ext = (st or {}).get("extension") or {}
    model = ext.get("active_model") or "Gemini Web"
    think = f" ({ext['thinking_level']})" if ext.get("thinking_level") else ""
    default_mode = str(((st or {}).get("config") or {}).get("gemini_mode") or "task").title()
    sess_turns = int(((st or {}).get("session") or {}).get("turn_count") or 0)
    mode = default_mode if (sess_turns == 0 and default_mode == "Task") else (ext.get("chat_mode") or default_mode)
    profile = (st or {}).get("active_profile") or "default"

    emblem_rows = _render_emblem_lines()
    meta_lines = [
        Text.assemble(("Gemini Web Bridge CLI ", "bold #60a5fa"), (f"v{CLI_VERSION}", "#94a3b8")),
        Text(f"Standalone Open-Source TUI  ·  profile: {profile}", style="#94a3b8"),
        Text(f"{model}{think}  ·  {mode}  ·  {base_url}", style="#cbd5e1"),
        Text(str(Path.cwd()), style="#64748b"),
        Text("Type / menu  ·  ? 新手提示  ·  Ctrl+T 轨迹  ·  F2/Ctrl+O 隐藏  ·  Enter 发送", style="#64748b"),
        Text("", style=""),
    ]

    console.print()
    for art, meta in zip(emblem_rows, meta_lines):
        row = Text()
        row.append_text(art)
        row.append("  ")
        row.append_text(meta)
        console.print(row)

    cfg = (st or {}).get("config") if isinstance((st or {}).get("config"), dict) else None
    cached_upd = read_cached_update_status(PROJECT_ROOT, current_version=CLI_VERSION, config=cfg)
    if cached_upd and cached_upd.has_update and cached_upd.latest_version:
        console.print(
            f"  [bold #22c55e]✦ 发现新版本 v{cached_upd.latest_version}[/] "
            f"[#94a3b8]（当前 v{CLI_VERSION}）· 输入 [/][bold #60a5fa]/update[/][#94a3b8] 安全升级[/]"
        )
    if (st or {}).get("extension_connected") and is_extension_outdated(ext.get("version"), MIN_EXTENSION_VERSION):
        console.print(
            f"  [bold #eab308]⚠ 浏览器扩展版本 ({ext.get('version')}) 低于要求 (v{MIN_EXTENSION_VERSION})[/]"
            "[#94a3b8] · 输入 [/][bold #60a5fa]/reload[/][#94a3b8] 一键热重载扩展（或在 edge://extensions 点刷新）[/]"
        )
    console.print()


def print_help(console: Console) -> None:
    quick_tips = Text.assemble(
        ("新手 4 步速览 / Beginner Quick Start\n", "bold #60a5fa"),
        ("  1. 首次启动输入 ", "#cbd5e1"), ("/browser", "bold #7dd3fc"), (" 唤出网页 → 登录 Google 并在扩展页加载 ", "#cbd5e1"), ("extension/", "bold #7dd3fc"), ("（已内置桥接+自动允许）→ 再输 ", "#cbd5e1"), ("/browser", "bold #7dd3fc"), (" 隐藏。\n", "#cbd5e1"),
        ("  2. 无需配置 MCP 即可直接对话、Task 自主模式、", "#cbd5e1"), ("/web", "bold #7dd3fc"), (" 联网、", "#cbd5e1"), ("@img:", "bold #7dd3fc"), (" 传图（支持 macOS 拖拽路径）、", "#cbd5e1"), ("/history", "bold #7dd3fc"), (" 切历史。\n", "#cbd5e1"),
        ("  3. (可选) 让 Gemini 操作本机文件/终端：输入 ", "#cbd5e1"), ("/ui", "bold #7dd3fc"), (" 绑定任意网页端 MCP（推荐单机 ", "#cbd5e1"), ("local-shell-mcp", "bold #c084fc"), ("，不锁定单一工具）。\n", "#cbd5e1"),
        ("  4. 常用快捷键：", "#cbd5e1"),
        ("Ctrl+T", "bold #facc15"), (" 查看思考轨迹（←/→ 翻轮） · ", "#94a3b8"),
        ("F2 / Ctrl+O", "bold #facc15"), (" 隐藏/切换轨迹 · ", "#94a3b8"),
        ("Ctrl+C", "bold #facc15"), (" 强行打断 · ", "#94a3b8"),
        ("Shift+Enter / Ctrl+J / Alt+Enter", "bold #facc15"), (" 换行", "#94a3b8"),
    )
    console.print(Panel(quick_tips, title="[bold #60a5fa]? 使用指南 / Quick Guide[/]", border_style="#334155", padding=(0, 1)))

    tbl = Table(title="核心功能指令 (输入 / 自动弹出菜单)", border_style="#334155", header_style="bold #93c5fd")
    tbl.add_column("Command", style="bold #60a5fa", no_wrap=True)
    tbl.add_column("Description", style="#e2e8f0")
    for cmd, desc in SLASH_COMMANDS:
        tbl.add_row(cmd, desc)
    tbl.add_row('@file:<path>', '注入本地源码文件上下文 (无需 MCP，含空格请加引号)')
    tbl.add_row('@git', '注入当前仓库 git status + git diff 上下文 (无需 MCP)')
    tbl.add_row('@img:<path>', '附加本地图片 (含空格加引号，如 @img:"D:\\a b\\1.png" 或 @img:"/Users/you/a b/1.png")')
    tbl.add_row('@video:<path>', '附加本地视频 (.mp4/.webm，≤25 MB，如 @video:"D:\\clips\\demo.mp4"；@media: 通用)')
    tbl.add_row('?', '随时呼出本新手指南与核心指令提示框')
    console.print(tbl)


def build_bottom_toolbar(state_cache: Dict[str, Any], client: httpx.Client, base_url: str) -> HTML:
    now = time.monotonic()
    if now - state_cache.get("ts", 0.0) >= 1.5:
        state_cache["data"] = fetch_state(client, base_url)
        state_cache["ts"] = now

    st = state_cache.get("data")
    if not st or not st.get("ok"):
        return HTML(" <style fg='#ef4444'><b>● 网页桥离线</b></style> <style fg='#94a3b8'>(请运行 一键启动-Gemini网页CLI 或 ./scripts/mac/launch-all.sh)</style> ")

    ext = st.get("extension") or {}
    connected = bool(st.get("extension_connected"))
    sess = st.get("session") or {}
    off = (st.get("usage") or {}).get("official") or {}

    chunks = []
    if not connected:
        chunks.append("<style fg='#ef4444'><b>● 扩展未连</b></style>")
    elif sess.get("busy"):
        chunks.append("<style fg='#eab308'><b>● 生成中</b></style>")
    else:
        chunks.append("<style fg='#22c55e'><b>● 网页桥</b></style>")

    cur_pct = off.get("currentPct")
    wk_pct = off.get("weeklyPct")
    if isinstance(cur_pct, (int, float)):
        cur_rem = max(0, int(100 - cur_pct))
        c_col = "#ef4444" if cur_rem <= 15 else ("#eab308" if cur_rem <= 40 else "#22c55e")
        q = f"<style fg='{c_col}'>网页余 <b>{cur_rem}%</b></style>"
        if isinstance(wk_pct, (int, float)):
            wk_rem = max(0, int(100 - wk_pct))
            w_col = "#ef4444" if wk_rem <= 15 else ("#eab308" if wk_rem <= 40 else "#22c55e")
            q += f" <style fg='#64748b'>·</style> <style fg='{w_col}'>周余 {wk_rem}%</style>"
        chunks.append(q)
    else:
        chunks.append("<style fg='#94a3b8'>网页余 待同步(/usage)</style>")

    turns = int(sess.get("turn_count") or 0)
    est_tok = int(sess.get("est_total_tokens") or 0)
    hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
    ctx_pct = min(100, round(est_tok / hard_tok * 100))
    level = sess.get("guard_level") or "ok"
    ctx_col = "#ef4444" if (level == "hard" or ctx_pct >= 85) else ("#eab308" if (level == "soft" or ctx_pct >= 50) else "#60a5fa")
    chunks.append(f"<style fg='{ctx_col}'>上下文 {turns}轮/{ctx_pct}%</style>")

    model = ext.get("active_model") or "Web"
    think = f"·{ext['thinking_level']}" if ext.get("thinking_level") else ""
    default_mode = str(((st or {}).get("config") or {}).get("gemini_mode") or "task").title()
    mode = ext.get("chat_mode") or default_mode
    chunks.append(f"<style fg='#c084fc'><b>{model}{think}</b></style> <style fg='#64748b'>·</style> <style fg='#e2e8f0'>{mode}</style>")

    sep = " <style fg='#475569'>│</style> "
    return HTML(" " + sep.join(chunks) + "  <style fg='#64748b'>(/help)</style> ")


def stream_plain(
    client: httpx.Client,
    base_url: str,
    token: str,
    prompt: str,
    *,
    json_output: bool = False,
) -> int:
    """Plain stdout streaming (or structured --json) for non-interactive -p mode."""
    expanded = expand_prompt_mentions(prompt, Path.cwd())
    url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": expanded.prompt}]}]}
    answer_chunks: list[str] = []
    thought_chunks: list[str] = []
    try:
        with client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
            if resp.status_code != 200:
                err_txt = resp.read().decode("utf-8", errors="replace")
                if json_output:
                    print(json.dumps({"ok": False, "status": resp.status_code, "error": err_txt}, ensure_ascii=False))
                else:
                    print(f"HTTP {resp.status_code}: {err_txt}", file=sys.stderr)
                return 1
            for line in resp.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    frame = json.loads(line[6:])
                except Exception:
                    continue
                for cand in frame.get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        txt = part.get("text")
                        if not txt:
                            continue
                        if part.get("thought"):
                            thought_chunks.append(txt)
                        else:
                            answer_chunks.append(txt)
                            if not json_output:
                                sys.stdout.write(txt)
                                sys.stdout.flush()
        if json_output:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "answer": "".join(answer_chunks),
                        "thoughts": "".join(thought_chunks),
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print()
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Bridge connection error: {exc}", file=sys.stderr)
        return 1


def _highlight_code_line(code_line: str, lang: str) -> str:
    """Syntax-highlight a single code line in agy CLI One-Dark true-color style."""
    try:
        lexer = get_lexer_by_name(lang, stripnl=False) if lang else TextLexer(stripnl=False)
    except Exception:
        lexer = TextLexer(stripnl=False)
    formatter = TerminalTrueColorFormatter(style="one-dark")
    highlighted = pygments_highlight(code_line, lexer, formatter).rstrip("\r\n")
    return f"\033[38;2;71;85;105m│\033[0m  {highlighted}\033[0m\n"


def _style_inline_markdown(line: str) -> str:
    """Apply clean agy-CLI-style inline Markdown colors (bold, inline code, links, headings, bullets)."""
    RESET = "\033[0m"
    ANS = "\033[38;2;226;232;240m"

    # Headings
    hm = re.match(r"^(#{1,6})\s+(.*)$", line)
    if hm:
        lvl = len(hm.group(1))
        col = "\033[1;38;2;96;165;250m" if lvl <= 2 else "\033[1;38;2;192;132;252m"
        return f"{col}{hm.group(2)}{RESET}"

    # Markdown links [label](url) FIRST (before ANSI escapes introduce '[')
    out = re.sub(
        r"(?<!\x1b)\[([^\]]+)\]\((https?://[^)]+)\)",
        lambda m: f"\033[4;38;2;96;165;250m{m.group(1)}\033[0m\033[38;2;100;116;139m ({m.group(2)})\033[0m{ANS}",
        line,
    )
    # Inline code `...`
    out = re.sub(
        r"`([^`]+)`",
        lambda m: f"\033[38;2;125;211;252;48;2;30;41;59m {m.group(1)} \033[0m{ANS}",
        out,
    )
    # Bold **...**
    out = re.sub(
        r"\*\*([^*]+)\*\*",
        lambda m: f"\033[1;38;2;248;250;252m{m.group(1)}\033[0m{ANS}",
        out,
    )
    # Bullet prefix
    out = re.sub(r"^(\s*)([-*])\s+", r"\1\033[38;2;96;165;250m•\033[0m ", out)
    return f"{ANS}{out}{RESET}"


_INLINE_CELL_TOKEN_RE = re.compile(
    r"\[([^\]]+)\]\((https?://[^)]+)\)"
    r"|`([^`]+)`"
    r"|\*\*([^*]+)\*\*"
    r"|\*([^*]+)\*"
    r"|<br\s*/?>"
)
_TABLE_SEP_CELL_RE = re.compile(r"^\s*:?-{2,}:?\s*$")


def _is_table_candidate_line(line: str) -> bool:
    s = line.strip()
    return bool(s and "|" in s)


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", s)]


def _is_table_separator_line(line: str) -> bool:
    s = line.strip()
    if not s or "|" not in s:
        return False
    has_outer_pipes = s.startswith("|") or s.endswith("|")
    cells = _split_table_row(s)
    if not cells or (not has_outer_pipes and len(cells) < 2):
        return False
    return all(bool(_TABLE_SEP_CELL_RE.match(c)) for c in cells)


def _parse_table_alignments(sep_line: str) -> list[str]:
    aligns: list[str] = []
    for c in _split_table_row(sep_line):
        t = c.strip()
        if t.startswith(":") and t.endswith(":"):
            aligns.append("center")
        elif t.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def _inline_md_to_rich_text(cell: str, *, base_style: str = "#e2e8f0") -> Text:
    """Convert inline Markdown inside a table cell to Rich Text for exact CJK/ANSI wrapping."""
    txt = Text()
    pos = 0
    for m in _INLINE_CELL_TOKEN_RE.finditer(cell):
        if m.start() > pos:
            txt.append(cell[pos : m.start()], style=base_style)
        if m.group(1) is not None and m.group(2) is not None:
            # Clickable OSC 8 link (keeps columns narrow & aligned without dumping raw URLs)
            txt.append(m.group(1), style=f"underline #60a5fa link {m.group(2)}")
        elif m.group(3) is not None:
            txt.append(f" {m.group(3)} ", style="#7dd3fc on #1e293b")
        elif m.group(4) is not None:
            txt.append(m.group(4), style="bold #f8fafc")
        elif m.group(5) is not None:
            txt.append(m.group(5), style=f"italic {base_style}")
        else:
            txt.append("\n")
        pos = m.end()
    if pos < len(cell):
        txt.append(cell[pos:], style=base_style)
    return txt


def _render_markdown_table_ansi(table_lines: list[str], *, width: Optional[int] = None) -> list[str]:
    """Render a GFM Markdown table into width-aware, CJK-aligned true-color ANSI lines via Rich."""
    if len(table_lines) < 2 or not _is_table_separator_line(table_lines[1]):
        return [_style_inline_markdown(ln) for ln in table_lines]

    headers = _split_table_row(table_lines[0])
    aligns = _parse_table_alignments(table_lines[1])
    body_rows = [_split_table_row(ln) for ln in table_lines[2:] if ln.strip()]
    col_count = len(headers) if headers else max([len(aligns)] + [len(r) for r in body_rows], default=0)
    if col_count <= 0:
        return [_style_inline_markdown(ln) for ln in table_lines]

    while len(headers) < col_count:
        headers.append("")
    while len(aligns) < col_count:
        aligns.append("left")

    # Normalize each body row to exactly col_count columns (merge overflow into last column)
    norm_rows: list[list[str]] = []
    for row in body_rows:
        if len(row) > col_count:
            extra = " ".join(c for c in row[col_count - 1 :] if c)
            norm_rows.append(row[: col_count - 1] + [extra])
        else:
            norm_rows.append(row + [""] * (col_count - len(row)))
    body_rows = norm_rows

    term_w = width if width is not None else max(48, shutil.get_terminal_size((100, 24)).columns - 1)
    # Estimate natural column display widths so wide description columns get proportional room
    col_widths = [max(4, cell_len(_inline_md_to_rich_text(headers[i]).plain)) for i in range(col_count)]
    for row in body_rows:
        for i in range(min(col_count, len(row))):
            w = cell_len(_inline_md_to_rich_text(row[i]).plain)
            if w > col_widths[i]:
                col_widths[i] = w
    # Overhead: 1 left border + col_count * (2 padding + 1 right border)
    natural_total = sum(col_widths) + col_count * 3 + 1
    needs_wrap = natural_total > term_w

    tbl = Table(
        box=box.HORIZONTALS,
        border_style="#475569",
        header_style="bold #93c5fd",
        show_lines=True,
        padding=(0, 1),
        expand=needs_wrap,
    )
    for idx in range(col_count):
        # Smooth sub-linear ratio so long text columns get more room without crushing short columns
        ratio = max(1, min(4, int((col_widths[idx] ** 0.5) / 2.2))) if needs_wrap else None
        tbl.add_column(
            _inline_md_to_rich_text(headers[idx], base_style="bold #93c5fd"),
            justify=aligns[idx],  # type: ignore[arg-type]
            overflow="fold",
            ratio=ratio,
        )
    for row in body_rows:
        padded = row[:col_count] + [""] * max(0, col_count - len(row))
        tbl.add_row(*[_inline_md_to_rich_text(cell) for cell in padded])

    buf = io.StringIO()
    temp_console = Console(
        file=buf,
        force_terminal=True,
        color_system="truecolor",
        width=term_w,
        legacy_windows=False,
    )
    temp_console.print(tbl)
    return buf.getvalue().splitlines()


def _typewriter_ansi(text: str) -> None:
    """Emit styled ANSI string smoothly character-by-character without breaking ANSI escape codes."""
    if not text:
        return
    # Tokenize into ANSI escape sequences and visible characters
    tokens = re.findall(r"\033\[[0-9;]*m|.", text, flags=re.DOTALL)
    vis_count = sum(1 for t in tokens if not t.startswith("\033["))
    delay = min(0.008, 0.14 / max(1, vis_count)) if vis_count > 1 else 0.0
    for tok in tokens:
        sys.stdout.write(tok)
        if not tok.startswith("\033["):
            sys.stdout.flush()
            if delay > 0.0005:
                time.sleep(delay)
    sys.stdout.flush()


class _StreamRenderer:
    """Stateful streaming renderer: agy-style dimmed rolling single-line thinking + Markdown + One-Dark code blocks."""

    def __init__(self, *, expand_thoughts: bool = False) -> None:
        self.expand_thoughts = expand_thoughts
        self.in_thought = False
        self.thought_line_start = True
        self.thought_buf = ""
        self.thought_steps: list[str] = []
        self.thought_started_at: Optional[float] = None
        self.thought_elapsed_s: int = 0
        self.in_code = False
        self.code_lang = ""
        self.line_buf = ""
        self.table_buf: list[str] = []
        self.in_table = False

    def record_thought(self, delta: str) -> str:
        """Record incoming thought delta and return the latest deduplicated single-line step preview."""
        if self.thought_started_at is None:
            self.thought_started_at = time.monotonic()
        self.thought_buf += delta
        seen: set[str] = set()
        steps: list[str] = []
        for raw_ln in self.thought_buf.splitlines():
            ln = raw_ln.strip()
            if not ln or re.match(r"^thinking(\s+it\s+through)?\.{0,3}$", ln, re.IGNORECASE):
                continue
            if ln not in seen:
                seen.add(ln)
                steps.append(ln)
        self.thought_steps = steps
        return steps[-1] if steps else ""

    def emit_thought_expanded(self, delta: str) -> None:
        DIM_BAR = "\033[38;2;71;85;105m│ \033[0m"
        DIM_ITALIC = "\033[3;38;2;148;163;184m"
        RESET = "\033[0m"
        GEMINI_STAR = "\033[1;38;2;66;133;244m✦\033[0m"
        if not self.in_thought:
            sys.stdout.write(f"{GEMINI_STAR} \033[1;38;2;148;163;184mThinking\033[0m\n")
            sys.stdout.flush()
            self.in_thought = True
            self.thought_line_start = True
        for ch in delta:
            if self.thought_line_start:
                sys.stdout.write(DIM_BAR + DIM_ITALIC)
                self.thought_line_start = False
            sys.stdout.write(ch)
            sys.stdout.flush()
            if ch == "\n":
                sys.stdout.write(RESET)
                self.thought_line_start = True
            else:
                time.sleep(0.004)
        sys.stdout.write(RESET)
        sys.stdout.flush()

    def finalize_collapsed_thought_summary(self) -> None:
        """Print a single compact dimmed agy-style summary line once thinking finishes."""
        if not self.thought_steps or self.expand_thoughts:
            return
        if self.thought_started_at is not None and self.thought_elapsed_s == 0:
            self.thought_elapsed_s = max(1, int(time.monotonic() - self.thought_started_at))
        n = len(self.thought_steps)
        star = "\033[38;2;96;165;250m✦\033[0m"
        sys.stdout.write(
            f"{star} \033[3;38;2;100;116;139mThought for {self.thought_elapsed_s}s · {n} steps "
            f"(Ctrl+T 查看轨迹 · F2 隐藏/切换)\033[0m\n\n"
        )
        sys.stdout.flush()

    def _finish_thought_if_open(self) -> None:
        if self.in_thought:
            if not self.thought_line_start:
                sys.stdout.write("\033[0m\n")
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.in_thought = False
            self.thought_line_start = True

    def _flush_table_buf(self) -> None:
        if not self.table_buf:
            return
        buffered = self.table_buf
        was_table = self.in_table
        self.table_buf = []
        self.in_table = False
        if was_table and len(buffered) >= 2:
            for rendered in _render_markdown_table_ansi(buffered):
                sys.stdout.write(rendered + "\n")
            sys.stdout.flush()
        else:
            for ln in buffered:
                _typewriter_ansi(_style_inline_markdown(ln) + "\n")

    def _emit_complete_line(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("```"):
            self._flush_table_buf()
            if not self.in_code:
                self.in_code = True
                self.code_lang = stripped[3:].strip()
                label = self.code_lang or "code"
                bar = "─" * max(8, 36 - len(label))
                sys.stdout.write(f"\033[38;2;71;85;105m╭─ \033[38;2;125;211;252m{label}\033[38;2;71;85;105m {bar}\033[0m\n")
                sys.stdout.flush()
            else:
                self.in_code = False
                self.code_lang = ""
                sys.stdout.write("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m\n")
                sys.stdout.flush()
            return

        if self.in_code:
            sys.stdout.write(_highlight_code_line(line, self.code_lang))
            sys.stdout.flush()
            return

        if self.in_table:
            if _is_table_candidate_line(line):
                self.table_buf.append(line)
                return
            self._flush_table_buf()

        if self.table_buf:
            if _is_table_separator_line(line):
                self.table_buf.append(line)
                self.in_table = True
                return
            self._flush_table_buf()

        if _is_table_candidate_line(line):
            self.table_buf.append(line)
            return

        _typewriter_ansi(_style_inline_markdown(line) + "\n")

    def emit_answer(self, delta: str) -> None:
        self._finish_thought_if_open()
        self.line_buf += delta
        while "\n" in self.line_buf:
            line, self.line_buf = self.line_buf.split("\n", 1)
            self._emit_complete_line(line)

    def flush(self) -> None:
        if self.line_buf:
            trailing = self.line_buf
            self.line_buf = ""
            if self.in_code:
                sys.stdout.write(_highlight_code_line(trailing, self.code_lang))
                sys.stdout.write("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m\n")
                self.in_code = False
            else:
                self._emit_complete_line(trailing)
            sys.stdout.flush()
        self._flush_table_buf()
        if self.in_thought:
            self._finish_thought_if_open()


_ANSI_STRIP_RE = re.compile(r"\033\[[0-9;]*m|\033\]8;[^\033\x07]*(?:\033\\|\x07)")


def _visual_rows_for_line(line: str, cols: int) -> int:
    """Calculate exact terminal rows occupied by a single line using Unicode cell width (CJK/Emoji/ANSI-safe)."""
    plain = _ANSI_STRIP_RE.sub("", line)
    if not plain:
        return 1
    w = cell_len(plain)
    return max(1, (w + max(1, cols) - 1) // max(1, cols))


def _render_answer_lines_ansi(answer_md: str) -> list[str]:
    """Convert stored Markdown answer into styled ANSI lines (without trailing newlines)."""
    out: list[str] = []
    in_code = False
    code_lang = ""
    table_buf: list[str] = []
    in_table = False

    def flush_table() -> None:
        nonlocal table_buf, in_table
        if not table_buf:
            return
        if in_table and len(table_buf) >= 2:
            out.extend(_render_markdown_table_ansi(table_buf))
        else:
            for ln in table_buf:
                out.append(_style_inline_markdown(ln))
        table_buf = []
        in_table = False

    for line in answer_md.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_table()
            if not in_code:
                in_code = True
                code_lang = stripped[3:].strip()
                label = code_lang or "code"
                bar = "─" * max(8, 36 - len(label))
                out.append(f"\033[38;2;71;85;105m╭─ \033[38;2;125;211;252m{label}\033[38;2;71;85;105m {bar}\033[0m")
            else:
                in_code = False
                code_lang = ""
                out.append("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m")
            continue
        if in_code:
            out.append(_highlight_code_line(line, code_lang).rstrip("\r\n"))
            continue
        if in_table:
            if _is_table_candidate_line(line):
                table_buf.append(line)
                continue
            flush_table()
        if table_buf:
            if _is_table_separator_line(line):
                table_buf.append(line)
                in_table = True
                continue
            flush_table()
        if _is_table_candidate_line(line):
            table_buf.append(line)
            continue
        out.append(_style_inline_markdown(line))
    flush_table()
    if in_code:
        out.append("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m")
    return out


class _COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", ctypes.c_short),
        ("Top", ctypes.c_short),
        ("Right", ctypes.c_short),
        ("Bottom", ctypes.c_short),
    ]


class _CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", _COORD),
        ("dwCursorPosition", _COORD),
        ("wAttributes", ctypes.c_ushort),
        ("srWindow", _SMALL_RECT),
        ("dwMaximumWindowSize", _COORD),
    ]


def _get_console_cursor_info() -> Optional[Tuple[int, int, int]]:
    """Return exact (cursor_y, window_top, window_bottom) from Win32 Console API, or None."""
    if os.name != "nt":
        return None
    try:
        STD_OUTPUT_HANDLE = -11
        h = ctypes.windll.kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
        csbi = _CONSOLE_SCREEN_BUFFER_INFO()
        if ctypes.windll.kernel32.GetConsoleScreenBufferInfo(h, ctypes.byref(csbi)):
            return (
                int(csbi.dwCursorPosition.Y),
                int(csbi.srWindow.Top),
                int(csbi.srWindow.Bottom),
            )
    except Exception:
        pass
    return None


def toggle_trace_inplace_exact(console: Console, last_turn: Dict[str, Any], turn_history: list[Dict[str, Any]]) -> None:
    """Expand/collapse thinking trajectory IN-PLACE downward from the exact Win32 cursor row of `✦ Thought...`."""
    steps = last_turn.get("steps") or []
    if not steps:
        console.print("[#64748b]当前暂无可展开的思考轨迹。[/]")
        return

    thought_y = last_turn.get("thought_y")
    info = _get_console_cursor_info()
    if thought_y is None or info is None:
        show_trace_overlay(turn_history)
        return

    y_now, win_top, _ = info
    delta_up = y_now - int(thought_y)
    # Only rewrite in-place if `✦ Thought...` is still inside the visible window above current cursor
    if delta_up <= 0 or int(thought_y) < win_top:
        show_trace_overlay(turn_history)
        return

    cols, _ = shutil.get_terminal_size((100, 30))
    new_expanded = not bool(last_turn.get("expanded"))
    elapsed_s = int(last_turn.get("elapsed_s") or 1)
    hint = "Ctrl+T 折叠 · F2 隐藏/切换" if new_expanded else "Ctrl+T 展开 · F2 隐藏/切换"
    star = "\033[38;2;96;165;250m✦\033[0m"

    lines: list[str] = [
        f"{star} \033[3;38;2;100;116;139mThought for {elapsed_s}s · {len(steps)} steps ({hint})\033[0m"
    ]
    if new_expanded:
        for s in steps:
            lines.append(f"\033[38;2;71;85;105m  │ \033[3;38;2;148;163;184m{s}\033[0m")
    lines.append("")
    lines.extend(_render_answer_lines_ansi(str(last_turn.get("answer") or "")))
    lines.append("")
    lines.append("\033[38;2;51;65;85m" + "─" * cols + "\033[0m")

    # Move cursor to the EXACT row of `✦ Thought...`, erase below, and expand DOWNWARD (banner & question untouched!)
    sys.stdout.write(f"\033[{delta_up}A\r\033[J")
    sys.stdout.flush()
    new_info = _get_console_cursor_info()
    if new_info is not None:
        last_turn["thought_y"] = new_info[0]
    last_turn["expanded"] = new_expanded
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()


def _parse_posix_trace_key(
    fd: int,
    *,
    read_fn=os.read,
    select_fn=select.select,
    esc_timeout_s: float = 0.05,
) -> str:
    """Read a single key or ANSI escape sequence from a raw POSIX tty fd.

    Returns one of: 'prev', 'next', 'exit', 'noop'.
    """
    first = read_fn(fd, 1)
    if not first:
        return "exit"
    if first in (b"\x14", b"\r", b"\n", b"q", b"Q", b" "):
        return "exit"
    if first == b"\x1b":
        ready, _, _ = select_fn([fd], [], [], esc_timeout_s)
        if not ready:
            return "exit"  # Standalone Esc
        second = read_fn(fd, 1)
        if second in (b"[", b"O"):
            ready2, _, _ = select_fn([fd], [], [], esc_timeout_s)
            if not ready2:
                return "noop"
            third = read_fn(fd, 1)
            seq = first + second + third
            if seq in (b"\x1b[D", b"\x1b[A", b"\x1bOD", b"\x1bOA"):
                return "prev"
            if seq in (b"\x1b[C", b"\x1b[B", b"\x1bOC", b"\x1bOB"):
                return "next"
        return "noop"
    return "noop"


def show_trace_overlay(turn_history: list[Dict[str, Any]], start_idx: Optional[int] = None) -> None:
    """Interactive multi-turn Thinking Trajectory viewer in VT100 Alt-Screen:
    zero banner overwrite, zero scrollback duplication, zero viewport jump.
    Use Left/Right arrows to switch between Turn #1, #2, ..., and Esc/Ctrl+T/q to return.
    """
    valid = [t for t in turn_history if t.get("steps")]
    if not valid:
        return
    pos = (len(valid) - 1) if start_idx is None else max(0, min(len(valid) - 1, start_idx))

    posix_fd: Optional[int] = None
    posix_old_attrs: Any = None
    if os.name != "nt":
        import termios
        import tty

        try:
            posix_fd = sys.stdin.fileno()
            posix_old_attrs = termios.tcgetattr(posix_fd)
            tty.setraw(posix_fd)
        except Exception:
            posix_fd = None
            posix_old_attrs = None

    sys.stdout.write("\033[?1049h")
    sys.stdout.flush()
    try:
        while True:
            turn = valid[pos]
            steps = turn.get("steps") or []
            elapsed_s = int(turn.get("elapsed_s") or 1)
            prompt = str(turn.get("prompt") or "")
            turn_no = int(turn.get("turn_no") or (pos + 1))

            sys.stdout.write("\033[H\033[2J")
            nav_hint = f"  [←/→ 切换轮次 {pos + 1}/{len(valid)}]" if len(valid) > 1 else ""
            sys.stdout.write(
                f"\033[1;38;2;66;133;244m✦\033[0m \033[1;38;2;226;232;240mThinking Trajectory · 第 {turn_no} 轮\033[0m "
                f"\033[38;2;148;163;184m({elapsed_s}s · {len(steps)} steps){nav_hint}\033[0m\r\n"
            )
            if prompt:
                sys.stdout.write(f"\033[38;2;96;165;250m❯ \033[38;2;226;232;240m{prompt}\033[0m\r\n")
            sys.stdout.write("\033[38;2;51;65;85m" + "─" * 64 + "\033[0m\r\n\r\n")
            for idx, s in enumerate(steps, start=1):
                sys.stdout.write(f"\033[38;2;71;85;105m  {idx:>2}. │ \033[3;38;2;203;213;225m{s}\033[0m\r\n")
            sys.stdout.write(
                "\r\n\033[38;2;100;116;139m←/→ 切换其他问题的思考轨迹  ·  按 Ctrl+T / Esc / Enter / q 返回原视角...\033[0m"
            )
            sys.stdout.flush()

            if os.name == "nt":
                import msvcrt
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):
                    ext_ch = msvcrt.getwch()
                    if ext_ch in ("K", "H"):  # Left / Up
                        pos = (pos - 1) % len(valid)
                        continue
                    if ext_ch in ("M", "P"):  # Right / Down
                        pos = (pos + 1) % len(valid)
                        continue
                    continue
                if ch in ("\x14", "\x1b", "\r", "\n", "q", "Q", " "):
                    break
            else:
                if posix_fd is None:
                    break
                action = _parse_posix_trace_key(posix_fd)
                if action == "prev":
                    pos = (pos - 1) % len(valid)
                    continue
                if action == "next":
                    pos = (pos + 1) % len(valid)
                    continue
                if action == "exit":
                    break
    except Exception:
        pass
    finally:
        if posix_fd is not None and posix_old_attrs is not None:
            try:
                import termios
                termios.tcsetattr(posix_fd, termios.TCSADRAIN, posix_old_attrs)
            except Exception:
                pass
        sys.stdout.write("\033[?1049l")
        sys.stdout.flush()


def print_full_trace(console: Console, steps: list[str], elapsed_s: int) -> None:
    """Expand and display the complete thinking trajectory of the latest turn."""
    if not steps:
        console.print("[#64748b]当前会话暂无可展开的思考轨迹。[/]")
        return
    star = Text("✦ ", style="bold #4285f4")
    hdr = Text.assemble(star, (f"Thinking Trajectory ({elapsed_s}s · {len(steps)} steps)", "bold #94a3b8"))
    console.print()
    console.print(hdr)
    for step in steps:
        console.print(Text.assemble(("│ ", "#475569"), (step, "italic #94a3b8")))
    console.print()


def _truncate_for_cols(text: str, max_cols: int) -> str:
    """Truncate text cleanly by Unicode terminal cell width (CJK/Emoji-safe) so rolling line never wraps."""
    if max_cols <= 1:
        return "…" if text else ""
    if cell_len(text) <= max_cols:
        return text
    width = 0
    out = []
    for ch in text:
        cw = get_character_cell_size(ch)
        if width + cw > max_cols - 1:
            out.append("…")
            break
        out.append(ch)
        width += cw
    return "".join(out)


def _render_ansi_status_bar(st: Optional[Dict[str, Any]], *, busy: bool = True) -> str:
    """Render a single-row ANSI dark-navy bottom status bar to keep pinned while streaming."""
    BG = "\033[48;2;11;17;32m"
    RESET = "\033[0m"
    if not st or not st.get("ok"):
        return f"{BG}\033[1;38;2;239;68;68m ● 网页桥离线\033[0m{BG}\033[K{RESET}"

    ext = st.get("extension") or {}
    connected = bool(st.get("extension_connected"))
    sess = st.get("session") or {}
    off = (st.get("usage") or {}).get("official") or {}

    parts: list[str] = []
    if not connected:
        parts.append("\033[1;38;2;239;68;68m● 扩展未连")
    elif busy or sess.get("busy"):
        parts.append("\033[1;38;2;234;179;8m● 生成中")
    else:
        parts.append("\033[1;38;2;34;197;94m● 网页桥")

    cur_pct = off.get("currentPct")
    wk_pct = off.get("weeklyPct")
    if isinstance(cur_pct, (int, float)):
        cur_rem = max(0, int(100 - cur_pct))
        q = f"\033[0m{BG}\033[38;2;34;197;94m网页余 \033[1m{cur_rem}%"
        if isinstance(wk_pct, (int, float)):
            wk_rem = max(0, int(100 - wk_pct))
            q += f"\033[0m{BG}\033[38;2;100;116;139m · \033[38;2;34;197;94m周余 {wk_rem}%"
        parts.append(q)
    else:
        parts.append(f"\033[0m{BG}\033[38;2;148;163;184m网页余 待同步(/usage)")

    turns = int(sess.get("turn_count") or 0)
    est_tok = int(sess.get("est_total_tokens") or 0)
    hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
    ctx_pct = min(100, round(est_tok / hard_tok * 100))
    parts.append(f"\033[0m{BG}\033[38;2;96;165;250m上下文 {turns}轮/{ctx_pct}%")

    model = ext.get("active_model") or "Web"
    think = f"·{ext['thinking_level']}" if ext.get("thinking_level") else ""
    default_mode = str(((st or {}).get("config") or {}).get("gemini_mode") or "task").title()
    mode = ext.get("chat_mode") or default_mode
    parts.append(f"\033[0m{BG}\033[1;38;2;192;132;252m{model}{think}\033[0m{BG}\033[38;2;100;116;139m · \033[38;2;226;232;240m{mode}")

    sep = f"\033[0m{BG}\033[38;2;71;85;105m │ "
    return f"{BG} " + sep.join(parts) + f"\033[0m{BG}\033[38;2;100;116;139m  (/help)\033[K{RESET}"


def stream_rich(
    console: Console,
    client: httpx.Client,
    base_url: str,
    token: str,
    prompt: str,
    *,
    trace_mode: str = "collapsed",
    last_trace_store: Optional[Dict[str, Any]] = None,
    state_cache: Optional[Dict[str, Any]] = None,
) -> int:
    """True zero-flicker streaming with Gemini ✦ rolling single-line thinking (agy style), pinned bottom bar, and One-Dark code highlighting."""
    url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}

    expand_thoughts = trace_mode == "expanded"
    hide_thoughts = trace_mode == "hidden"
    renderer = _StreamRenderer(expand_thoughts=expand_thoughts)
    answer_chunks: list[str] = []
    has_answer = False
    has_output = False
    spinner_lock = threading.Lock()
    spinner_stop = threading.Event()
    spinner_active = True
    started_at = time.monotonic()
    rolling_step = ""

    def _pin_status_bar(busy: bool = True) -> None:
        _, rows = shutil.get_terminal_size((100, 30))
        if rows < 6:
            return
        st = (state_cache or {}).get("data")
        bar = _render_ansi_status_bar(st, busy=busy)
        # Save cursor -> set scroll region above last row -> draw pinned bar on last row -> restore cursor
        sys.stdout.write(f"\0337\033[1;{rows - 1}r\033[{rows};1H{bar}\0338")
        sys.stdout.flush()

    def _unpin_status_bar() -> None:
        sys.stdout.write("\0337\033[r\0338")
        sys.stdout.flush()

    spinner_lines = 1

    def _spin_loop() -> None:
        nonlocal spinner_lines
        stars = [
            "\033[1;38;2;66;133;244m✦\033[0m",   # Gemini Blue
            "\033[1;38;2;155;114;203m✧\033[0m",  # Gemini Purple
            "\033[1;38;2;217;101;112m✦\033[0m",  # Gemini Coral
            "\033[1;38;2;56;189;248m✧\033[0m",   # Gemini Cyan
        ]
        idx = 0
        while not spinner_stop.is_set():
            elapsed = int(time.monotonic() - started_at)
            cols, rows = shutil.get_terminal_size((100, 30))
            with spinner_lock:
                if spinner_active:
                    prefix = f"Thinking ({elapsed}s)" if elapsed >= 1 else "Thinking..."
                    header = f"{stars[idx % len(stars)]} \033[3;38;2;100;116;139m{prefix}\033[0m"
                    if rolling_step:
                        avail = max(16, cols - 6)
                        preview = _truncate_for_cols(rolling_step, avail)
                        sub = f"\033[38;2;71;85;105m  │ \033[3;38;2;100;116;139m{preview}\033[0m"
                        if spinner_lines == 2:
                            sys.stdout.write(f"\033[1A\r\033[2K{header}\n\r\033[2K{sub}")
                        else:
                            sys.stdout.write(f"\r\033[2K{header}\n\r\033[2K{sub}")
                            spinner_lines = 2
                    else:
                        if spinner_lines == 2:
                            sys.stdout.write(f"\r\033[2K\033[1A\r\033[2K{header}")
                            spinner_lines = 1
                        else:
                            sys.stdout.write(f"\r\033[2K{header}")
                    if idx % 10 == 0 and rows >= 6:
                        bar = _render_ansi_status_bar((state_cache or {}).get("data"), busy=True)
                        sys.stdout.write(f"\0337\033[{rows};1H{bar}\0338")
                    sys.stdout.flush()
            idx += 1
            spinner_stop.wait(0.16)

    spin_thread = threading.Thread(target=_spin_loop, daemon=True)

    def clear_spinner() -> None:
        nonlocal spinner_active, spinner_lines
        spinner_stop.set()
        with spinner_lock:
            if spinner_active:
                if spinner_lines == 2:
                    sys.stdout.write("\r\033[2K\033[1A\r\033[2K")
                else:
                    sys.stdout.write("\r\033[2K")
                sys.stdout.flush()
                spinner_active = False
                spinner_lines = 1

    try:
        _pin_status_bar(busy=True)
        spin_thread.start()

        with client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
            if resp.status_code != 200:
                clear_spinner()
                err_body = resp.read().decode("utf-8", errors="replace")
                console.print(f"[bold #ef4444]HTTP {resp.status_code}:[/] {err_body}")
                return 1

            buf = ""
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            for chunk_bytes in resp.iter_bytes(chunk_size=128):
                if not chunk_bytes:
                    continue
                buf += decoder.decode(chunk_bytes, final=False)
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip()
                    if not line or not line.startswith("data: "):
                        continue
                    try:
                        frame = json.loads(line[6:])
                    except Exception:
                        continue
                    for cand in frame.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            txt = part.get("text")
                            if not txt:
                                continue
                            has_output = True
                            if part.get("thought"):
                                latest = renderer.record_thought(txt)
                                if hide_thoughts:
                                    continue
                                if expand_thoughts:
                                    clear_spinner()
                                    renderer.emit_thought_expanded(txt)
                                else:
                                    with spinner_lock:
                                        if latest:
                                            rolling_step = latest
                            else:
                                if not has_answer:
                                    clear_spinner()
                                    if not hide_thoughts:
                                        cinfo = _get_console_cursor_info()
                                        if last_trace_store is not None and cinfo is not None:
                                            last_trace_store["thought_y"] = cinfo[0]
                                        renderer.finalize_collapsed_thought_summary()
                                    has_answer = True
                                answer_chunks.append(txt)
                                renderer.emit_answer(txt)
            buf += decoder.decode(b"", final=True)

        clear_spinner()
        if not has_answer and renderer.thought_steps and not expand_thoughts and not hide_thoughts:
            cinfo = _get_console_cursor_info()
            if last_trace_store is not None and cinfo is not None:
                last_trace_store["thought_y"] = cinfo[0]
            renderer.finalize_collapsed_thought_summary()
        renderer.flush()
        if last_trace_store is not None:
            elapsed_t = renderer.thought_elapsed_s or max(1, int(time.monotonic() - started_at))
            ans_md = "".join(answer_chunks)
            last_trace_store["prompt"] = prompt
            last_trace_store["answer"] = ans_md
            last_trace_store["expanded"] = expand_thoughts
            if renderer.thought_steps:
                last_trace_store["steps"] = list(renderer.thought_steps)
                last_trace_store["elapsed_s"] = elapsed_t
                cols, _ = shutil.get_terminal_size((100, 30))
                if hide_thoughts:
                    last_trace_store["block_rows"] = 0
                else:
                    # Exact visual rows from `✦ Thought...` through answer + trailing blank + next Rule line
                    hint = "Ctrl+T 展开 · F2 隐藏/切换"
                    hdr_line = f"✦ Thought for {elapsed_t}s · {len(renderer.thought_steps)} steps ({hint})"
                    blk: list[str] = [hdr_line]
                    if expand_thoughts:
                        for s in renderer.thought_steps:
                            blk.append(f"  │ {s}")
                    blk.append("")
                    blk.extend(_render_answer_lines_ansi(ans_md))
                    blk.append("")
                    blk.append("─" * cols)
                    last_trace_store["block_rows"] = sum(_visual_rows_for_line(ln, cols) for ln in blk)
            else:
                last_trace_store["steps"] = []
                last_trace_store["elapsed_s"] = 0
                last_trace_store["block_rows"] = 0
        if not has_output:
            console.print("[#64748b](empty response)[/]")
        return 0
    except KeyboardInterrupt:
        clear_spinner()
        renderer.flush()
        try:
            client.post(f"{base_url}/api/turn/stop", timeout=3.0)
        except Exception:
            pass
        console.print("\n[#eab308][已强行打断本轮生成][/]")
        return 130
    except Exception as exc:
        clear_spinner()
        renderer.flush()
        console.print(f"\n[bold #ef4444]Bridge connection error:[/] {exc}")
        return 1
    finally:
        _unpin_status_bar()


_SHUTDOWN_DONE = False
_CTRL_HANDLER_REF = None


def shutdown_all_processes() -> None:
    """Stop bridge daemon and dedicated Gemini browser processes when CLI exits or window closes."""
    global _SHUTDOWN_DONE
    if _SHUTDOWN_DONE:
        return
    _SHUTDOWN_DONE = True
    if sys.platform == "darwin":
        stop_script = PROJECT_ROOT / "scripts" / "mac" / "stop-all.sh"
        if not stop_script.exists():
            return
        try:
            subprocess.run(
                ["bash", str(stop_script)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
            )
        except Exception:
            pass
        return

    if sys.platform.startswith("linux"):
        stop_script = PROJECT_ROOT / "scripts" / "linux" / "stop-all.sh"
        if not stop_script.exists():
            return
        try:
            subprocess.run(
                ["bash", str(stop_script)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
            )
        except Exception:
            pass
        return

    stop_script = PROJECT_ROOT / "scripts" / "Stop-All.ps1"
    if not stop_script.exists():
        return
    try:
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": 6,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(stop_script)],
            **kwargs,
        )
    except Exception:
        pass


def install_close_hook() -> None:
    """Ensure closing the terminal window (Win32 close event or POSIX SIGHUP/SIGTERM) stops background processes."""
    global _CTRL_HANDLER_REF
    atexit.register(shutdown_all_processes)
    if os.name == "nt":
        try:
            HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

            def _handler(ctrl_type: int) -> bool:
                # 2=CTRL_CLOSE_EVENT, 5=CTRL_LOGOFF_EVENT, 6=CTRL_SHUTDOWN_EVENT
                if ctrl_type in (2, 5, 6):
                    shutdown_all_processes()
                    return False
                return False

            _CTRL_HANDLER_REF = HandlerRoutine(_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_CTRL_HANDLER_REF, True)
        except Exception:
            pass
        return

    def _posix_signal_handler(signum: int, _frame: Any) -> None:
        shutdown_all_processes()
        raise SystemExit(0)

    for sig_name in ("SIGHUP", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _posix_signal_handler)
            except Exception:
                pass


# Backward-compatible alias
install_windows_close_hook = install_close_hook


def launch_companion_ui(console: Console, base_url: Optional[str] = None) -> None:
    resolved_url = base_url or load_connection()[0]
    if sys.platform == "darwin":
        script = PROJECT_ROOT / "scripts" / "mac" / "open-companion.sh"
        try:
            if script.exists():
                subprocess.Popen(
                    ["bash", str(script)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                subprocess.Popen(
                    ["open", resolved_url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            console.print(f"[#22c55e]已唤起伴生小窗 ({resolved_url})[/]")
        except Exception as exc:
            console.print(f"[bold #ef4444]唤起伴生小窗失败:[/] {exc}")
        return

    if sys.platform.startswith("linux"):
        script = PROJECT_ROOT / "scripts" / "linux" / "open-companion.sh"
        try:
            if script.exists():
                subprocess.Popen(
                    ["bash", str(script)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                subprocess.Popen(
                    ["xdg-open", resolved_url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            console.print(f"[#22c55e]已唤起伴生小窗 ({resolved_url})[/]")
        except Exception as exc:
            console.print(f"[bold #ef4444]唤起伴生小窗失败:[/] {exc}\n[#94a3b8]手动打开 {resolved_url}[/]")
        return

    if os.name != "nt":
        try:
            subprocess.Popen(
                ["xdg-open", resolved_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            console.print(f"[#22c55e]已唤起伴生小窗 ({resolved_url})[/]")
        except Exception as exc:
            console.print(f"[bold #ef4444]唤起伴生小窗失败:[/] {exc}\n[#94a3b8]手动打开 {resolved_url}[/]")
        return

    script = PROJECT_ROOT / "scripts" / "Open-Companion.ps1"
    if not script.exists():
        console.print("[bold #ef4444]找不到 Open-Companion.ps1[/]")
        return
    try:
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            **kwargs,
        )
        console.print(f"[#22c55e]已唤起伴生小窗 ({resolved_url})[/]")
    except Exception as exc:
        console.print(f"[bold #ef4444]唤起伴生小窗失败:[/] {exc}")


def toggle_browser_window(console: Console, client: httpx.Client, base_url: str, action: str = "toggle") -> None:
    try:
        r = client.post(f"{base_url}/api/browser/visibility", json={"action": action}, timeout=12.0)
        data = r.json() if r.status_code == 200 else {}
        if data.get("ok"):
            if data.get("hidden") is True:
                console.print("[#94a3b8]已将 Gemini 网页窗口隐藏到后台[/]")
            else:
                console.print("[#60a5fa]已将后台 Gemini 网页窗口显示到桌面[/]")
        else:
            err = str(data.get("error") or "").strip()
            if err:
                console.print(f"[#eab308]{err}[/]")
            else:
                console.print("[#eab308]未找到可切换的专用 Gemini 浏览器窗口[/]")
    except Exception as exc:
        console.print(f"[bold #ef4444]切换网页窗口失败:[/] {exc}")


def _is_shift_pressed_win32() -> bool:
    """Return True if Shift is currently held on Windows (enables Shift+Enter newline in terminals)."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x10) & 0x8000)
    except Exception:
        return False


def run_tui(client: httpx.Client, base_url: str, token: str) -> int:
    install_windows_close_hook()
    console = Console()
    sys.stdout.write("\033[3J\033[2J\033[H")
    sys.stdout.flush()
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)

    state_cache: Dict[str, Any] = {"data": fetch_state(client, base_url), "ts": time.monotonic()}
    last_trace: Dict[str, Any] = {"steps": [], "elapsed_s": 0}
    turn_history: list[Dict[str, Any]] = []
    trace_mode = "collapsed"  # collapsed (agy rolling) | expanded | hidden
    print_banner(console, base_url, state_cache["data"])
    _cfg = (state_cache["data"] or {}).get("config") if isinstance(state_cache["data"], dict) else None
    start_background_update_check(PROJECT_ROOT, current_version=CLI_VERSION, config=_cfg)

    pt_style = PTStyle.from_dict(
        {
            "prompt": "bold #60a5fa",
            "bottom-toolbar": "noreverse bg:#0b1120 #94a3b8",
            "bottom-toolbar.text": "noreverse bg:#0b1120 #94a3b8",
            "completion-menu.completion": "noreverse bg:#1e293b #e2e8f0",
            "completion-menu.completion.current": "noreverse bg:#2563eb #ffffff bold",
            "completion-menu.meta.completion": "noreverse bg:#162032 #94a3b8",
            "completion-menu.meta.completion.current": "noreverse bg:#1d4ed8 #e2e8f0",
        }
    )

    kb = KeyBindings()

    @kb.add("enter")
    def _accept(event) -> None:
        buf = event.current_buffer
        if _is_shift_pressed_win32():
            buf.insert_text("\n")
            return
        if buf.complete_state:
            comp = buf.complete_state.current_completion
            if comp is not None:
                buf.apply_completion(comp)
                return
            # If user typed a partial slash command like "/usa" and hit Enter directly,
            # auto-complete when there is a single unambiguous match (e.g. "/usage")!
            if buf.text.strip().startswith("/") and len(buf.complete_state.completions) == 1:
                buf.apply_completion(buf.complete_state.completions[0])
                buf.validate_and_handle()
                return
        buf.validate_and_handle()

    @kb.add("escape", "enter")
    @kb.add("c-j")
    @kb.add("escape", "[", "1", "3", ";", "2", "u")  # CSI-u Shift+Enter (modern terminals)
    def _newline(event) -> None:
        event.current_buffer.insert_text("\n")

    @kb.add("c-t", eager=True)
    def _open_trace_overlay(event) -> None:
        if not any(t.get("steps") for t in turn_history):
            run_in_terminal(lambda: console.print("[#64748b]当前暂无可查看的思考轨迹。[/]"))
            return
        run_in_terminal(lambda: show_trace_overlay(turn_history))

    @kb.add("f2", eager=True)
    @kb.add("c-o", eager=True)
    @kb.add("escape", "t", eager=True)
    def _cycle_trace_mode(event) -> None:
        nonlocal trace_mode
        order = ["collapsed", "hidden", "expanded"]
        trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
        labels = {
            "collapsed": "[#94a3b8]思考轨迹模式：agy 单行折叠滚动 (F2 切换)[/]",
            "hidden": "[#94a3b8]思考轨迹模式：已隐藏，仅输出正文 (F2 切换)[/]",
            "expanded": "[#60a5fa]思考轨迹模式：默认全部展开 (F2 切换)[/]",
        }
        msg = labels[trace_mode]
        run_in_terminal(lambda: console.print(msg))

    reserved_cmds = tuple(c.split(" ", 1)[0] for c, _ in SLASH_COMMANDS)
    feature_router = FeatureRouter(
        project_root=PROJECT_ROOT,
        cwd=Path.cwd(),
        reserved_commands=reserved_cmds,
    )

    def _send_turn(prompt_text: str) -> Tuple[int, str]:
        prepared = feature_router.preprocess_prompt(prompt_text, console)
        console.print()
        rc = stream_rich(
            console,
            client,
            base_url,
            token,
            prepared,
            trace_mode=trace_mode,
            last_trace_store=last_trace,
            state_cache=state_cache,
        )
        if last_trace.get("steps"):
            turn_history.append(
                {
                    "turn_no": len(turn_history) + 1,
                    "prompt": last_trace.get("prompt") or prepared,
                    "steps": list(last_trace["steps"]),
                    "elapsed_s": int(last_trace.get("elapsed_s") or 1),
                }
            )
        console.print()
        state_cache["ts"] = 0.0
        return rc, str(last_trace.get("answer") or "")

    session: PromptSession[str] = PromptSession(
        history=FileHistory(str(HISTORY_PATH)),
        completer=SlashCompleter(extra_provider=feature_router.extra_slash_entries),
        complete_while_typing=True,
        reserve_space_for_menu=10,
        style=pt_style,
        key_bindings=kb,
        bottom_toolbar=lambda: build_bottom_toolbar(state_cache, client, base_url),
        refresh_interval=2.0,
    )

    while True:
        console.print(Rule(style="#334155"))
        try:
            user_in = session.prompt([("class:prompt", "❯ ")]).strip()
        except KeyboardInterrupt:
            continue
        except EOFError:
            console.print("[#64748b]Bye![/]")
            return 0

        if not user_in:
            continue
        low = user_in.lower()
        if low in {"/exit", "/quit", "exit", "quit"}:
            console.print("[#64748b]正在关闭桥接与后台浏览器进程...[/]")
            shutdown_all_processes()
            return 0
        if low in {"/ui", "/panel", "/companion"}:
            launch_companion_ui(console)
            continue
        if low == "/trace" or low.startswith("/trace "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            if arg == "cycle":
                order = ["collapsed", "hidden", "expanded"]
                trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
                labels = {
                    "collapsed": "[#94a3b8]思考轨迹模式：agy 单行折叠滚动 (Ctrl+O 切换)[/]",
                    "hidden": "[#94a3b8]思考轨迹模式：已隐藏，仅输出正文 (Ctrl+O 切换)[/]",
                    "expanded": "[#60a5fa]思考轨迹模式：默认全部展开 (Ctrl+O 切换)[/]",
                }
                console.print(labels[trace_mode])
            elif arg == "on":
                trace_mode = "expanded"
                console.print("[#60a5fa]思考轨迹已切换为：默认全部展开[/]")
            elif arg in {"off", "collapse", "collapsed"}:
                trace_mode = "collapsed"
                console.print("[#94a3b8]思考轨迹已切换为：agy 折叠单行滚动（按 Ctrl+T 或 /trace 展开）[/]")
            elif arg in {"hide", "none", "mute"}:
                trace_mode = "hidden"
                console.print("[#94a3b8]已关闭思考轨迹显示（仅输出正文；随时可按 Ctrl+O 或 /trace off 恢复）[/]")
            else:
                print_full_trace(console, last_trace["steps"], last_trace["elapsed_s"])
            continue
        if low in {"/browser", "/webwindow"} or low.startswith("/browser "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
            if arg not in {"show", "hide", "toggle"}:
                arg = "toggle"
            toggle_browser_window(console, client, base_url, arg)
            continue
        if low in {"/help", "help", "?"}:
            print_help(console)
            continue
        if low == "/clear":
            console.clear()
            state_cache["data"] = fetch_state(client, base_url)
            state_cache["ts"] = time.monotonic()
            print_banner(console, base_url, state_cache["data"])
            continue

        handled, expanded_prompt = feature_router.handle_command(
            user_in=user_in,
            console=console,
            client=client,
            base_url=base_url,
            send_turn=_send_turn,
            fetch_state=lambda: fetch_state(client, base_url),
        )
        if handled:
            if expanded_prompt:
                _send_turn(expanded_prompt)
            continue

        _send_turn(user_in)


def _resolve_non_interactive_prompt(prompt_arg: Optional[str], stdin_is_tty: bool, stdin_text: str) -> Optional[str]:
    """Combine -p argument and piped stdin cleanly for script/harness invocation."""
    piped = stdin_text.strip() if not stdin_is_tty else ""
    if prompt_arg is None:
        return piped if piped else None
    if prompt_arg == "-":
        return piped
    if piped:
        return f"{prompt_arg}\n\n---\n[Piped Stdin]\n{piped}"
    return prompt_arg


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Open-Source TUI CLI for Gemini Web Local Bridge")
    parser.add_argument(
        "-p",
        "--print",
        dest="prompt",
        nargs="?",
        const="-",
        default=None,
        help="Run a single prompt non-interactively (supports piped stdin, e.g. echo hi | cli.py -p)",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit structured JSON output in non-interactive -p mode",
    )
    args = parser.parse_args()

    base_url, token = load_connection()
    if not token:
        print(f"Missing bridge_token in {SECRETS_PATH}. Start the bridge first.", file=sys.stderr)
        return 1

    stdin_is_tty = sys.stdin.isatty()
    stdin_text = "" if stdin_is_tty else sys.stdin.read()
    non_interactive_prompt = _resolve_non_interactive_prompt(args.prompt, stdin_is_tty, stdin_text)

    with httpx.Client(trust_env=False) as client:
        if non_interactive_prompt is not None:
            return stream_plain(client, base_url, token, non_interactive_prompt, json_output=args.json_output)
        return run_tui(client, base_url, token)


if __name__ == "__main__":
    raise SystemExit(main())
