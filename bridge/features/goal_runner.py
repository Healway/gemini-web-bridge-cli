"""Autonomous multi-turn /goal runner with evidence-gated verification and safety guardrails.

Key capabilities:
  - Multi-turn self-driving loop until `[GOAL_DONE]` + optional local `--verify` command passes (exit 0)
  - Automatic `/handoff` roll-over when context usage crosses threshold
  - Official Gemini Web quota low-watermark pause (`min_quota_pct`)
  - Consecutive-error circuit breaker & inter-turn cooldown pacing
  - Mid-flight steering via `<cwd>/STEERING.md`
  - Optional pre-flight Git `/checkpoint` snapshot
  - Full JSON state persistence under `goals/` for `/goal resume`
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from bridge.i18n import t

from .checkpoint import create_checkpoint

DONE_MARKER = "[GOAL_DONE]"
BLOCKED_RE = re.compile(r"\[GOAL_BLOCKED(?::\s*([^\]]+))?\]", re.IGNORECASE)

# Safe Windows-friendly flag extraction (preserves backslashes in paths)
_FLAG_PATTERNS = {
    "verify": re.compile(r'(?:^|\s)--verify(?:=|\s+)(?:"([^"]+)"|\'([^\']+)\'|(\S+))'),
    "max_turns": re.compile(r"(?:^|\s)--max(?:=|\s+)(\d+)"),
    "cooldown_s": re.compile(r"(?:^|\s)--cooldown(?:=|\s+)(\d+(?:\.\d+)?)"),
    "min_quota_pct": re.compile(r"(?:^|\s)--min-quota(?:=|\s+)(\d+)"),
    "auto_handoff_pct": re.compile(r"(?:^|\s)--handoff-pct(?:=|\s+)(\d+)"),
}


@dataclass
class GoalConfig:
    max_turns: int = 12
    cooldown_s: float = 3.0
    min_quota_pct: int = 10
    max_consecutive_errors: int = 3
    auto_handoff_pct: int = 80
    verify_cmd: str = ""
    verify_timeout_s: int = 180
    auto_checkpoint: bool = True


@dataclass
class GoalTurnRecord:
    turn: int
    timestamp: str
    rc: int
    marker: str = ""
    verify_rc: Optional[int] = None
    verify_summary: str = ""
    answer_preview: str = ""


@dataclass
class GoalState:
    goal_id: str
    objective: str
    cwd: str
    config: GoalConfig = field(default_factory=GoalConfig)
    status: str = "running"  # running | completed | paused | failed | aborted
    current_turn: int = 0
    consecutive_errors: int = 0
    handoff_count: int = 0
    checkpoint_id: str = ""
    stop_reason: str = ""
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    last_steering_mtime: float = 0.0
    pending_feedback: str = ""
    history: List[GoalTurnRecord] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "objective": self.objective,
            "cwd": self.cwd,
            "config": asdict(self.config),
            "status": self.status,
            "current_turn": self.current_turn,
            "consecutive_errors": self.consecutive_errors,
            "handoff_count": self.handoff_count,
            "checkpoint_id": self.checkpoint_id,
            "stop_reason": self.stop_reason,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_steering_mtime": self.last_steering_mtime,
            "pending_feedback": self.pending_feedback,
            "history": [asdict(h) for h in self.history],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GoalState":
        cfg_raw = data.get("config") or {}
        cfg = GoalConfig(
            max_turns=int(cfg_raw.get("max_turns", 12)),
            cooldown_s=float(cfg_raw.get("cooldown_s", 3.0)),
            min_quota_pct=int(cfg_raw.get("min_quota_pct", 10)),
            max_consecutive_errors=int(cfg_raw.get("max_consecutive_errors", 3)),
            auto_handoff_pct=int(cfg_raw.get("auto_handoff_pct", 80)),
            verify_cmd=str(cfg_raw.get("verify_cmd", "")),
            verify_timeout_s=int(cfg_raw.get("verify_timeout_s", 180)),
            auto_checkpoint=bool(cfg_raw.get("auto_checkpoint", True)),
        )
        hist = [
            GoalTurnRecord(
                turn=int(h.get("turn", 0)),
                timestamp=str(h.get("timestamp", "")),
                rc=int(h.get("rc", 0)),
                marker=str(h.get("marker", "")),
                verify_rc=h.get("verify_rc"),
                verify_summary=str(h.get("verify_summary", "")),
                answer_preview=str(h.get("answer_preview", "")),
            )
            for h in (data.get("history") or [])
            if isinstance(h, dict)
        ]
        return cls(
            goal_id=str(data.get("goal_id", "")),
            objective=str(data.get("objective", "")),
            cwd=str(data.get("cwd", "")),
            config=cfg,
            status=str(data.get("status", "paused")),
            current_turn=int(data.get("current_turn", 0)),
            consecutive_errors=int(data.get("consecutive_errors", 0)),
            handoff_count=int(data.get("handoff_count", 0)),
            checkpoint_id=str(data.get("checkpoint_id", "")),
            stop_reason=str(data.get("stop_reason", "")),
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
            last_steering_mtime=float(data.get("last_steering_mtime", 0.0)),
            pending_feedback=str(data.get("pending_feedback", "")),
            history=hist,
        )


def parse_goal_args(raw: str) -> Tuple[str, GoalConfig]:
    """Extract optional --verify/--max/--cooldown/--min-quota/--no-checkpoint flags and objective."""
    cfg = GoalConfig()
    text = raw.strip()

    if re.search(r"(?:^|\s)--no-checkpoint(?=\s|$)", text):
        cfg.auto_checkpoint = False
        text = re.sub(r"(?:^|\s)--no-checkpoint(?=\s|$)", " ", text)

    m_ver = _FLAG_PATTERNS["verify"].search(text)
    if m_ver:
        cfg.verify_cmd = (m_ver.group(1) or m_ver.group(2) or m_ver.group(3) or "").strip()
        text = text[: m_ver.start()] + " " + text[m_ver.end() :]

    for key, attr, cast in (
        ("max_turns", "max_turns", int),
        ("cooldown_s", "cooldown_s", float),
        ("min_quota_pct", "min_quota_pct", int),
        ("auto_handoff_pct", "auto_handoff_pct", int),
    ):
        m = _FLAG_PATTERNS[key].search(text)
        if m:
            try:
                setattr(cfg, attr, cast(m.group(1)))
            except Exception:
                pass
            text = text[: m.start()] + " " + text[m.end() :]

    cfg.max_turns = max(1, min(100, cfg.max_turns))
    cfg.cooldown_s = max(0.0, min(60.0, cfg.cooldown_s))
    cfg.min_quota_pct = max(0, min(90, cfg.min_quota_pct))
    cfg.auto_handoff_pct = max(20, min(100, cfg.auto_handoff_pct))
    objective = re.sub(r"\s+", " ", text).strip()
    return objective, cfg


def save_goal_state(goals_dir: Path, state: GoalState) -> Path:
    goals_dir.mkdir(parents=True, exist_ok=True)
    state.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
    path = goals_dir / f"{state.goal_id}.json"
    path.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def list_goals(goals_dir: Path) -> List[GoalState]:
    if not goals_dir.exists():
        return []
    out: List[GoalState] = []
    for p in sorted(goals_dir.glob("goal_*.json"), reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            out.append(GoalState.from_dict(data))
        except Exception:
            continue
    return out


def load_goal(goals_dir: Path, goal_id: str) -> Optional[GoalState]:
    if not goals_dir.exists():
        return None
    exact = goals_dir / f"{goal_id}.json"
    if exact.exists():
        try:
            return GoalState.from_dict(json.loads(exact.read_text(encoding="utf-8")))
        except Exception:
            return None
    for g in list_goals(goals_dir):
        if g.goal_id == goal_id or g.goal_id.endswith(goal_id):
            return g
    return None


def latest_resumable_goal(goals_dir: Path) -> Optional[GoalState]:
    for g in list_goals(goals_dir):
        if g.status in {"paused", "failed", "running"}:
            return g
    return None


def run_verify_command(cmd: str, cwd: Path, timeout_s: int = 180) -> Tuple[int, str]:
    """Execute local verification command and return (exit_code, concise_output)."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if len(combined) > 3000:
            combined = "... [truncated]\n" + combined[-3000:]
        return proc.returncode, combined or f"(exit code {proc.returncode})"
    except subprocess.TimeoutExpired:
        return 124, f"Verification command timed out after {timeout_s}s: {cmd}"
    except Exception as exc:
        return 1, f"Verification command error: {exc}"


def _read_steering_update(cwd: Path, last_mtime: float) -> Tuple[Optional[str], float]:
    steering = cwd / "STEERING.md"
    if not steering.exists() or not steering.is_file():
        return None, last_mtime
    try:
        mtime = steering.stat().st_mtime
        if mtime <= last_mtime:
            return None, last_mtime
        content = steering.read_text(encoding="utf-8", errors="replace").strip()
        if not content:
            return None, mtime
        return content[:4000], mtime
    except Exception:
        return None, last_mtime


def _build_turn_prompt(state: GoalState, steering_note: Optional[str]) -> str:
    turn_no = state.current_turn + 1
    max_t = state.config.max_turns
    verify_line = (
        f"- Local verification command that MUST pass before completion: `{state.config.verify_cmd}`\n"
        if state.config.verify_cmd
        else ""
    )

    if turn_no == 1:
        body = (
            f"[GOAL MODE — Turn {turn_no}/{max_t}]\n"
            f"Objective:\n{state.objective}\n\n"
            f"Rules:\n"
            f"- Work step by step toward the objective.\n"
            f"{verify_line}"
            f"- Only when the entire objective is verified and complete, output `{DONE_MARKER}` on its own line.\n"
            f"- If you hit a hard blocker requiring human input, output `[GOAL_BLOCKED: <reason>]`.\n"
            f"- Otherwise summarize what you completed this turn and what remains."
        )
    else:
        feedback_block = f"\nFeedback / Verification Result from previous turn:\n{state.pending_feedback}\n" if state.pending_feedback else ""
        body = (
            f"[GOAL MODE — Continue Turn {turn_no}/{max_t}]\n"
            f"Objective: {state.objective}\n"
            f"{feedback_block}\n"
            f"Continue executing the next concrete step.\n"
            f"{verify_line}"
            f"- Output `{DONE_MARKER}` ONLY when everything is finished and verified.\n"
            f"- Output `[GOAL_BLOCKED: <reason>]` if blocked on human intervention."
        )

    if steering_note:
        body += f"\n\n[STEERING.md Update from User — Prioritize This]\n{steering_note}"
    return body


SendTurnFn = Callable[[str], Tuple[int, str]]
FetchStateFn = Callable[[], Optional[Dict[str, Any]]]
TriggerHandoffFn = Callable[[], Tuple[bool, str]]
LogFn = Callable[[str], None]
SleepFn = Callable[[float], None]


def run_goal_loop(
    state: GoalState,
    goals_dir: Path,
    send_turn: SendTurnFn,
    fetch_state: FetchStateFn,
    trigger_handoff: TriggerHandoffFn,
    log: LogFn,
    sleep_fn: SleepFn = time.sleep,
    verify_runner: Callable[[str, Path, int], Tuple[int, str]] = run_verify_command,
) -> GoalState:
    """Run or resume a GoalState until completion, pause, abort, or guardrail stop."""
    cwd = Path(state.cwd)
    state.status = "running"
    state.stop_reason = ""

    # Pre-flight Git checkpoint on brand-new goal
    if state.current_turn == 0 and state.config.auto_checkpoint and not state.checkpoint_id:
        ok_cp, msg_cp, info = create_checkpoint(cwd, note=f"pre-goal: {state.objective[:60]}")
        if ok_cp and info is not None:
            state.checkpoint_id = info.checkpoint_id
            log(t("feat.goal.checkpoint_ok", msg=msg_cp))
        else:
            log(t("feat.goal.checkpoint_skip", msg=msg_cp))

    save_goal_state(goals_dir, state)

    while state.current_turn < state.config.max_turns:
        # 1. Inspect bridge state for quota guard & context auto-handoff
        st = fetch_state() or {}
        off = (st.get("usage") or {}).get("official") or {}
        cur_pct = off.get("currentPct")
        if isinstance(cur_pct, (int, float)):
            rem_pct = max(0.0, 100.0 - float(cur_pct))
            if rem_pct <= state.config.min_quota_pct:
                state.status = "paused"
                state.stop_reason = t(
                    "feat.goal.quota_pause_reason",
                    rem_pct=f"{rem_pct:.0f}",
                    min_pct=state.config.min_quota_pct,
                )
                save_goal_state(goals_dir, state)
                log(t("feat.goal.quota_pause_log", reason=state.stop_reason, goal_id=state.goal_id))
                return state

        sess = st.get("session") or {}
        est_tok = int(sess.get("est_total_tokens") or 0)
        hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
        ctx_pct = (est_tok / hard_tok) * 100.0
        guard_level = str(sess.get("guard_level") or "ok")
        if state.current_turn > 0 and (guard_level == "hard" or ctx_pct >= state.config.auto_handoff_pct):
            log(t("feat.goal.auto_handoff_start", ctx_pct=f"{ctx_pct:.0f}"))
            ok_ho, msg_ho = trigger_handoff()
            if ok_ho:
                state.handoff_count += 1
                log(t("feat.goal.auto_handoff_ok", count=state.handoff_count, msg=msg_ho))
            else:
                log(t("feat.goal.auto_handoff_fail", msg=msg_ho))

        # 2. Check mid-flight STEERING.md
        steering_note, new_mtime = _read_steering_update(cwd, state.last_steering_mtime)
        state.last_steering_mtime = new_mtime
        if steering_note:
            log(t("feat.goal.steering_injected"))

        # 3. Build & execute turn
        prompt = _build_turn_prompt(state, steering_note)
        turn_no = state.current_turn + 1
        log(f"[bold #c084fc]▶ Goal {state.goal_id} · Turn {turn_no}/{state.config.max_turns}[/]")

        rc, answer = send_turn(prompt)
        state.pending_feedback = ""

        # User interrupted with Ctrl+C
        if rc == 130:
            state.status = "paused"
            state.stop_reason = t("feat.goal.ctrl_c_reason")
            save_goal_state(goals_dir, state)
            log(t("feat.goal.ctrl_c_log", goal_id=state.goal_id))
            return state

        state.current_turn = turn_no
        rec = GoalTurnRecord(
            turn=turn_no,
            timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
            rc=rc,
            answer_preview=(answer or "").strip()[:240],
        )

        if rc != 0:
            state.consecutive_errors += 1
            rec.marker = "ERROR"
            state.history.append(rec)
            state.pending_feedback = f"Previous turn failed with return code {rc}. Please retry cleanly."
            save_goal_state(goals_dir, state)
            if state.consecutive_errors >= state.config.max_consecutive_errors:
                state.status = "failed"
                state.stop_reason = t("feat.goal.consecutive_err_reason", count=state.consecutive_errors)
                save_goal_state(goals_dir, state)
                log(f"[bold #ef4444]{state.stop_reason}[/]")
                return state
        else:
            state.consecutive_errors = 0
            m_blocked = BLOCKED_RE.search(answer or "")
            if m_blocked:
                reason = (m_blocked.group(1) or t("feat.goal.blocked_default")).strip()
                rec.marker = "GOAL_BLOCKED"
                state.history.append(rec)
                state.status = "paused"
                state.stop_reason = t("feat.goal.blocked_reason", reason=reason)
                save_goal_state(goals_dir, state)
                log(t("feat.goal.blocked_log", reason=reason))
                return state

            if DONE_MARKER in (answer or ""):
                rec.marker = "GOAL_DONE"
                if state.config.verify_cmd:
                    log(t("feat.goal.verifying", cmd=state.config.verify_cmd))
                    v_rc, v_out = verify_runner(state.config.verify_cmd, cwd, state.config.verify_timeout_s)
                    rec.verify_rc = v_rc
                    rec.verify_summary = v_out[:400]
                    state.history.append(rec)
                    if v_rc == 0:
                        state.status = "completed"
                        state.stop_reason = t("feat.goal.verify_ok_reason")
                        save_goal_state(goals_dir, state)
                        log(t("feat.goal.verify_ok_log", goal_id=state.goal_id))
                        return state
                    else:
                        state.pending_feedback = (
                            f"Completion REJECTED because verification command `{state.config.verify_cmd}` "
                            f"failed with exit code {v_rc}.\nOutput:\n```text\n{v_out}\n```\n"
                            f"Fix the issue and re-verify before outputting {DONE_MARKER}."
                        )
                        save_goal_state(goals_dir, state)
                        log(t("feat.goal.verify_fail_log", rc=v_rc))
                else:
                    state.history.append(rec)
                    state.status = "completed"
                    state.stop_reason = t("feat.goal.done_reason")
                    save_goal_state(goals_dir, state)
                    log(t("feat.goal.done_log", goal_id=state.goal_id))
                    return state
            else:
                state.history.append(rec)
                save_goal_state(goals_dir, state)

        # Gentle cooldown between turns to avoid aggressive hammering
        if state.current_turn < state.config.max_turns and state.config.cooldown_s > 0:
            try:
                sleep_fn(state.config.cooldown_s)
            except KeyboardInterrupt:
                state.status = "paused"
                state.stop_reason = t("feat.goal.cooldown_ctrl_c_reason")
                save_goal_state(goals_dir, state)
                log(t("feat.goal.ctrl_c_log", goal_id=state.goal_id))
                return state

    state.status = "paused"
    state.stop_reason = t("feat.goal.max_turns_reason", max_turns=state.config.max_turns)
    save_goal_state(goals_dir, state)
    log(t("feat.goal.max_turns_log", reason=state.stop_reason, goal_id=state.goal_id))
    return state
