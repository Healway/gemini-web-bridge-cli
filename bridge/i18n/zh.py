"""Chinese (zh) locale strings for Gemini Web Bridge CLI."""

from __future__ import annotations

from typing import Dict

MESSAGES: Dict[str, str] = {
    # Slash commands
    "cmd.goal": "启动自主长任务闭环 (/goal <目标> [--verify \"命令\"] [--max 12] | status | list | resume)",
    "cmd.plan": "只读规划模式 (/plan <任务> 产出方案 -> /plan run 执行 或 /plan goal 转长任务)",
    "cmd.review": "一键审查当前 Git 未提交改动 (/review [关注重点])",
    "cmd.checkpoint": "Git 安全快照管理 (/checkpoint save [备注] | list | restore <id>)",
    "cmd.init": "扫描当前项目生成 GEMINI.md 持久记忆文件 (/init [--force])",
    "cmd.memory": "查看或开关当前目录 GEMINI.md/AGENTS.md 自动注入 (/memory [on|off])",
    "cmd.commands": "列出当前加载的自定义斜杠命令 (.gemini-bridge/commands/*.md)",
    "cmd.reload": "一键热重载浏览器扩展 (无需打开 edge://extensions)",
    "cmd.update": "检查并安全升级至最新版，保留登录态与配置 (/update [--check])",
    "cmd.history": "列出或切换历史会话 (/history 查看列表，/history 2 切到第2条)",
    "cmd.browser": "显示或隐藏后台 Gemini 网页窗口",
    "cmd.ui": "唤起伴生小窗控制面板 (账号/额度/媒体/网页显隐)",
    "cmd.trace": "查看完整思考轨迹浮层 (Ctrl+T，支持←/→翻轮) · 切换显示 (F2)",
    "cmd.mode_task": "切换为 Task 自主任务模式",
    "cmd.mode_chat": "切换为 Chat 默认对话模式",
    "cmd.think": "查看或切换思考深度 (/think low | medium | high)",
    "cmd.model": "列出或切换网页端模型 (如 /model Auto, /model Everyday help)",
    "cmd.usage": "同步官方 Gemini Web 配额 (Usage limits) 与本地账本",
    "cmd.new": "在网页端新建空白对话并清零上下文计数",
    "cmd.handoff": "总结压缩当前会话 -> 存盘 handoffs/ -> 自动开新对话续接",
    "cmd.resume": "切换到指定历史会话 (同 /history，如 /resume 1 或关键词)",
    "cmd.web": "绕过 MCP，使用原生 Google Search 并保留引用链接",
    "cmd.raw": "仅本轮跳过 @MCP 自动前缀",
    "cmd.mcp": "仅本轮强制附加 @MCP 前缀（使用 /ui 中配置的 App 名称）",
    "cmd.status": "查看桥接、模型、思考深度、配额与 Always Allow 状态",
    "cmd.lang": "查看或切换 CLI 界面语言 (/lang en | /lang zh)",
    "cmd.clear": "清屏并重绘顶部标题",
    "cmd.help": "显示全部快捷键与命令帮助",
    "cmd.exit": "退出 CLI 并自动关闭桥接与后台浏览器进程",
    # CLI Banner & Hints
    "cli.banner.hints": "Type / menu  ·  ? 新手提示  ·  Ctrl+T 轨迹  ·  F2/Ctrl+O 隐藏  ·  Enter 发送",
    "cli.banner.update_available": "  [bold #22c55e]✦ 发现新版本 v{latest}[/] [#94a3b8]（当前 v{current}）· 输入 [/][bold #60a5fa]/update[/][#94a3b8] 安全升级[/]",
    "cli.banner.ext_outdated": "  [bold #eab308]⚠ 浏览器扩展版本 ({ext_version}) 低于要求 (v{min_version})[/][#94a3b8] · 输入 [/][bold #60a5fa]/reload[/][#94a3b8] 一键热重载扩展（或在 edge://extensions 点刷新）[/]",
    # CLI Help
    "cli.help.quick_start_header": "新手 4 步速览 / Beginner Quick Start\n",
    "cli.help.step1_prefix": "  1. 首次启动输入 ",
    "cli.help.step1_mid": " 唤出网页 → 登录 Google 并在扩展页加载 ",
    "cli.help.step1_mid2": "（已内置桥接+自动允许）→ 再输 ",
    "cli.help.step1_end": " 隐藏。\n",
    "cli.help.step2_prefix": "  2. 无需配置 MCP 即可直接对话、Task 自主模式、",
    "cli.help.step2_mid1": " 联网、",
    "cli.help.step2_mid2": " 传图（支持 macOS 拖拽路径）、",
    "cli.help.step2_end": " 切历史。\n",
    "cli.help.step3_prefix": "  3. (可选) 让 Gemini 操作本机文件/终端：输入 ",
    "cli.help.step3_mid": " 绑定任意网页端 MCP（推荐单机 ",
    "cli.help.step3_end": "，不锁定单一工具）。\n",
    "cli.help.step4_prefix": "  4. 常用快捷键：",
    "cli.help.sc_trace": " 查看思考轨迹（←/→ 翻轮） · ",
    "cli.help.sc_hide": " 隐藏/切换轨迹 · ",
    "cli.help.sc_abort": " 强行打断 · ",
    "cli.help.sc_newline": " 换行",
    "cli.help.panel_title": "[bold #60a5fa]? 使用指南 / Quick Guide[/]",
    "cli.help.table_title": "核心功能指令 (输入 / 自动弹出菜单)",
    "cli.help.col_command": "Command",
    "cli.help.col_description": "Description",
    "cli.help.mention_file": "注入本地源码文件上下文 (无需 MCP，含空格请加引号)",
    "cli.help.mention_git": "注入当前仓库 git status + git diff 上下文 (无需 MCP)",
    "cli.help.mention_img": "附加本地图片 (含空格加引号，如 @img:\"D:\\a b\\1.png\" 或 @img:\"/Users/you/a b/1.png\")",
    "cli.help.mention_video": "附加本地视频 (.mp4/.webm，≤25 MB，如 @video:\"D:\\clips\\demo.mp4\"；@media: 通用)",
    "cli.help.mention_q": "随时呼出本新手指南与核心指令提示框",
    # CLI Status Bar
    "cli.status.offline_html": " <style fg='#ef4444'><b>● 网页桥离线</b></style> <style fg='#94a3b8'>(请运行 一键启动-Gemini网页CLI 或 ./scripts/mac/launch-all.sh)</style> ",
    "cli.status.offline_ansi": "● 网页桥离线",
    "cli.status.ext_disconnected": "● 扩展未连",
    "cli.status.generating": "● 生成中",
    "cli.status.connected": "● 网页桥",
    "cli.status.quota_cur": "网页余 {pct}%",
    "cli.status.quota_wk": "周余 {pct}%",
    "cli.status.quota_pending": "网页余 待同步(/usage)",
    "cli.status.context": "上下文 {turns}轮/{pct}%",
    # CLI Trace & Streaming
    "cli.trace.none_expandable": "[#64748b]当前暂无可展开的思考轨迹。[/]",
    "cli.trace.none_session": "[#64748b]当前会话暂无可展开的思考轨迹。[/]",
    "cli.trace.none_viewable": "[#64748b]当前暂无可查看的思考轨迹。[/]",
    "cli.trace.hint_collapse": "Ctrl+T 折叠 · F2 隐藏/切换",
    "cli.trace.hint_expand": "Ctrl+T 展开 · F2 隐藏/切换",
    "cli.trace.overlay_nav": "  [←/→ 切换轮次 {pos}/{total}]",
    "cli.trace.overlay_title": "Thinking Trajectory · 第 {turn_no} 轮",
    "cli.trace.overlay_footer": "←/→ 切换其他问题的思考轨迹  ·  按 Ctrl+T / Esc / Enter / q 返回原视角...",
    "cli.trace.mode_collapsed_f2": "[#94a3b8]思考轨迹模式：agy 单行折叠滚动 (F2 切换)[/]",
    "cli.trace.mode_hidden_f2": "[#94a3b8]思考轨迹模式：已隐藏，仅输出正文 (F2 切换)[/]",
    "cli.trace.mode_expanded_f2": "[#60a5fa]思考轨迹模式：默认全部展开 (F2 切换)[/]",
    "cli.trace.mode_collapsed_ctrlo": "[#94a3b8]思考轨迹模式：agy 单行折叠滚动 (Ctrl+O 切换)[/]",
    "cli.trace.mode_hidden_ctrlo": "[#94a3b8]思考轨迹模式：已隐藏，仅输出正文 (Ctrl+O 切换)[/]",
    "cli.trace.mode_expanded_ctrlo": "[#60a5fa]思考轨迹模式：默认全部展开 (Ctrl+O 切换)[/]",
    "cli.trace.switched_on": "[#60a5fa]思考轨迹已切换为：默认全部展开[/]",
    "cli.trace.switched_off": "[#94a3b8]思考轨迹已切换为：agy 折叠单行滚动（按 Ctrl+T 或 /trace 展开）[/]",
    "cli.trace.switched_hide": "[#94a3b8]已关闭思考轨迹显示（仅输出正文；随时可按 Ctrl+O 或 /trace off 恢复）[/]",
    "cli.stream.aborted": "\n[#eab308][已强行打断本轮生成][/]",
    # CLI Companion UI, Browser Window, Exit, /lang
    "cli.ui.opened": "[#22c55e]已唤起伴生小窗 ({url})[/]",
    "cli.ui.failed": "[bold #ef4444]唤起伴生小窗失败:[/] {exc}",
    "cli.ui.failed_manual": "[bold #ef4444]唤起伴生小窗失败:[/] {exc}\n[#94a3b8]手动打开 {url}[/]",
    "cli.ui.missing_ps1": "[bold #ef4444]找不到 Open-Companion.ps1[/]",
    "cli.browser.hidden": "[#94a3b8]已将 Gemini 网页窗口隐藏到后台[/]",
    "cli.browser.shown": "[#60a5fa]已将后台 Gemini 网页窗口显示到桌面[/]",
    "cli.browser.not_found": "[#eab308]未找到可切换的专用 Gemini 浏览器窗口[/]",
    "cli.browser.failed": "[bold #ef4444]切换网页窗口失败:[/] {exc}",
    "cli.exit.stopping": "[#64748b]正在关闭桥接与后台浏览器进程...[/]",
    "cli.lang.current": "[#60a5fa]当前界面语言:[/] [bold]{lang}[/]  ·  可选: {available}  ·  用法: `/lang <代码>`",
    "cli.lang.switched": "[#22c55e]界面语言已切换为:[/] [bold]{lang}[/]",
    "cli.lang.unsupported": "[#eab308]不支持的语言 `{lang}`。可选: {available}[/]",
    # Features: Custom commands
    "feat.custom_cmd.default_desc": "自定义命令 ({name})",
    # Features: Context inject
    "feat.ctx.file_not_found": "@file 未找到文件: {path}",
    "feat.ctx.file_read_failed": "@file 读取失败 ({path}): {exc}",
    "feat.ctx.file_binary_skipped": "@file 跳过二进制文件: {path}",
    "feat.ctx.git_skipped": "@git 跳过: {reason}",
    # Features: Memory
    "feat.memory.exists": "{name} 已存在，如需覆盖请使用 `/init --force`",
    "feat.memory.generated": "已生成项目记忆文件: {path}",
    # Features: Checkpoint & Review
    "feat.cp.not_git_create": "当前目录不是 Git 仓库，无法创建 /checkpoint 快照。",
    "feat.cp.no_initial_commit": "Git 仓库尚无初始提交，无法创建快照: {err}",
    "feat.cp.ref_failed": "保存快照引用失败: {err}",
    "feat.cp.created": "已创建快照 `{id}` ({sha})",
    "feat.cp.not_git_list": "当前目录不是 Git 仓库。",
    "feat.cp.not_git_restore": "当前目录不是 Git 仓库，无法回滚。",
    "feat.cp.not_found": "未找到快照 `{id}`，请先用 `/checkpoint list` 查看。",
    "feat.cp.reset_failed": "重置工作区失败: {err}",
    "feat.cp.apply_failed": "恢复快照差异失败: {err}",
    "feat.cp.restored": "已回滚到快照 `{id}` ({sha})",
    "feat.review.no_changes": "当前工作区没有未提交的跟踪文件改动，无需 /review。",
    "feat.review.focus_line": "\n重点审查方向: {focus}\n",
    "feat.review.prompt_body": (
        "请对下面当前 Git 工作区的未提交改动做一次严谨的代码审查（只分析与给建议，不要直接修改文件）：\n"
        "1. **严重缺陷 / Bug / 回归风险**（标出具体文件名和问题点）\n"
        "2. **边界条件、错误处理与安全隐患**\n"
        "3. **可维护性与测试覆盖建议**\n"
        "4. **最终结论**：可提交 / 建议修改后再提交\n"
        "{focus_line}\n---\n{git_ctx}"
    ),
    # Features: Goal Runner
    "feat.goal.checkpoint_ok": "[#22c55e]安全快照:[/] {msg}",
    "feat.goal.checkpoint_skip": "[#64748b]跳过安全快照: {msg}[/]",
    "feat.goal.quota_pause_reason": "官方网页剩余配额 ({rem_pct}%) <= 保护阈值 ({min_pct}%)，已自动暂停。",
    "feat.goal.quota_pause_log": "[bold #eab308]{reason}[/] 可稍后使用 `/goal resume {goal_id}` 续跑。",
    "feat.goal.auto_handoff_start": "[#eab308]上下文占用 {ctx_pct}%，正在自动触发 /handoff 滚存新会话...[/]",
    "feat.goal.auto_handoff_ok": "[#22c55e]自动 Handoff 完成 (#{count}):[/] {msg}",
    "feat.goal.auto_handoff_fail": "[#eab308]自动 Handoff 未成功 ({msg})，继续当前会话。[/]",
    "feat.goal.steering_injected": "[#60a5fa]检测到 STEERING.md 更新，已注入本轮指令。[/]",
    "feat.goal.ctrl_c_reason": "用户通过 Ctrl+C 暂停了长任务。",
    "feat.goal.ctrl_c_log": "[#eab308]已暂停并保存进度。随时使用 `/goal resume {goal_id}` 续跑。[/]",
    "feat.goal.consecutive_err_reason": "连续失败 {count} 次，已触发熔断停止。",
    "feat.goal.blocked_default": "模型请求人工介入",
    "feat.goal.blocked_reason": "模型报告阻塞: {reason}",
    "feat.goal.blocked_log": "[bold #eab308]Goal 已暂停（需人工介入）:[/] {reason}",
    "feat.goal.verifying": "[#60a5fa]模型声明完成，正在运行本地验收命令:[/] `{cmd}`",
    "feat.goal.verify_ok_reason": "目标已完成并通过本地验收命令。",
    "feat.goal.verify_ok_log": "[bold #22c55e]✓ Goal {goal_id} 完成并通过验收！[/]",
    "feat.goal.verify_fail_log": "[bold #eab308]✗ 验收失败 (exit {rc})，已驳回完成声明并喂回下一轮修复。[/]",
    "feat.goal.done_reason": "目标已完成。",
    "feat.goal.done_log": "[bold #22c55e]✓ Goal {goal_id} 已完成！[/]",
    "feat.goal.cooldown_ctrl_c_reason": "用户在轮间冷却期间按 Ctrl+C 暂停。",
    "feat.goal.max_turns_reason": "已达到最大轮数上限 ({max_turns} 轮)，任务自动暂停。",
    "feat.goal.max_turns_log": "[bold #eab308]{reason}[/] 如需继续可调高轮数或运行 `/goal resume {goal_id}`。",
    # Features: Updater
    "feat.updater.not_git": (
        "当前目录不是 Git 仓库，无法自动拉取更新。请前往 {url} 下载最新版，"
        "覆盖代码时保留 profiles/、config.json 与 secrets.json 即可。"
    ),
    "feat.updater.git_status_err": "检查 Git 状态失败: {err}",
    "feat.updater.dirty_tree": (
        "检测到本地已修改的受追踪文件，为防止覆盖你的改动已中止升级。\n"
        "请先执行 `git stash` 暂存本地改动后再运行 `/update`。"
    ),
    "feat.updater.rev_parse_err": "无法读取当前 Git 版本: {err}",
    "feat.updater.fetch_err": "拉取远端更新失败: {err}",
    "feat.updater.pull_err": (
        "快速前进合并 (git pull --ff-only) 失败: {err}\n"
        "你的本地分支可能与远端分叉，请手动合并后再试。"
    ),
    "feat.updater.up_to_date": "当前已是最新版本 ({commit})，无需更新。",
    "feat.updater.pip_err": (
        "代码已更新至 {commit}，但依赖安装失败: {err}\n"
        "请手动执行 `pip install -r requirements.txt`。"
    ),
    "feat.updater.done_header": "升级完成！{old} -> {new}（共更新 {count} 个文件）",
    "feat.updater.done_preserved": "已完整保留你的 profiles/、config.json、secrets.json、goals/ 与 handoffs/。",
    "feat.updater.done_deps": "已自动同步更新 Python 依赖 (requirements.txt)。",
    "feat.updater.done_ext": "注意：本次更新包含浏览器扩展 (extension/) 改动，输入 /reload 即可在 CLI 内一键热重载（或在 edge://extensions 点刷新）。",
    "feat.updater.done_restart": "请输入 /exit 退出并重新启动 CLI 以加载新版本。",
    # Features: Router
    "feat.router.custom_prefix": "[自定义] {desc}",
    "feat.router.ctx_attached": "[#64748b]已附加本地上下文: {tags}[/]",
    "feat.router.mem_loaded": "[#64748b]已加载项目记忆: {name}[/]",
    "feat.router.mem_on": "[#22c55e]已开启项目记忆自动注入（下次新对话首轮生效）。[/]",
    "feat.router.mem_off": "[#94a3b8]已关闭项目记忆自动注入。[/]",
    "feat.router.mem_status_on": "开启",
    "feat.router.mem_status_off": "关闭",
    "feat.router.mem_not_found": "未检测到 GEMINI.md / AGENTS.md（可用 /init 生成）",
    "feat.router.mem_info": "[#60a5fa]项目记忆注入:[/] {status}  ·  当前文件: {found}",
    "feat.router.no_custom_cmds": (
        "[#94a3b8]暂无自定义命令。可在当前项目创建 `.gemini-bridge/commands/<名称>.md`（支持 `$ARGUMENTS` 占位符），"
        "输入 `/` 即自动出现在补全菜单中。[/]"
    ),
    "feat.router.custom_cmds_title": "已加载的自定义斜杠命令",
    "feat.router.col_command": "Command",
    "feat.router.col_description": "Description",
    "feat.router.col_source": "Source",
    "feat.router.review_sending": "[#60a5fa]正在将当前 Git 未提交 Diff 送入 Gemini 进行代码审查...[/]",
    "feat.router.exec_custom": "[#64748b]执行自定义命令 {slash} ({filename})[/]",
    "feat.router.cp_restore_usage": "[#eab308]用法: /checkpoint restore <snapshot_id>（先用 /checkpoint list 查看）[/]",
    "feat.router.cp_empty": "[#94a3b8]暂无快照。使用 `/checkpoint save [备注]` 创建一个安全快照。[/]",
    "feat.router.cp_title": "Git 安全快照列表 (/checkpoint restore <ID> 回滚)",
    "feat.router.reload_not_ready": "[#eab308]桥接客户端未就绪，请稍后重试或手动在 edge://extensions 点击刷新。[/]",
    "feat.router.reload_sending": "[#60a5fa]正在向浏览器扩展发送热重载指令 (chrome.runtime.reload)...[/]",
    "feat.router.reload_no_ext": "[#eab308]当前未检测到已连接的浏览器扩展，请先确认专用浏览器已打开并登录 Gemini。[/]",
    "feat.router.reload_ok": "[bold #22c55e]✓ 浏览器扩展已热重载并重连 ({old_v} -> {new_v})[/]",
    "feat.router.reload_sent": "已发送重载指令，等待扩展重新连接。",
    "feat.router.reload_http_err": "扩展热重载失败 (HTTP {code})",
    "feat.router.reload_exc": "[#eab308]扩展热重载失败: {exc}（可手动在 edge://extensions 点击刷新）[/]",
    "feat.router.upd_checking": "[#60a5fa]正在检查 GitHub 最新版本（当前 v{version}）...[/]",
    "feat.router.upd_disabled": "[#94a3b8]版本检查已关闭（config.json 中 check_updates=false 或设置了 GWB_NO_UPDATE_CHECK=1）。[/]",
    "feat.router.upd_err": "[#eab308]无法连接 GitHub Releases 检查更新: {err}[/]",
    "feat.router.upd_available": (
        "[bold #22c55e]✦ 发现新版本 v{latest}[/] [#94a3b8]（当前 v{current}）[/]\n"
        "[#94a3b8]更新日志: {url}[/]\n"
        "[#60a5fa]输入 /update 即可安全拉取更新（100% 保留 profiles/、config.json 与 secrets.json）。[/]"
    ),
    "feat.router.upd_latest": "[#22c55e]当前已是最新版本 (v{current} / 远端 {remote})。[/]",
    "feat.router.upd_pulling": "[#60a5fa]正在安全拉取最新版本 (git pull --ff-only origin main)...[/]",
    "feat.router.plan_inactive": "[#94a3b8]当前未处于规划模式。用法: `/plan <任务描述>`（只读出方案，不改文件）[/]",
    "feat.router.plan_status_body": (
        "目标: {objective}\n"
        "方案已生成: {generated}\n"
        "可用操作: `/plan run`（按方案执行） · `/plan goal [--verify \"命令\"]`（转长任务闭环） · `/plan off`（退出）"
    ),
    "feat.router.plan_yes": "是",
    "feat.router.plan_no": "否",
    "feat.router.plan_title": "[bold #60a5fa]/plan 规划模式[/]",
    "feat.router.plan_off": "[#94a3b8]已退出 /plan 规划模式。[/]",
    "feat.router.plan_no_plan": "[#eab308]还没有已生成的方案，请先运行 `/plan <任务描述>`。[/]",
    "feat.router.plan_exec": "[#22c55e]已确认方案，正在按计划执行...[/]",
    "feat.router.plan_start": "[#60a5fa]进入只读 /plan 模式，正在生成实现方案（不会修改文件）...[/]",
    "feat.router.plan_recorded": "[#22c55e]方案已记录。[/] 输入 `/plan run` 立即执行，或 `/plan goal --verify \"pytest\"` 转入自主长任务闭环，或 `/plan off` 取消。",
    "feat.router.goal_help_body": (
        "用法:\n"
        "  [bold #60a5fa]/goal <目标描述>[/] [--verify \"pytest\"] [--max 12] [--cooldown 3] [--min-quota 10] [--no-checkpoint]\n"
        "  [bold #60a5fa]/goal list[/]             查看历史长任务记录\n"
        "  [bold #60a5fa]/goal status [id][/]      查看最近或指定长任务状态\n"
        "  [bold #60a5fa]/goal resume [id][/]      从断点续跑已暂停/中断的长任务\n"
        "\n中途纠偏: 在当前项目新建/修改 `STEERING.md`，下一轮自动注入。\n"
        "安全提示: 默认内置 3 秒轮间冷却、12 轮上限、官方配额 ≤10% 自动暂停，避免高频触发网页风控。"
    ),
    "feat.router.goal_help_title": "[bold #c084fc]/goal 自主长任务闭环[/]",
    "feat.router.goal_list_empty": "[#94a3b8]暂无长任务记录。[/]",
    "feat.router.goal_list_title": "长任务记录 (goals/)",
    "feat.router.goal_not_found": "[#94a3b8]未找到对应的长任务记录。[/]",
    "feat.router.goal_none": "(无)",
    "feat.router.goal_status_body": (
        "ID: {goal_id}\n"
        "状态: {status}  ·  轮数: {turns}/{max_turns}  ·  Handoff次数: {handoffs}\n"
        "验收命令: {verify_cmd}  ·  快照: {checkpoint_id}\n"
        "目标: {objective}\n"
        "停止原因: {stop_reason}"
    ),
    "feat.router.goal_status_title": "[bold #c084fc]Goal 状态: {goal_id}[/]",
    "feat.router.goal_no_resumable": "[#eab308]没有可续跑的长任务（可用 `/goal list` 查看）。[/]",
    "feat.router.goal_extended_turns": "[#60a5fa]原轮数上限已满，本次续跑自动扩展上限至 {max_turns} 轮。[/]",
    "feat.router.goal_resuming": "[#22c55e]正在续跑长任务 {goal_id}（当前第 {turn} 轮）...[/]",
    "feat.router.goal_need_objective": "[#eab308]请提供明确的目标描述，例如: `/goal 修复登录单测 --verify \"pytest\"`[/]",
    # Server
    "srv.history.empty": "未在左侧边栏找到历史会话（请确认已登录 `https://gemini.google.com/app` 且至少有一条历史对话）。",
    "srv.history.list_header": "**Gemini 网页端最近历史会话：**\n",
    "srv.history.current_mark": " *(当前)*",
    "srv.history.list_footer": "\n输入 `/history <序号>`（例如 `/history 2`）或 `/resume <关键词>` 即可切换并续接该历史会话。",
    "srv.history.list_err": "获取历史会话列表失败: `{exc}`",
    "srv.history.switched": "已切换到历史会话：**{title}**\n\n接下来直接输入消息即可在该历史会话中继续对话。",
    "srv.history.not_found": "未找到匹配会话",
    "srv.history.switch_err": "切换历史会话失败：{err}",
    "srv.ext.reload_timeout": "扩展重载请求失败或超时: {exc}（可手动在 edge://extensions 点击刷新）",
    "srv.ext.reload_wait": "已触发扩展重载，但 10 秒内尚未检测到重连；请稍等数秒或检查扩展页。",
    "srv.browser.no_proc": "未找到当前账号对应的专用 Gemini 浏览器进程。(No matching Gemini browser process found.)",
    "srv.browser.mac_accessibility": "macOS 辅助功能权限未授权：请在「系统设置 -> 隐私与安全性 -> 辅助功能」中勾选当前终端（Terminal / iTerm2）或 Python 后重试。",
    "srv.browser.mac_automation": "macOS 自动化权限未授权：请在「系统设置 -> 隐私与安全性 -> 自动化」中允许当前终端（Terminal / iTerm2）或 Python 控制 System Events 后重试。",
    "srv.browser.mac_no_gui": "未在 System Events 中找到对应的专用浏览器图形进程。(No controllable GUI browser process found.)",
    "srv.browser.mac_no_window": "专用浏览器进程正在运行，但当前没有可控制的可见窗口（可能仍在启动中或已关闭全部窗口）。(Browser process is running, but no controllable window was found.)",
}
