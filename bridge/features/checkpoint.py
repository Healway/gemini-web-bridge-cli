"""Git-based safety checkpoints (/checkpoint) and uncommitted diff review (/review).

Checkpoints are stored in `.git/refs/gemini-bridge/checkpoints/<id>` via
`git stash create` + `git update-ref` so they never pollute the user's normal
`git stash list` or commit history.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from bridge.i18n import t

from .context_inject import collect_git_context

CHECKPOINT_REF_PREFIX = "refs/gemini-bridge/checkpoints"


@dataclass
class CheckpointInfo:
    checkpoint_id: str
    commit_hash: str
    created_at: str
    note: str
    branch: str


def _git(cwd: Path, args: List[str], timeout_s: int = 12) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", "git executable not found"
    except Exception as exc:
        return 1, "", str(exc)


def _repo_root(cwd: Path) -> Optional[Path]:
    rc, out, _ = _git(cwd, ["rev-parse", "--show-toplevel"])
    if rc != 0 or not out:
        return None
    return Path(out)


def _meta_path(repo_root: Path) -> Path:
    return repo_root / ".git" / "gemini-bridge-checkpoints.json"


def _load_meta(repo_root: Path) -> List[dict]:
    p = _meta_path(repo_root)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_meta(repo_root: Path, items: List[dict]) -> None:
    p = _meta_path(repo_root)
    p.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def create_checkpoint(cwd: Path, note: str = "") -> Tuple[bool, str, Optional[CheckpointInfo]]:
    """Create a non-destructive Git snapshot of current tracked working-tree state."""
    root = _repo_root(cwd)
    if root is None:
        return False, t("feat.cp.not_git_create"), None

    rc_head, head_sha, err_head = _git(root, ["rev-parse", "HEAD"])
    if rc_head != 0 or not head_sha:
        return False, t("feat.cp.no_initial_commit", err=err_head), None

    _, branch, _ = _git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    rc_stash, stash_sha, _ = _git(root, ["stash", "create", note or "gemini-bridge-checkpoint"])
    snap_sha = stash_sha if (rc_stash == 0 and stash_sha) else head_sha

    ts = time.strftime("%Y%m%d_%H%M%S")
    existing = _load_meta(root)
    seq = len(existing) + 1
    cp_id = f"cp_{ts}_{seq:02d}"

    rc_ref, _, err_ref = _git(root, ["update-ref", f"{CHECKPOINT_REF_PREFIX}/{cp_id}", snap_sha])
    if rc_ref != 0:
        return False, t("feat.cp.ref_failed", err=err_ref), None

    info = CheckpointInfo(
        checkpoint_id=cp_id,
        commit_hash=snap_sha,
        created_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        note=note or ("clean HEAD snapshot" if snap_sha == head_sha else "working tree snapshot"),
        branch=branch or "HEAD",
    )
    existing.append(
        {
            "checkpoint_id": info.checkpoint_id,
            "commit_hash": info.commit_hash,
            "created_at": info.created_at,
            "note": info.note,
            "branch": info.branch,
            "is_stash": snap_sha != head_sha,
        }
    )
    _save_meta(root, existing[-50:])
    return True, t("feat.cp.created", id=info.checkpoint_id, sha=info.commit_hash[:8]), info


def list_checkpoints(cwd: Path) -> Tuple[bool, List[CheckpointInfo], str]:
    """List saved checkpoints in newest-first order."""
    root = _repo_root(cwd)
    if root is None:
        return False, [], t("feat.cp.not_git_list")
    raw = _load_meta(root)
    items = [
        CheckpointInfo(
            checkpoint_id=str(x.get("checkpoint_id", "")),
            commit_hash=str(x.get("commit_hash", "")),
            created_at=str(x.get("created_at", "")),
            note=str(x.get("note", "")),
            branch=str(x.get("branch", "")),
        )
        for x in reversed(raw)
        if x.get("checkpoint_id")
    ]
    return True, items, ""


def restore_checkpoint(cwd: Path, checkpoint_id: str) -> Tuple[bool, str]:
    """Restore tracked files to the state captured in checkpoint_id."""
    root = _repo_root(cwd)
    if root is None:
        return False, t("feat.cp.not_git_restore")

    items = _load_meta(root)
    target = None
    for item in reversed(items):
        cid = str(item.get("checkpoint_id", ""))
        if cid == checkpoint_id or cid.endswith(checkpoint_id):
            target = item
            break
    if target is None:
        return False, t("feat.cp.not_found", id=checkpoint_id)

    sha = str(target["commit_hash"])
    is_stash = bool(target.get("is_stash"))

    # Reset tracked files to HEAD first so applying snapshot produces exact state
    rc_rst, _, err_rst = _git(root, ["reset", "--hard", "HEAD"])
    if rc_rst != 0:
        return False, t("feat.cp.reset_failed", err=err_rst)

    if is_stash:
        rc_app, _, err_app = _git(root, ["stash", "apply", "--index", sha])
        if rc_app != 0:
            # Fallback without --index if index conflicts
            rc_app2, _, err_app2 = _git(root, ["stash", "apply", sha])
            if rc_app2 != 0:
                return False, t("feat.cp.apply_failed", err=err_app2 or err_app)

    return True, t("feat.cp.restored", id=target["checkpoint_id"], sha=sha[:8])


def build_review_prompt(cwd: Path, focus: str = "") -> Tuple[bool, str]:
    """Build a structured code-review prompt from current uncommitted Git diff."""
    ok, git_ctx = collect_git_context(cwd)
    if not ok:
        return False, git_ctx
    if "no tracked diffs" in git_ctx:
        return False, t("feat.review.no_changes")

    focus_line = t("feat.review.focus_line", focus=focus.strip()) if focus.strip() else ""
    prompt = t("feat.review.prompt_body", focus_line=focus_line, git_ctx=git_ctx)
    return True, prompt
