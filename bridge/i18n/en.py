"""English locale strings (default) for Gemini Web Bridge CLI."""

from __future__ import annotations

from typing import Dict

MESSAGES: Dict[str, str] = {
    # Slash commands
    "cmd.goal": "Start autonomous goal loop (/goal <objective> [--verify \"cmd\"] [--max 12] | status | list | resume)",
    "cmd.plan": "Read-only planning mode (/plan <task> to draft -> /plan run to execute or /plan goal)",
    "cmd.review": "Review uncommitted Git changes (/review [focus area])",
    "cmd.checkpoint": "Git safety snapshots (/checkpoint save [note] | list | restore <id>)",
    "cmd.init": "Scan workspace to generate GEMINI.md project memory (/init [--force])",
    "cmd.memory": "View or toggle GEMINI.md/AGENTS.md auto-injection (/memory [on|off])",
    "cmd.commands": "List loaded custom slash commands (.gemini-bridge/commands/*.md)",
    "cmd.reload": "Hot-reload browser extension (no need to open edge://extensions)",
    "cmd.update": "Check and safely upgrade to latest version, preserving auth & config (/update [--check])",
    "cmd.history": "List or switch conversation history (/history to list, /history 2 to switch)",
    "cmd.browser": "Show or hide the background Gemini browser window",
    "cmd.ui": "Open companion control panel (profiles/quota/media/window)",
    "cmd.trace": "Open full thinking trajectory overlay (Ctrl+T, ←/→ turns) · Toggle display (F2)",
    "cmd.mode_task": "Switch to Task autonomous mode",
    "cmd.mode_chat": "Switch to Chat default conversation mode",
    "cmd.think": "View or switch thinking depth (/think low | medium | high)",
    "cmd.model": "List or switch web model (e.g. /model Auto, /model Everyday help)",
    "cmd.usage": "Sync official Gemini Web quota (Usage limits) & local ledger",
    "cmd.new": "Start a blank conversation on Gemini Web and reset context counter",
    "cmd.handoff": "Summarize & compress current session -> save to handoffs/ -> continue in new chat",
    "cmd.resume": "Switch to a specific history conversation (alias for /history, e.g. /resume 1 or keyword)",
    "cmd.web": "Bypass MCP and use native Google Search with source citations",
    "cmd.raw": "Skip @MCP auto-prefix for this turn only",
    "cmd.mcp": "Force @MCP prefix for this turn only (uses App name configured in /ui)",
    "cmd.status": "View bridge, model, thinking depth, quota & Always Allow status",
    "cmd.lang": "View or switch CLI language (/lang en | /lang zh)",
    "cmd.clear": "Clear screen and redraw header",
    "cmd.help": "Show all shortcuts and command help",
    "cmd.exit": "Exit CLI and stop bridge & background browser processes",
    # CLI Banner & Hints
    "cli.banner.hints": "Type / menu  ·  ? Quick Guide  ·  Ctrl+T Trace  ·  F2/Ctrl+O Hide  ·  Enter Send",
    "cli.banner.update_available": "  [bold #22c55e]✦ New version v{latest} available[/] [#94a3b8](current v{current}) · Type [/][bold #60a5fa]/update[/][#94a3b8] to upgrade safely[/]",
    "cli.banner.ext_outdated": "  [bold #eab308]⚠ Browser extension version ({ext_version}) is below minimum (v{min_version})[/][#94a3b8] · Type [/][bold #60a5fa]/reload[/][#94a3b8] to hot-reload (or refresh in edge://extensions)[/]",
    # CLI Help
    "cli.help.quick_start_header": "Beginner Quick Start\n",
    "cli.help.step1_prefix": "  1. First launch: type ",
    "cli.help.step1_mid": " to open the browser → sign in to Google & load ",
    "cli.help.step1_mid2": " (built-in bridge + auto-allow) → type ",
    "cli.help.step1_end": " again to hide.\n",
    "cli.help.step2_prefix": "  2. Chat directly without MCP, use Task autonomous mode, ",
    "cli.help.step2_mid1": " for web search, ",
    "cli.help.step2_mid2": " to attach images (drag-and-drop supported), ",
    "cli.help.step2_end": " to switch history.\n",
    "cli.help.step3_prefix": "  3. (Optional) Let Gemini access local files/terminal: type ",
    "cli.help.step3_mid": " to bind any web MCP (recommended: ",
    "cli.help.step3_end": ", no single-tool lock-in).\n",
    "cli.help.step4_prefix": "  4. Shortcuts: ",
    "cli.help.sc_trace": " View thinking trace (←/→ switch turns) · ",
    "cli.help.sc_hide": " Hide/toggle trace · ",
    "cli.help.sc_abort": " Abort generation · ",
    "cli.help.sc_newline": " Newline",
    "cli.help.panel_title": "[bold #60a5fa]? Quick Guide[/]",
    "cli.help.table_title": "Core Commands (Type / for autocomplete menu)",
    "cli.help.col_command": "Command",
    "cli.help.col_description": "Description",
    "cli.help.mention_file": "Inject local source file context (no MCP needed; quote paths with spaces)",
    "cli.help.mention_git": "Inject current repo git status + git diff context (no MCP needed)",
    "cli.help.mention_img": "Attach local image (quote paths with spaces, e.g. @img:\"D:\\a b\\1.png\" or @img:\"/Users/you/a b/1.png\")",
    "cli.help.mention_video": "Attach local video (.mp4/.webm, ≤25 MB, e.g. @video:\"D:\\clips\\demo.mp4\"; @media: alias)",
    "cli.help.mention_q": "Show this Quick Guide and core commands reference anytime",
    # CLI Status Bar
    "cli.status.offline_html": " <style fg='#ef4444'><b>● Bridge Offline</b></style> <style fg='#94a3b8'>(Run launcher or ./scripts/mac/launch-all.sh)</style> ",
    "cli.status.offline_ansi": "● Bridge Offline",
    "cli.status.ext_disconnected": "● Ext Disconnected",
    "cli.status.generating": "● Generating",
    "cli.status.connected": "● Web Bridge",
    "cli.status.quota_cur": "Web {pct}%",
    "cli.status.quota_wk": "Wk {pct}%",
    "cli.status.quota_pending": "Quota: sync (/usage)",
    "cli.status.context": "Ctx {turns}t/{pct}%",
    # CLI Trace & Streaming
    "cli.trace.none_expandable": "[#64748b]No thinking trajectory available to expand.[/]",
    "cli.trace.none_session": "[#64748b]No thinking trajectory available in this session.[/]",
    "cli.trace.none_viewable": "[#64748b]No thinking trajectory available to view.[/]",
    "cli.trace.hint_collapse": "Ctrl+T collapse · F2 hide/toggle",
    "cli.trace.hint_expand": "Ctrl+T expand · F2 hide/toggle",
    "cli.trace.overlay_nav": "  [←/→ Switch turn {pos}/{total}]",
    "cli.trace.overlay_title": "Thinking Trajectory · Turn {turn_no}",
    "cli.trace.overlay_footer": "←/→ Switch turns  ·  Press Ctrl+T / Esc / Enter / q to return...",
    "cli.trace.mode_collapsed_f2": "[#94a3b8]Thinking trace: collapsed single-line roll (F2 to toggle)[/]",
    "cli.trace.mode_hidden_f2": "[#94a3b8]Thinking trace: hidden, answer only (F2 to toggle)[/]",
    "cli.trace.mode_expanded_f2": "[#60a5fa]Thinking trace: expanded by default (F2 to toggle)[/]",
    "cli.trace.mode_collapsed_ctrlo": "[#94a3b8]Thinking trace: collapsed single-line roll (Ctrl+O to toggle)[/]",
    "cli.trace.mode_hidden_ctrlo": "[#94a3b8]Thinking trace: hidden, answer only (Ctrl+O to toggle)[/]",
    "cli.trace.mode_expanded_ctrlo": "[#60a5fa]Thinking trace: expanded by default (Ctrl+O to toggle)[/]",
    "cli.trace.switched_on": "[#60a5fa]Thinking trace switched to: expanded by default[/]",
    "cli.trace.switched_off": "[#94a3b8]Thinking trace switched to: collapsed single-line roll (Ctrl+T or /trace to expand)[/]",
    "cli.trace.switched_hide": "[#94a3b8]Thinking trace hidden (answer only; press Ctrl+O or /trace off to restore)[/]",
    "cli.stream.aborted": "\n[#eab308][Generation aborted by user][/]",
    # CLI Companion UI, Browser Window, Exit, /lang
    "cli.ui.opened": "[#22c55e]Opened companion panel ({url})[/]",
    "cli.ui.failed": "[bold #ef4444]Failed to open companion panel:[/] {exc}",
    "cli.ui.failed_manual": "[bold #ef4444]Failed to open companion panel:[/] {exc}\n[#94a3b8]Open manually: {url}[/]",
    "cli.ui.missing_ps1": "[bold #ef4444]Open-Companion.ps1 not found[/]",
    "cli.browser.hidden": "[#94a3b8]Gemini browser window hidden to background[/]",
    "cli.browser.shown": "[#60a5fa]Gemini browser window brought to foreground[/]",
    "cli.browser.not_found": "[#eab308]No dedicated Gemini browser window found to toggle[/]",
    "cli.browser.failed": "[bold #ef4444]Failed to toggle browser window:[/] {exc}",
    "cli.exit.stopping": "[#64748b]Stopping bridge and background browser processes...[/]",
    "cli.lang.current": "[#60a5fa]Current language:[/] [bold]{lang}[/]  ·  Available: {available}  ·  Usage: `/lang <code>`",
    "cli.lang.switched": "[#22c55e]Language switched to:[/] [bold]{lang}[/]",
    "cli.lang.unsupported": "[#eab308]Unsupported language `{lang}`. Available: {available}[/]",
    # Features: Custom commands
    "feat.custom_cmd.default_desc": "Custom command ({name})",
    # Features: Context inject
    "feat.ctx.file_not_found": "@file not found: {path}",
    "feat.ctx.file_read_failed": "@file read failed ({path}): {exc}",
    "feat.ctx.file_binary_skipped": "@file skipped binary file: {path}",
    "feat.ctx.git_skipped": "@git skipped: {reason}",
    # Features: Memory
    "feat.memory.exists": "{name} already exists. Use `/init --force` to overwrite.",
    "feat.memory.generated": "Generated project memory file: {path}",
    # Features: Checkpoint & Review
    "feat.cp.not_git_create": "Current directory is not a Git repository; cannot create /checkpoint snapshot.",
    "feat.cp.no_initial_commit": "Git repository has no initial commit yet; cannot create snapshot: {err}",
    "feat.cp.ref_failed": "Failed to save snapshot ref: {err}",
    "feat.cp.created": "Created snapshot `{id}` ({sha})",
    "feat.cp.not_git_list": "Current directory is not a Git repository.",
    "feat.cp.not_git_restore": "Current directory is not a Git repository; cannot restore.",
    "feat.cp.not_found": "Snapshot `{id}` not found. Run `/checkpoint list` first.",
    "feat.cp.reset_failed": "Failed to reset working tree: {err}",
    "feat.cp.apply_failed": "Failed to apply snapshot diff: {err}",
    "feat.cp.restored": "Restored snapshot `{id}` ({sha})",
    "feat.review.no_changes": "No uncommitted tracked changes in working tree; nothing to /review.",
    "feat.review.focus_line": "\nFocus area: {focus}\n",
    "feat.review.prompt_body": (
        "Please perform a thorough code review of the following uncommitted Git working-tree changes "
        "(analyze and advise only — do NOT modify files directly):\n"
        "1. **Critical Bugs / Regressions** (cite exact file names and issues)\n"
        "2. **Edge Cases, Error Handling & Security Risks**\n"
        "3. **Maintainability & Test Coverage Suggestions**\n"
        "4. **Final Verdict**: Ready to commit / Needs changes before commit\n"
        "{focus_line}\n---\n{git_ctx}"
    ),
    # Features: Goal Runner
    "feat.goal.checkpoint_ok": "[#22c55e]Safety snapshot:[/] {msg}",
    "feat.goal.checkpoint_skip": "[#64748b]Skipped safety snapshot: {msg}[/]",
    "feat.goal.quota_pause_reason": "Official web quota remaining ({rem_pct}%) <= guard threshold ({min_pct}%); auto-paused.",
    "feat.goal.quota_pause_log": "[bold #eab308]{reason}[/] Resume later with `/goal resume {goal_id}`.",
    "feat.goal.auto_handoff_start": "[#eab308]Context usage at {ctx_pct}%, triggering /handoff to roll into a fresh session...[/]",
    "feat.goal.auto_handoff_ok": "[#22c55e]Auto Handoff complete (#{count}):[/] {msg}",
    "feat.goal.auto_handoff_fail": "[#eab308]Auto Handoff did not succeed ({msg}); continuing current session.[/]",
    "feat.goal.steering_injected": "[#60a5fa]Detected STEERING.md update; injected into this turn.[/]",
    "feat.goal.ctrl_c_reason": "User paused goal via Ctrl+C.",
    "feat.goal.ctrl_c_log": "[#eab308]Paused and saved progress. Resume anytime with `/goal resume {goal_id}`.[/]",
    "feat.goal.consecutive_err_reason": "Failed {count} times in a row; circuit breaker triggered.",
    "feat.goal.blocked_default": "Model requested human intervention",
    "feat.goal.blocked_reason": "Model reported blocker: {reason}",
    "feat.goal.blocked_log": "[bold #eab308]Goal paused (needs human input):[/] {reason}",
    "feat.goal.verifying": "[#60a5fa]Model declared completion; running local verify command:[/] `{cmd}`",
    "feat.goal.verify_ok_reason": "Goal completed and passed local verification.",
    "feat.goal.verify_ok_log": "[bold #22c55e]✓ Goal {goal_id} completed and verified![/]",
    "feat.goal.verify_fail_log": "[bold #eab308]✗ Verification failed (exit {rc}); rejected completion and feeding back to next turn.[/]",
    "feat.goal.done_reason": "Goal completed.",
    "feat.goal.done_log": "[bold #22c55e]✓ Goal {goal_id} completed![/]",
    "feat.goal.cooldown_ctrl_c_reason": "User pressed Ctrl+C during turn cooldown.",
    "feat.goal.max_turns_reason": "Reached max turns limit ({max_turns} turns); auto-paused.",
    "feat.goal.max_turns_log": "[bold #eab308]{reason}[/] Increase `--max` or run `/goal resume {goal_id}` to continue.",
    # Features: Updater
    "feat.updater.not_git": (
        "Current directory is not a Git repository; cannot auto-pull updates. Visit {url} to download the latest release, "
        "preserving profiles/, config.json, and secrets.json."
    ),
    "feat.updater.git_status_err": "Failed to check Git status: {err}",
    "feat.updater.dirty_tree": (
        "Detected locally modified tracked files; update aborted to avoid overwriting your changes.\n"
        "Run `git stash` first and then re-run `/update`."
    ),
    "feat.updater.rev_parse_err": "Unable to read current Git commit: {err}",
    "feat.updater.fetch_err": "Failed to fetch remote updates: {err}",
    "feat.updater.pull_err": (
        "Fast-forward merge (git pull --ff-only) failed: {err}\n"
        "Your local branch may have diverged; please merge manually."
    ),
    "feat.updater.up_to_date": "Already up to date ({commit}).",
    "feat.updater.pip_err": (
        "Code updated to {commit}, but dependency install failed: {err}\n"
        "Please run `pip install -r requirements.txt` manually."
    ),
    "feat.updater.done_header": "Update complete! {old} -> {new} ({count} files updated)",
    "feat.updater.done_preserved": "Preserved your profiles/, config.json, secrets.json, goals/, and handoffs/.",
    "feat.updater.done_deps": "Automatically updated Python dependencies (requirements.txt).",
    "feat.updater.done_ext": "Note: Browser extension (extension/) was updated. Run /reload in CLI to hot-reload (or refresh in edge://extensions).",
    "feat.updater.done_restart": "Run /exit and restart the CLI to load the new version.",
    # Features: Router
    "feat.router.custom_prefix": "[Custom] {desc}",
    "feat.router.ctx_attached": "[#64748b]Attached local context: {tags}[/]",
    "feat.router.mem_loaded": "[#64748b]Loaded project memory: {name}[/]",
    "feat.router.mem_on": "[#22c55e]Project memory auto-injection enabled (effective on next new conversation).[/]",
    "feat.router.mem_off": "[#94a3b8]Project memory auto-injection disabled.[/]",
    "feat.router.mem_status_on": "Enabled",
    "feat.router.mem_status_off": "Disabled",
    "feat.router.mem_not_found": "No GEMINI.md / AGENTS.md detected (use /init to generate)",
    "feat.router.mem_info": "[#60a5fa]Project memory injection:[/] {status}  ·  File: {found}",
    "feat.router.no_custom_cmds": (
        "[#94a3b8]No custom commands yet. Create `.gemini-bridge/commands/<name>.md` (supports `$ARGUMENTS` placeholder), "
        "and type `/` to see it in the autocomplete menu.[/]"
    ),
    "feat.router.custom_cmds_title": "Loaded Custom Slash Commands",
    "feat.router.col_command": "Command",
    "feat.router.col_description": "Description",
    "feat.router.col_source": "Source",
    "feat.router.review_sending": "[#60a5fa]Sending uncommitted Git diff to Gemini for code review...[/]",
    "feat.router.exec_custom": "[#64748b]Running custom command {slash} ({filename})[/]",
    "feat.router.cp_restore_usage": "[#eab308]Usage: /checkpoint restore <snapshot_id> (check `/checkpoint list` first)[/]",
    "feat.router.cp_empty": "[#94a3b8]No snapshots yet. Use `/checkpoint save [note]` to create a safety snapshot.[/]",
    "feat.router.cp_title": "Git Safety Snapshots (/checkpoint restore <ID> to rollback)",
    "feat.router.reload_not_ready": "[#eab308]Bridge client not ready; retry later or refresh manually in edge://extensions.[/]",
    "feat.router.reload_sending": "[#60a5fa]Sending hot-reload command to browser extension (chrome.runtime.reload)...[/]",
    "feat.router.reload_no_ext": "[#eab308]No connected browser extension detected. Ensure the dedicated browser is open and signed into Gemini.[/]",
    "feat.router.reload_ok": "[bold #22c55e]✓ Browser extension hot-reloaded & reconnected ({old_v} -> {new_v})[/]",
    "feat.router.reload_sent": "Reload command sent; waiting for extension to reconnect.",
    "feat.router.reload_http_err": "Extension hot-reload failed (HTTP {code})",
    "feat.router.reload_exc": "[#eab308]Extension hot-reload failed: {exc} (you can refresh manually in edge://extensions)[/]",
    "feat.router.upd_checking": "[#60a5fa]Checking GitHub for latest release (current v{version})...[/]",
    "feat.router.upd_disabled": "[#94a3b8]Update check is disabled (check_updates=false in config.json or GWB_NO_UPDATE_CHECK=1).[/]",
    "feat.router.upd_err": "[#eab308]Unable to reach GitHub Releases to check for updates: {err}[/]",
    "feat.router.upd_available": (
        "[bold #22c55e]✦ New version v{latest} available[/] [#94a3b8](current v{current})[/]\n"
        "[#94a3b8]Release notes: {url}[/]\n"
        "[#60a5fa]Run /update to pull safely (100% preserves profiles/, config.json & secrets.json).[/]"
    ),
    "feat.router.upd_latest": "[#22c55e]Already on the latest version (v{current} / remote {remote}).[/]",
    "feat.router.upd_pulling": "[#60a5fa]Safely pulling latest version (git pull --ff-only origin main)...[/]",
    "feat.router.plan_inactive": "[#94a3b8]Not currently in plan mode. Usage: `/plan <task>` (read-only planning, no file edits)[/]",
    "feat.router.plan_status_body": (
        "Objective: {objective}\n"
        "Plan generated: {generated}\n"
        "Actions: `/plan run` (execute) · `/plan goal [--verify \"cmd\"]` (autonomous loop) · `/plan off` (exit)"
    ),
    "feat.router.plan_yes": "Yes",
    "feat.router.plan_no": "No",
    "feat.router.plan_title": "[bold #60a5fa]/plan Mode[/]",
    "feat.router.plan_off": "[#94a3b8]Exited /plan mode.[/]",
    "feat.router.plan_no_plan": "[#eab308]No plan generated yet. Run `/plan <task>` first.[/]",
    "feat.router.plan_exec": "[#22c55e]Plan approved; executing step by step...[/]",
    "feat.router.plan_start": "[#60a5fa]Entering read-only /plan mode; generating implementation plan (no files will be modified)...[/]",
    "feat.router.plan_recorded": "[#22c55e]Plan recorded.[/] Type `/plan run` to execute now, `/plan goal --verify \"pytest\"` for an autonomous loop, or `/plan off` to cancel.",
    "feat.router.goal_help_body": (
        "Usage:\n"
        "  [bold #60a5fa]/goal <objective>[/] [--verify \"pytest\"] [--max 12] [--cooldown 3] [--min-quota 10] [--no-checkpoint]\n"
        "  [bold #60a5fa]/goal list[/]             List goal history\n"
        "  [bold #60a5fa]/goal status [id][/]      Show latest or specific goal status\n"
        "  [bold #60a5fa]/goal resume [id][/]      Resume a paused/interrupted goal\n"
        "\nMid-flight steering: create/edit `STEERING.md` in your project; injected on the next turn.\n"
        "Safety guards: 3s turn cooldown, 12-turn cap, auto-pause when web quota <=10%."
    ),
    "feat.router.goal_help_title": "[bold #c084fc]/goal Autonomous Loop[/]",
    "feat.router.goal_list_empty": "[#94a3b8]No goal records yet.[/]",
    "feat.router.goal_list_title": "Goal History (goals/)",
    "feat.router.goal_not_found": "[#94a3b8]No matching goal record found.[/]",
    "feat.router.goal_none": "(none)",
    "feat.router.goal_status_body": (
        "ID: {goal_id}\n"
        "Status: {status}  ·  Turns: {turns}/{max_turns}  ·  Handoffs: {handoffs}\n"
        "Verify cmd: {verify_cmd}  ·  Snapshot: {checkpoint_id}\n"
        "Objective: {objective}\n"
        "Stop reason: {stop_reason}"
    ),
    "feat.router.goal_status_title": "[bold #c084fc]Goal Status: {goal_id}[/]",
    "feat.router.goal_no_resumable": "[#eab308]No resumable goal found (check `/goal list`).[/]",
    "feat.router.goal_extended_turns": "[#60a5fa]Max turns reached; auto-extended limit to {max_turns} turns for this resume.[/]",
    "feat.router.goal_resuming": "[#22c55e]Resuming goal {goal_id} (turn {turn})...[/]",
    "feat.router.goal_need_objective": "[#eab308]Please provide a clear objective, e.g.: `/goal Fix login unit tests --verify \"pytest\"`[/]",
    # Server
    "srv.history.empty": "No history conversations found in the left sidebar (ensure you are signed into `https://gemini.google.com/app` with at least one chat).",
    "srv.history.list_header": "**Recent Gemini Web Conversations:**\n",
    "srv.history.current_mark": " *(current)*",
    "srv.history.list_footer": "\nType `/history <number>` (e.g. `/history 2`) or `/resume <keyword>` to switch and continue.",
    "srv.history.list_err": "Failed to fetch conversation list: `{exc}`",
    "srv.history.switched": "Switched to conversation: **{title}**\n\nSend a message to continue in this conversation.",
    "srv.history.not_found": "matching conversation not found",
    "srv.history.switch_err": "Failed to switch conversation: {err}",
    "srv.ext.reload_timeout": "Extension reload request failed or timed out: {exc} (you can refresh manually in edge://extensions)",
    "srv.ext.reload_wait": "Extension reload triggered, but reconnection was not detected within 10s; wait a few seconds or check the extensions page.",
    "srv.browser.no_proc": "No matching Gemini browser process found for the active profile.",
    "srv.browser.mac_accessibility": "macOS Accessibility permission required: enable your terminal (Terminal / iTerm2) or Python in System Settings -> Privacy & Security -> Accessibility, then retry.",
    "srv.browser.mac_automation": "macOS Automation permission required: allow your terminal (Terminal / iTerm2) or Python to control System Events in System Settings -> Privacy & Security -> Automation, then retry.",
    "srv.browser.mac_no_gui": "No controllable GUI browser process found in System Events.",
    "srv.browser.mac_no_window": "Dedicated browser process is running, but no controllable visible window was found (it may still be starting or all windows were closed).",
}
