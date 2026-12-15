"""Non-intrusive GitHub Releases update checker, safe Git upgrader, and extension version-sync helpers.

Design principles:
  - 100% pull-based & privacy-preserving: reads only the public GitHub Releases API,
    never uploads user data, and never silently downloads or executes remote code.
  - Opt-out friendly: disabled when `config.json` has `"check_updates": false` or
    environment variable `GWB_NO_UPDATE_CHECK=1`.
  - Zero startup latency: cached for 24h in `logs/update_check.json` and refreshed
    in a background daemon thread when expired.
  - Safe upgrades: `/update` only performs `git pull --ff-only origin main` on a clean
    tracked working tree, preserves `profiles/`, `config.json`, `secrets.json`, `goals/`,
    and `handoffs/`, conditionally updates `requirements.txt`, and reminds the user
    to reload `extension/` only when extension files actually changed.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import httpx
except Exception:  # pragma: no cover - optional fallback if httpx not installed
    httpx = None  # type: ignore[assignment]

APP_VERSION = "1.3.3"
MIN_EXTENSION_VERSION = "1.3.13"

GITHUB_REPO = "Krittof/gemini-web-bridge-cli"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"

DEFAULT_CACHE_TTL_S = 86_400  # 24 hours
DEFAULT_TIMEOUT_S = 2.5

_SEMVER_PREFIX_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)")


@dataclass
class UpdateCheckResult:
    current_version: str = APP_VERSION
    latest_version: str = ""
    has_update: bool = False
    release_url: str = RELEASES_PAGE_URL
    release_name: str = ""
    checked_at: float = 0.0
    from_cache: bool = False
    disabled: bool = False
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "has_update": self.has_update,
            "release_url": self.release_url,
            "release_name": self.release_name,
            "checked_at": self.checked_at,
            "from_cache": self.from_cache,
            "disabled": self.disabled,
            "error": self.error,
        }


@dataclass
class UpdateActionResult:
    ok: bool
    updated: bool = False
    old_commit: str = ""
    new_commit: str = ""
    changed_files: List[str] = field(default_factory=list)
    requirements_updated: bool = False
    extension_changed: bool = False
    message: str = ""


def parse_semver(version: str) -> Tuple[int, ...]:
    """Extract numeric version tuple from strings like 'v1.3.0' or '1.3.7-bridge'."""
    if not version:
        return ()
    m = _SEMVER_PREFIX_RE.match(str(version).strip())
    if not m:
        return ()
    parts = [int(p) for p in m.group(1).split(".") if p.isdigit()]
    return tuple(parts)


def _compare_semver(a: Tuple[int, ...], b: Tuple[int, ...]) -> int:
    max_len = max(len(a), len(b))
    pa = a + (0,) * (max_len - len(a))
    pb = b + (0,) * (max_len - len(b))
    if pa > pb:
        return 1
    if pa < pb:
        return -1
    return 0


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Return True iff `latest` is strictly newer than `current`."""
    va = parse_semver(latest)
    vb = parse_semver(current)
    if not va or not vb:
        return False
    return _compare_semver(va, vb) > 0


def is_extension_outdated(
    ext_version: Optional[str],
    required_version: str = MIN_EXTENSION_VERSION,
) -> bool:
    """Return True when a connected extension reports a version strictly older than required."""
    if not ext_version:
        return False
    v_ext = parse_semver(ext_version)
    v_req = parse_semver(required_version)
    if not v_ext or not v_req:
        return False
    return _compare_semver(v_ext, v_req) < 0


def is_update_check_disabled(config: Optional[Dict[str, Any]] = None) -> bool:
    """Respect explicit user opt-out via env var or config.json."""
    env_flag = os.environ.get("GWB_NO_UPDATE_CHECK", "").strip().lower()
    if env_flag in {"1", "true", "yes", "on"}:
        return True
    if isinstance(config, dict) and config.get("check_updates") is False:
        return True
    return False


def _cache_path(project_root: Path) -> Path:
    return project_root / "logs" / "update_check.json"


def read_cached_update_status(
    project_root: Path,
    *,
    current_version: str = APP_VERSION,
    config: Optional[Dict[str, Any]] = None,
) -> Optional[UpdateCheckResult]:
    """Read local cached release metadata without touching the network."""
    if is_update_check_disabled(config):
        return UpdateCheckResult(current_version=current_version, disabled=True)
    path = _cache_path(project_root)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        latest = str(raw.get("latest_version") or "").strip()
        checked_at = float(raw.get("checked_at") or 0.0)
        rel_url = str(raw.get("release_url") or RELEASES_PAGE_URL).strip() or RELEASES_PAGE_URL
        rel_name = str(raw.get("release_name") or "").strip()
        return UpdateCheckResult(
            current_version=current_version,
            latest_version=latest,
            has_update=is_newer_version(latest, current_version),
            release_url=rel_url,
            release_name=rel_name,
            checked_at=checked_at,
            from_cache=True,
        )
    except Exception:
        return None


def clear_update_cache(project_root: Path) -> None:
    try:
        path = _cache_path(project_root)
        if path.exists():
            path.unlink()
    except Exception:
        pass


def _default_fetch_latest_release(url: str, timeout_s: float) -> Dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"gemini-web-bridge-cli/{APP_VERSION}",
    }
    last_exc: Optional[Exception] = None
    # 1) Prefer httpx (bundles certifi CA roots, avoiding SSL issues on Python.org macOS installs)
    if httpx is not None:
        for trust_env in (True, False):
            try:
                with httpx.Client(trust_env=trust_env, follow_redirects=True, timeout=timeout_s) as c:
                    resp = c.get(url, headers=headers)
                    resp.raise_for_status()
                    return resp.json()
            except Exception as exc:
                last_exc = exc
                # Retry without env vars if malformed NO_PROXY (e.g. '[::1]') broke httpx proxy parsing
                if trust_env and ("Invalid port" in str(exc) or isinstance(exc, httpx.InvalidURL)):
                    continue
                break
    # 2) Fallback to stdlib urllib (reads Windows registry/macOS system proxy cleanly)
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        raise (last_exc or exc) from exc


def check_for_updates(
    project_root: Path,
    *,
    current_version: str = APP_VERSION,
    config: Optional[Dict[str, Any]] = None,
    force: bool = False,
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    fetch_fn: Optional[Callable[[str, float], Dict[str, Any]]] = None,
    now_fn: Callable[[], float] = time.time,
) -> UpdateCheckResult:
    """Check GitHub Releases for a newer version with 24h local caching and silent failure."""
    if is_update_check_disabled(config):
        return UpdateCheckResult(current_version=current_version, disabled=True)

    now = float(now_fn())
    cached = read_cached_update_status(project_root, current_version=current_version, config=config)
    if not force and cached and cached.checked_at > 0 and (now - cached.checked_at) < cache_ttl_s:
        return cached

    # Avoid real outbound network requests during unit tests unless explicitly injected or forced
    if fetch_fn is None and not force and os.environ.get("PYTEST_CURRENT_TEST"):
        return cached or UpdateCheckResult(current_version=current_version)

    fetcher = fetch_fn or _default_fetch_latest_release
    try:
        payload = fetcher(RELEASES_API_URL, timeout_s)
        tag = str(payload.get("tag_name") or "").strip()
        latest = tag.lstrip("vV")
        rel_url = str(payload.get("html_url") or RELEASES_PAGE_URL).strip() or RELEASES_PAGE_URL
        rel_name = str(payload.get("name") or tag).strip()

        cache_file = _cache_path(project_root)
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {
                        "checked_at": now,
                        "latest_version": latest,
                        "release_url": rel_url,
                        "release_name": rel_name,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass

        return UpdateCheckResult(
            current_version=current_version,
            latest_version=latest,
            has_update=is_newer_version(latest, current_version),
            release_url=rel_url,
            release_name=rel_name,
            checked_at=now,
            from_cache=False,
        )
    except Exception as exc:
        if cached:
            return cached
        return UpdateCheckResult(
            current_version=current_version,
            error=str(exc),
        )


def start_background_update_check(
    project_root: Path,
    *,
    current_version: str = APP_VERSION,
    config: Optional[Dict[str, Any]] = None,
    on_result: Optional[Callable[[UpdateCheckResult], None]] = None,
) -> Optional[threading.Thread]:
    """Refresh the 24h update cache in a daemon thread so CLI startup is never blocked."""
    if is_update_check_disabled(config):
        return None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None

    def _worker() -> None:
        res = check_for_updates(
            project_root,
            current_version=current_version,
            config=config,
            force=False,
        )
        if on_result is not None:
            try:
                on_result(res)
            except Exception:
                pass

    t = threading.Thread(target=_worker, name="gwb-update-check", daemon=True)
    t.start()
    return t


def _run_cmd(
    cmd: List[str],
    cwd: Path,
    timeout_s: int = 60,
) -> Tuple[int, str, str]:
    kwargs: Dict[str, Any] = {
        "cwd": str(cwd),
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_s,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, **kwargs)
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _resolve_venv_python(project_root: Path) -> str:
    candidates = [
        project_root / "venv" / "Scripts" / "python.exe",
        project_root / "venv" / "bin" / "python",
    ]
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return sys.executable


def run_safe_update(
    project_root: Path,
    *,
    branch: str = "main",
    runner: Callable[[List[str], Path, int], Tuple[int, str, str]] = _run_cmd,
) -> UpdateActionResult:
    """Safely fast-forward a Git checkout without touching user profiles/configs/secrets."""
    root = project_root.resolve()
    if not (root / ".git").exists():
        return UpdateActionResult(
            ok=False,
            message=(
                f"当前目录不是 Git 仓库，无法自动拉取更新。请前往 {RELEASES_PAGE_URL} 下载最新版，"
                "覆盖代码时保留 profiles/、config.json 与 secrets.json 即可。"
            ),
        )

    # 1. Refuse to overwrite local tracked edits
    rc, status_out, status_err = runner(["git", "status", "--porcelain", "--untracked-files=no"], root, 15)
    if rc != 0:
        return UpdateActionResult(ok=False, message=f"检查 Git 状态失败: {status_err or status_out}")
    if status_out.strip():
        return UpdateActionResult(
            ok=False,
            message=(
                "检测到本地已修改的受追踪文件，为防止覆盖你的改动已中止升级。\n"
                "请先执行 `git stash` 暂存本地改动后再运行 `/update`。"
            ),
        )

    # 2. Record current HEAD
    rc, old_head, err = runner(["git", "rev-parse", "HEAD"], root, 15)
    if rc != 0 or not old_head:
        return UpdateActionResult(ok=False, message=f"无法读取当前 Git 版本: {err}")

    # 3. Fetch & fast-forward pull
    rc, fetch_out, fetch_err = runner(["git", "fetch", "origin", branch], root, 45)
    if rc != 0:
        return UpdateActionResult(ok=False, message=f"拉取远端更新失败: {fetch_err or fetch_out}")

    rc, pull_out, pull_err = runner(["git", "pull", "--ff-only", "origin", branch], root, 45)
    if rc != 0:
        return UpdateActionResult(
            ok=False,
            message=(
                f"快速前进合并 (git pull --ff-only) 失败: {pull_err or pull_out}\n"
                "你的本地分支可能与远端分叉，请手动合并后再试。"
            ),
        )

    rc, new_head, _ = runner(["git", "rev-parse", "HEAD"], root, 15)
    new_head = new_head or old_head

    clear_update_cache(root)

    if new_head == old_head:
        return UpdateActionResult(
            ok=True,
            updated=False,
            old_commit=old_head[:8],
            new_commit=new_head[:8],
            message=f"当前已是最新版本 ({old_head[:8]})，无需更新。",
        )

    # 4. Inspect changed files to decide whether pip install or extension reload is needed
    rc, diff_out, _ = runner(["git", "diff", "--name-only", old_head, new_head], root, 20)
    changed_files = [line.strip() for line in diff_out.splitlines() if line.strip()] if rc == 0 else []

    req_changed = any(f.replace("\\", "/") == "requirements.txt" for f in changed_files)
    ext_changed = any(f.replace("\\", "/").startswith("extension/") for f in changed_files)
    req_updated = False

    if req_changed:
        py_exe = _resolve_venv_python(root)
        pip_rc, pip_out, pip_err = runner(
            [py_exe, "-m", "pip", "install", "-r", str(root / "requirements.txt")],
            root,
            180,
        )
        if pip_rc != 0:
            return UpdateActionResult(
                ok=False,
                updated=True,
                old_commit=old_head[:8],
                new_commit=new_head[:8],
                changed_files=changed_files,
                extension_changed=ext_changed,
                message=(
                    f"代码已更新至 {new_head[:8]}，但依赖安装失败: {pip_err or pip_out}\n"
                    "请手动执行 `pip install -r requirements.txt`。"
                ),
            )
        req_updated = True

    lines = [
        f"升级完成！{old_head[:8]} -> {new_head[:8]}（共更新 {len(changed_files)} 个文件）",
        "已完整保留你的 profiles/、config.json、secrets.json、goals/ 与 handoffs/。",
    ]
    if req_updated:
        lines.append("已自动同步更新 Python 依赖 (requirements.txt)。")
    if ext_changed:
        lines.append(
            "注意：本次更新包含浏览器扩展 (extension/) 改动，输入 /reload 即可在 CLI 内一键热重载（或在 edge://extensions 点刷新）。"
        )
    lines.append("请输入 /exit 退出并重新启动 CLI 以加载新版本。")

    return UpdateActionResult(
        ok=True,
        updated=True,
        old_commit=old_head[:8],
        new_commit=new_head[:8],
        changed_files=changed_files,
        requirements_updated=req_updated,
        extension_changed=ext_changed,
        message="\n".join(lines),
    )
