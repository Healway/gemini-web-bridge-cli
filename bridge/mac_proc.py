"""macOS-only process identity and isolated browser matching helpers.

Used by scripts/mac/*.sh and bridge/server.py (darwin branch) to guarantee:
  1. Never kill an unrelated Python process on stale PID reuse or port conflict.
  2. Never touch normal Chrome/Edge windows or other project clones/profiles.
  3. Handle paths with spaces and exact Profile directory boundaries cleanly.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

_USER_DATA_DIR_RE = re.compile(r"--user-data-dir=(.+?)(?=\s+--|\s+https?://|$)")
_FIREFOX_PROFILE_RE = re.compile(r"(?:^|\s)--profile(?:\s+|=)(.+?)(?=\s+--|\s+https?://|$)")
_BROWSER_NAMES = (
    "microsoft edge",
    "microsoft-edge",
    "google chrome",
    "chromium",
    "brave-browser",
    "brave",
    "firefox",
    "msedge",
    "chrome",
)


def _command_head(command: str) -> str:
    return re.split(r"\s+--|\s+https?://", command.strip(), maxsplit=1)[0].lower()


def extract_user_data_dir(command: str) -> Optional[str]:
    """Extract --user-data-dir (or Firefox --profile) value from a ps command line."""
    m = _USER_DATA_DIR_RE.search(command)
    if not m and "firefox" in _command_head(command):
        m = _FIREFOX_PROFILE_RE.search(command)
    if not m:
        return None
    val = m.group(1).strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        val = val[1:-1].strip()
    return val or None


def is_browser_command(command: str) -> bool:
    """Return True if the executable portion of a ps command line is a supported browser."""
    # Executable path ends before the first ' --' flag (or ' http')
    head = _command_head(command)
    if not head:
        return False
    # Exclude non-browser wrappers (e.g. grep, python, bash) that might mention browser flags in args
    base = Path(head.split()[0]).name if " " in head and not head.startswith("/applications/") and ".app/" not in head else head
    if any(tok in base for tok in ("python", "grep", "bash", "zsh", "sh", "pytest")):
        if ".app/contents/macos/" not in head:
            return False
    return any(name in head for name in _BROWSER_NAMES)


def find_browser_pids_from_ps(
    ps_output: str,
    *,
    profile_dir: Optional[Path] = None,
    profiles_root: Optional[Path] = None,
) -> List[int]:
    """Parse `ps -ax -o pid=,command=` output and return main browser PIDs matching the target profile scope."""
    target_profile = profile_dir.resolve() if profile_dir is not None else None
    target_root = profiles_root.resolve() if profiles_root is not None else None

    pids: List[int] = []
    for raw_line in ps_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        pid_val = int(parts[0])
        cmd = parts[1]
        if "--type=" in cmd or re.search(r"(?:^|\s)-contentproc(?:\s|$)", cmd):
            continue
        if not is_browser_command(cmd):
            continue
        udd = extract_user_data_dir(cmd)
        if not udd:
            continue
        try:
            udd_path = Path(udd).resolve()
        except Exception:
            continue

        if target_profile is not None:
            if udd_path == target_profile:
                pids.append(pid_val)
        elif target_root is not None:
            if udd_path != target_root and udd_path.is_relative_to(target_root):
                pids.append(pid_val)
    return pids


def list_macos_browser_pids(
    *,
    profile_dir: Optional[Path] = None,
    profiles_root: Optional[Path] = None,
) -> List[int]:
    """Query live processes via `ps` and return matching isolated browser main PIDs."""
    try:
        proc = subprocess.run(
            ["ps", "-ax", "-o", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    return find_browser_pids_from_ps(
        proc.stdout or "",
        profile_dir=profile_dir,
        profiles_root=profiles_root,
    )


def _get_pid_cmdline(pid: int) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode != 0:
            return None
        out = (proc.stdout or "").strip()
        return out or None
    except Exception:
        return None


def _get_pid_cwd(pid: int) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode != 0:
            return None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("n"):
                val = line[1:].strip()
                if val:
                    return val
    except Exception:
        pass
    return None


def _get_pid_env_cmd(pid: int) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["ps", "eww", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode != 0:
            return None
        return (proc.stdout or "").strip() or None
    except Exception:
        return None


def _is_bridge_server_cmdline(cmdline: str) -> bool:
    """Return True only if cmdline invokes Python running bridge.server."""
    low = cmdline.lower()
    if "python" not in low:
        return False
    # Must explicitly run `-m bridge.server` or `bridge/server.py`
    if re.search(r"(?:^|\s)-m\s+bridge\.server(?:\s|$)", cmdline):
        return True
    if re.search(r"(?:^|\s|/)bridge/server\.py(?:\s|$)", cmdline):
        return True
    return False


def _has_project_ownership(
    project_root: Path,
    *,
    cmdline: str,
    cwd: Optional[str],
    env_cmd: Optional[str],
) -> bool:
    """Verify the process belongs specifically to `project_root` (not another clone)."""
    root_real = project_root.resolve()
    root_str = str(root_real)

    # Proof 1: Python executable inside <project_root>/venv/ (or under project_root)
    # Handle paths with spaces by checking prefix directly against cmdline
    if cmdline.startswith(root_str + "/"):
        return True

    # Proof 2: Process CWD resolves to project_root
    if cwd:
        try:
            if Path(cwd).resolve() == root_real:
                return True
        except Exception:
            pass

    # Proof 3: GEMINI_BRIDGE_ROOT environment variable equals project_root
    if env_cmd:
        marker = f"GEMINI_BRIDGE_ROOT={root_str}"
        idx = env_cmd.find(marker)
        if idx >= 0:
            end_pos = idx + len(marker)
            if end_pos == len(env_cmd) or env_cmd[end_pos].isspace():
                return True

    return False


def is_project_bridge_process(
    pid: int,
    project_root: Path,
    *,
    cmdline: Optional[str] = None,
    cwd: Optional[str] = None,
    env_cmd: Optional[str] = None,
) -> bool:
    """Return True ONLY when `pid` is verified as THIS project's bridge.server process."""
    actual_cmd = cmdline if cmdline is not None else _get_pid_cmdline(pid)
    if not actual_cmd:
        return False
    if not _is_bridge_server_cmdline(actual_cmd):
        return False
    actual_cwd = cwd if cwd is not None else _get_pid_cwd(pid)
    actual_env = env_cmd if env_cmd is not None else _get_pid_env_cmd(pid)
    return _has_project_ownership(
        project_root,
        cmdline=actual_cmd,
        cwd=actual_cwd,
        env_cmd=actual_env,
    )


def _pid_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="macOS process identity helper for gemini-web-bridge-cli")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_verify = sub.add_parser("verify-bridge-pid")
    p_verify.add_argument("--root", required=True)
    p_verify.add_argument("--pid", required=True, type=int)

    p_find = sub.add_parser("find-browser-pids")
    p_find.add_argument("--profile-dir", default="")
    p_find.add_argument("--profiles-root", default="")

    args = parser.parse_args(argv)
    if args.cmd == "verify-bridge-pid":
        if not _pid_is_alive(args.pid):
            return 1  # Dead / stale PID
        if is_project_bridge_process(args.pid, Path(args.root)):
            return 0  # Verified project bridge process
        return 2  # Alive, but NOT this project's bridge process

    if args.cmd == "find-browser-pids":
        pids = list_macos_browser_pids(
            profile_dir=Path(args.profile_dir) if args.profile_dir else None,
            profiles_root=Path(args.profiles_root) if args.profiles_root else None,
        )
        if pids:
            print(" ".join(str(p) for p in pids))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
