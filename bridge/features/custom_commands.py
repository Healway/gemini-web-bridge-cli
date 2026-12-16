"""User-defined custom slash commands loaded from Markdown files.

Search order (higher priority overrides lower):
  1. <cwd>/.gemini-bridge/commands/*.md
  2. <project_root>/commands/*.md

Each `<name>.md` becomes `/<name>` in the CLI autocomplete menu.
Use `$ARGUMENTS` inside the template to inject user arguments; if omitted and
arguments are provided, they are appended cleanly.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

from bridge.i18n import t


@dataclass
class CustomCommand:
    name: str
    description: str
    template: str
    source_path: Path

    @property
    def slash(self) -> str:
        return f"/{self.name}"

    def render(self, arguments: str = "") -> str:
        args = arguments.strip()
        if "$ARGUMENTS" in self.template:
            return self.template.replace("$ARGUMENTS", args).strip()
        if args:
            return f"{self.template.strip()}\n\n{args}"
        return self.template.strip()


def _parse_command_file(path: Path) -> CustomCommand:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    lines = raw.splitlines()
    desc = t("feat.custom_cmd.default_desc", name=path.name)
    body_lines = lines

    # Support optional lightweight YAML frontmatter (`description: ...`)
    if len(lines) >= 3 and lines[0].strip() == "---":
        end_idx = -1
        for i in range(1, min(len(lines), 20)):
            if lines[i].strip() == "---":
                end_idx = i
                break
        if end_idx != -1:
            for fm_line in lines[1:end_idx]:
                if fm_line.lower().startswith("description:"):
                    cand = fm_line.split(":", 1)[1].strip().strip('"').strip("'")
                    if cand:
                        desc = cand
            body_lines = lines[end_idx + 1 :]
    elif lines and lines[0].lstrip().startswith("#"):
        cand = lines[0].lstrip("#").strip()
        if cand:
            desc = cand

    template = "\n".join(body_lines).strip() or raw
    cmd_name = path.stem.strip().lower().replace(" ", "-")
    return CustomCommand(name=cmd_name, description=desc, template=template, source_path=path)


def discover_custom_commands(
    cwd: Path,
    project_root: Path,
    reserved: Tuple[str, ...] = (),
) -> Dict[str, CustomCommand]:
    """Discover custom slash commands from project_root/commands and cwd/.gemini-bridge/commands."""
    reserved_set = {r.lstrip("/").lower() for r in reserved}
    search_dirs: List[Path] = [
        project_root / "commands",
        cwd / ".gemini-bridge" / "commands",
    ]
    found: Dict[str, CustomCommand] = {}
    for folder in search_dirs:
        if not folder.exists() or not folder.is_dir():
            continue
        for md in sorted(folder.glob("*.md")):
            try:
                cmd = _parse_command_file(md)
            except Exception:
                continue
            if not cmd.name or cmd.name in reserved_set:
                continue
            found[cmd.slash] = cmd
    return found
