"""Project-level persistent memory loader (GEMINI.md / AGENTS.md) and /init generator."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from bridge.i18n import t

MEMORY_FILENAMES: Tuple[str, ...] = ("GEMINI.md", "AGENTS.md")
DEFAULT_MAX_MEMORY_BYTES = 16_000


@dataclass
class ProjectMemory:
    path: Path
    content: str
    truncated: bool = False


def find_project_memory(cwd: Path) -> Optional[Path]:
    """Find GEMINI.md or AGENTS.md in the current working directory."""
    for name in MEMORY_FILENAMES:
        p = cwd / name
        if p.exists() and p.is_file():
            return p
    return None


def load_project_memory(cwd: Path, max_bytes: int = DEFAULT_MAX_MEMORY_BYTES) -> Optional[ProjectMemory]:
    """Load project memory file content safely with a byte cap."""
    p = find_project_memory(cwd)
    if p is None:
        return None
    try:
        raw = p.read_bytes()
    except Exception:
        return None
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace").strip()
    if not text:
        return None
    return ProjectMemory(path=p, content=text, truncated=truncated)


def wrap_prompt_with_memory(prompt: str, memory: ProjectMemory) -> str:
    """Prepend project memory block cleanly on the first turn of a session."""
    note = "\n... [truncated]" if memory.truncated else ""
    return (
        f"[Project Memory loaded from `{memory.path.name}` — follow these project rules]\n"
        f"{memory.content}{note}\n"
        f"---\n"
        f"{prompt}"
    )


def _detect_stack(cwd: Path) -> List[str]:
    hints: List[str] = []
    checks = [
        ("pyproject.toml", "Python (pyproject.toml)"),
        ("requirements.txt", "Python (requirements.txt)"),
        ("package.json", "Node.js / JavaScript"),
        ("Cargo.toml", "Rust"),
        ("go.mod", "Go"),
        ("CMakeLists.txt", "C/C++ (CMake)"),
    ]
    for fname, label in checks:
        if (cwd / fname).exists():
            hints.append(label)
    return hints or ["General / Mixed"]


def _detect_git_branch(cwd: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return "n/a"


def init_project_memory(cwd: Path, force: bool = False) -> Tuple[bool, Path, str]:
    """Generate a starter GEMINI.md in cwd based on lightweight workspace inspection."""
    target = cwd / "GEMINI.md"
    if target.exists() and not force:
        return False, target, t("feat.memory.exists", name=target.name)

    skip = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
    entries: List[str] = []
    try:
        for item in sorted(cwd.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if item.name in skip:
                continue
            suffix = "/" if item.is_dir() else ""
            entries.append(f"- `{item.name}{suffix}`")
            if len(entries) >= 20:
                break
    except Exception:
        pass

    stack = ", ".join(_detect_stack(cwd))
    branch = _detect_git_branch(cwd)
    test_hint = "pytest" if (cwd / "tests").exists() or (cwd / "pytest.ini").exists() else "(add test command)"

    content = (
        f"# Project Memory — {cwd.name}\n\n"
        f"## Overview\n"
        f"- **Tech Stack**: {stack}\n"
        f"- **Git Branch**: `{branch}`\n"
        f"- **Test Command**: `{test_hint}`\n\n"
        f"## Key Workspace Layout\n"
        + ("\n".join(entries) if entries else "- (empty directory)")
        + "\n\n## Coding & Safety Guidelines\n"
        "- Keep changes minimal, modular, and verified with tests before declaring done.\n"
        "- Do not commit secrets, tokens, or local user profile directories.\n"
        "- Update documentation when adding user-facing commands or flags.\n"
    )
    target.write_text(content, encoding="utf-8")
    return True, target, t("feat.memory.generated", path=target)
