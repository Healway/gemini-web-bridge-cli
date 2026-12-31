<p align="right">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

# Gemini Web Bridge CLI

<p align="left">
  <a href="https://github.com/Krittof/gemini-web-bridge-cli/releases/latest"><img src="https://img.shields.io/github/v/release/Krittof/gemini-web-bridge-cli?color=2563eb&label=Release" alt="Latest Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22c55e" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20macOS-0ea5e9" alt="Windows 10/11 | macOS" />
  <img src="https://img.shields.io/badge/Python-3.10%2B-3b82f6" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/OpenAI%20API-127.0.0.1%20Local-8b5cf6" alt="OpenAI Local Adapter" />
  <img src="https://img.shields.io/badge/No%20Cookie%20Scraping-Not%20a%20Reverse%20Proxy-14b8a6" alt="Not a Reverse Proxy" />
</p>

> 把你的 **Gemini 网页端订阅**（`https://gemini.google.com/app`）变成现代化、零 API 额外计费的本地终端 CLI —— 原生支持 **`/goal` 长任务闭环**、**Task 自主任务模式**、**思考轨迹查看**、**One-Dark 语法高亮流式输出**、**彻底隐身的后台浏览器**、**本机 OpenAI 兼容适配** 与 **可插拔任意 MCP 工具**。

---

## 新用户一键部署（独立指令框）

> [!TIP]
> **AI Agent 一句话部署（推荐，兼容严格安全策略）** — 直接复制下面整段发给 Claude Code / Codex / Cursor / Antigravity 等任意编程 Agent，自动完成克隆、装依赖、建桌面快捷方式并跑通测试：

```text
请把开源项目 https://github.com/Krittof/gemini-web-bridge-cli.git 克隆到我指定的本地目录，先查看对应系统的安装脚本（Windows 看 Install.ps1，macOS 看 install.sh）和 requirements.txt 确认安全后，按我的操作系统运行 .\Install.ps1 -CreateDesktopShortcut（Windows）或 ./install.sh --create-desktop-shortcut（macOS）创建本地虚拟环境与桌面快捷方式，再运行 pytest 确认测试通过；完成后只需把首次启动桌面 Gemini-Web-CLI 快捷方式后的 3 步操作说明发给我即可（无需你启动浏览器、登录 Google 账号或操作浏览器扩展，那些由我自己手动完成）。
```

**不想用 AI Agent？终端一行直接安装：**
- **Windows（PowerShell）**：
```powershell
git clone https://github.com/Krittof/gemini-web-bridge-cli.git; cd gemini-web-bridge-cli; powershell -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1 -CreateDesktopShortcut
```
- **macOS（终端）**：
```bash
git clone https://github.com/Krittof/gemini-web-bridge-cli.git && cd gemini-web-bridge-cli && ./install.sh --create-desktop-shortcut
```
安装完成后，直接**双击桌面生成的 `Gemini-Web-CLI`** 图标即可使用。

---

## 老用户一键更新（独立指令框，100% 保留登录态）

> [!NOTE]
> **AI Agent 一句话更新（Windows & macOS 通用）** — 自动停止旧进程、拉取最新代码、同步依赖并跑通测试，绝不改动你的 `profiles/`、`config.json` 与 `secrets.json`：

```text
请在我的本地 gemini-web-bridge-cli 目录中帮我升级到最新版（不要删除或改动 profiles/、config.json、secrets.json）：Windows 请运行 .\Update.ps1（老版本先跑 .\scripts\Stop-All.ps1 再 git pull --ff-only origin main 和 .\venv\Scripts\pip.exe install -r requirements.txt）；macOS 请运行 ./scripts/mac/update.sh（老版本先跑 ./scripts/mac/stop-all.sh 再 git pull --ff-only origin main 和 ./venv/bin/pip install -r requirements.txt）。完成后运行 pytest 验证全部通过，并提醒我若扩展有更新只需在 CLI 内输入 /reload 一键热重载即可（无需你操作浏览器或重新登录）。
```

**直接终端一键更新（在项目目录内运行）：**
- **CLI 内置（v1.3.0+）**：直接输入 **`/update`**（或先输 `/update --check` 检查版本）。
- **Windows（PowerShell）**：
```powershell
# v1.3.0+ 可直接运行 .\Update.ps1；v1.0-v1.2 老版本一行升级：
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Stop-All.ps1; git pull origin main; .\venv\Scripts\pip.exe install -r requirements.txt; .\venv\Scripts\pytest.exe -q
```
- **macOS（终端）**：
```bash
./scripts/mac/update.sh
```
*注：从 v1.3.0 起，CLI 与伴生窗 `/ui` 会在后台做轻量的 24 小时缓存只读版本检查（可在 `config.json` 设 `"check_updates": false` 或环境变量 `GWB_NO_UPDATE_CHECK=1` 彻底关闭）；遇到扩展需要更新时，直接在 CLI 输入 **`/reload`**（或在 `/ui` 提示条点「一键刷新扩展」）即可热重载，无需手动打开 `edge://extensions`。*

---

## 原创与版权声明（无版权风险）

- **100% 原创开源实现**：独立 TUI 客户端（`bridge/cli.py`）、本地 FastAPI 桥接服务（`bridge/server.py`）、SSE/Markdown 解析器（`bridge/gemini_sse.py`）、伴生控制面板（`bridge/static/`）及 MV3 扩展桥接脚本（`bridge-ws.js`、`bridge-dom.js`）均基于通用开源生态（`FastAPI`、`uvicorn`、`httpx`、`rich`、`prompt_toolkit`、`Pygments`）从零原创编写。
- **零闭源依赖**：不包含、不逆向、不分发也不依赖任何第三方闭源 CLI 二进制文件或私有 SDK。
- **MIT 开源协议**：遵循宽松的 [MIT License](LICENSE)，可自由使用、二次开发、分享与商用。*（注：“Gemini”与“Google”为 Google LLC 商标，本项目为独立社区开源的本地桥接工具。）*

---

## 核心优势：榨干网页端额度 × 现代化 CLI 体验

| 核心优势 | 你将获得什么 |
| --- | --- |
| **充分利用网页端订阅额度** | 直接在终端里使用已有的 Google AI Pro / Ultra 网页订阅额度（当前滑动窗口 + 每周限额），**零 API Token 额外计费**；官方 `Usage limits` 每 5 分钟后台静默同步，实时显示在 CLI 底部状态栏。 |
| **保留网页端全部独占能力** | 完整继承普通 API Key 往往缺失或需额外付费的网页端能力：**Task 自主多步任务模式**、**思考深度切换**（`Low` / `Medium` / `High`）、**原生 Google Search 联网引用**（`/web`）、**原生态图片上传与生图自动落盘**（`@img:` & `media/`）、以及 **Gemini 网页端 MCP Connectors**。 |
| **丝滑的本地终端体验** | 零闪烁逐字流式输出、**One-Dark 24-bit 代码块真彩色高亮**、输入 `/` 即刻弹出的指令补全菜单、内置 **`?` 新手速查提示框**、生成期间依然常驻的深色底边栏、`Ctrl+T` 多轮思维轨迹查看层、`F2` 轨迹显示模式切换、以及 **`Ctrl+C` 真打断网页生成**。 |
| **彻底隐身的后台浏览器** | Windows 下通过 `WS_EX_TOOLWINDOW` 将专用浏览器离屏隐藏——**桌面、任务栏、Alt+Tab 全部隐身**，同时保持非最小化状态，**完全不触发 Chromium 后台降频卡顿**；需要时输 `/browser` 秒唤出，关闭 CLI（`/exit` 或点右上角 `X`）自动关闭全部进程。 |
| **完全目录自包含、零污染** | 虚拟环境、账号目录、随机 Token、日志与图片全部隔离在项目文件夹内，绝不修改你日常使用的 Chrome / Edge 配置或系统环境。 |

---

## 各界面展示

### 1. 独立 TUI CLI 主界面
彩色像素徽标、`Task` 默认模式、折叠单行思考摘要、One-Dark 语法高亮代码块，以及生成过程中也常驻不隐藏的深色底栏（实时显示官方剩余额度、上下文占用、当前模型与模式）：

![CLI 主界面](docs/images/cli-main.svg)

### 2. 多轮思维轨迹查看层（`Ctrl+T`）
基于 VT100 备用屏的零复制查看层——按 `Ctrl+T` 展开当前或历史任意一轮的完整思考步骤（`←` / `→` 自由翻轮），按 `Esc` / `Ctrl+T` 返回原聊天界面，**绝不复制记录、绝不跳视角**：

![Ctrl+T 思维轨迹查看层](docs/images/trace-overlay.svg)

### 3. 按需唤起的伴生小窗控制面板（`/ui`）
平时完全隐藏，在 CLI 输入 `/ui` 才会弹出——支持多 Google 账号切换、模型/思考深度/Chat↔Task 模式切换、上下文护栏与自动滚存、官方配额与本地账本、MCP 热切换及图片拖拽上传：

<p align="center">
  <img src="docs/images/companion-panel.svg" alt="伴生小窗控制面板" width="420" />
</p>

---

## 新手零基础上手指南

### 环境要求
- **Windows 10 / 11**（自带 PowerShell 5.1+）或 **macOS**（Apple Silicon / Intel，自带 `bash`/`zsh`）
- **Python 3.10+**（已在 Python 3.12+ 验证）
- **Microsoft Edge**（推荐）或 **Google Chrome**

### 第 1 步：一键安装

**Windows（PowerShell）：**
```powershell
git clone https://github.com/Krittof/gemini-web-bridge-cli.git gemini-web-bridge-cli
cd gemini-web-bridge-cli
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1 -CreateDesktopShortcut
```
`Install.ps1` 会自动创建本地 `venv`、安装 `requirements.txt` 依赖、从 `config.example.json` 生成 `config.json`，并在桌面创建一键启动快捷方式 `Gemini-Web-CLI.lnk`。

**macOS（终端）：**
```bash
git clone https://github.com/Krittof/gemini-web-bridge-cli.git gemini-web-bridge-cli
cd gemini-web-bridge-cli
./install.sh --create-desktop-shortcut
```
该脚本会自动创建 `venv/`、清除启动脚本的 Gatekeeper 隔离属性，并可选在桌面生成 `Gemini-Web-CLI.command` 快捷入口。安装完成后，可运行 `./scripts/mac/launch-all.sh`，或在 Finder 中直接双击 **`启动-Gemini网页CLI.command`**（需要手动停止时双击 **`停止全部.command`**）。

### 第 2 步：首次登录与加载内置扩展（仅需操作一次）
1. **Windows**：双击 **`一键启动-Gemini网页CLI.cmd`**（或桌面快捷方式 `Gemini-Web-CLI.lnk`）。
   **macOS**：运行 **`./scripts/mac/launch-all.sh`** 或在 Finder 中双击 **`启动-Gemini网页CLI.command`**。
2. 在 CLI 中输入 **`/browser`** 回车，把后台专用 Edge / Chrome 窗口显示到桌面。
3. 在打开的 `https://gemini.google.com/app` 页面登录你的 Google 账号。
4. 新标签页访问 **`edge://extensions`**（Chrome 则为 `chrome://extensions`）→ 打开 **开发人员模式** → 点击 **加载解压缩的扩展** → 选择仓库内已经打包好的 **`extension`** 目录。*（该目录已将「网页桥接」与「`Always Allow` 自动点击确认」二合一打包，无需额外安装第二个扩展；仅首次加载一次即永久生效。注：Chrome 137+ 会忽略 `--load-extension`，使用 Chrome 时需手动加载一次。）*
5. 切回 CLI 再输一次 **`/browser`**，网页窗口会立刻隐身回后台全速待命。
   - **macOS 权限与 Dock 行为说明**：macOS 下 `/browser` 显隐通过 AppleScript（`System Events`）按专用浏览器 PID 精准控制（隐藏后窗口不可见，但 Dock 图标会按 macOS 机制保留）。若首次调用提示权限不足，请在 **系统设置 → 隐私与安全性 → 辅助功能 / 自动化** 中授权当前终端（`Terminal` / `iTerm2`）或 `Python` 控制 `System Events`。
   - **macOS 终端快捷键与拖拽提示**：切换轨迹模式推荐用 `Ctrl+O`（或 `Fn+F2`）；多行换行支持 `Option+Enter` / `Esc+Enter` / `Ctrl+J`；输入 `@img:` 或 `@file:` 后可直接从 Finder 拖入文件或图片（自动解析 `\ ` 转义空格）。

### 第 3 步：立刻开始使用（无需 MCP 即可开箱即用）
- **零额外配置即可享受全部基础与进阶能力**：默认 `Task` 自主模式、思考深度切换、`/web` 联网带引用、`/history` 切换历史会话、`/handoff` 长会话滚存、`@img:` 本地图片上传、实时官方额度监控。
- **内置 `?` 提示框 & `/` 补全菜单**：忘了指令时，在 `❯ ` 下直接敲一个 **`?`**（或 `/help`）回车即可弹出新手速查框；敲 **`/`** 会立即弹出最常用的 10 条指令菜单。

```text
╭─ ? 使用指南 / Quick Guide ───────────────────────────────────────────────────╮
│ 新手 4 步速览 / Beginner Quick Start                                         │
│   1. 首次启动输入 /browser 唤出网页 → 登录 Google 并加载 extension/ → 隐藏   │
│   2. 无需配置 MCP 即可直接对话、Task 模式、/web 联网、@img: 传图、/history   │
│   3. (可选) 输入 /ui 绑定任意网页端 MCP（推荐单机 local-shell-mcp）          │
│   4. 快捷键：Ctrl+T 轨迹（←/→ 翻轮） · F2 隐藏 · Ctrl+C 打断 · Alt+Enter 换行│
╰──────────────────────────────────────────────────────────────────────────────╯
```

### 第 4 步（可选进阶）：接入 MCP 工具，让 Gemini 直接读写本机文件与执行命令
如果你想让它像 Claude Code / Cursor CLI 一样真正操作本地代码与终端，直接看下方 **[连接 MCP 工具（默认推荐备选：单机不组网 `local-shell-mcp`）](#mcp-setup)** —— 推荐用 `local-shell-mcp`（LSM）作为开箱首选，但完全不锁定它，随时可换成 GitHub MCP 或任意其他网页端 MCP 工具。

---

## 核心功能指令与快捷键速查

| 指令 / 快捷键 | 分类 | 功能说明 |
| --- | --- | --- |
| **`/goal <目标>`** | 长任务 | 启动多轮自主长任务闭环（支持 `--verify "<命令>"` 证据验收、`--max N`、自动 `/handoff`、配额低水位暂停、`STEERING.md` 中途纠偏、`/goal resume` 断点续跑） |
| **`/plan <任务>`** | 规划 | 只读规划模式：先输出编号实现方案不改文件；确认后输 `/plan run` 执行，或 `/plan goal` 直接转入 `/goal` 闭环 |
| **`/review [重点]`** | 审查 | 一键抓取当前 Git 未提交 Diff 送入 Gemini 进行代码审查 |
| **`/checkpoint`** | 快照 | 非侵入 Git 安全快照管理（`/checkpoint save [备注]`、`list`、`restore <id>`）；`/goal` 启动前默认自动打快照 |
| **`/init`** / **`/memory`** | 记忆 | `/init` 扫描仓库生成 `GEMINI.md`；新会话首轮自动加载 `GEMINI.md`/`AGENTS.md`（可用 `/memory on\|off` 开关） |
| **`/commands`** | 扩展 | 自动加载 `<当前目录>/.gemini-bridge/commands/*.md` 自定义斜杠命令（支持 `$ARGUMENTS` 参数替换），实时注册到 `/` 菜单 |
| **`/reload`** | 升级 | 一键热重载浏览器扩展（调用 `chrome.runtime.reload`），无需打开 `edge://extensions` |
| **`/update`** | 升级 | 检查 GitHub 最新版（`/update --check`）或安全快速前进升级（扩展有改动时自动 `/reload`），完整保留登录态与配置 |
| **`@file:<路径>`** / **`@git`** | 上下文 | **无需 MCP** 即可在对话中直接注入本地源码文件（含空格加引号）或当前 `git status + diff` |
| **`?`** / **`/help`** | 帮助 | 弹出新手 4 步速览提示框与全部指令说明表 |
| **`/history`**（或 `/resume`） | 会话 | 列出网页端最近 25 条历史会话；`/history 2` 或 `/resume <关键词>` 切换并续接历史对话 |
| **`/new`** | 会话 | 在网页端新建空白对话并清零上下文计数 |
| **`/handoff`** | 会话 | 自动总结压缩当前长会话 → 存入 `handoffs/` → 开启新对话并无痛续接上下文 |
| **`/browser`** | 窗口 | 一键显示或彻底隐藏后台 Edge/Chrome 窗口（支持 `/browser show` / `/browser hide`） |
| **`/ui`**（或 `/panel`） | 窗口 | 按需唤起中英双语伴生小窗控制面板（`http://127.0.0.1:18765`） |
| **`/mode task`** / **`/mode chat`** | 模型 | 切换 Gemini 网页端 **Task（自主多步任务）** 与 **Chat（默认对话）** 模式 |
| **`/think`** | 模型 | 查看或切换思考深度（`/think low`、`/think medium`、`/think high`） |
| **`/model`** | 模型 | 枚举网页端实时模型列表，或模糊切换（如 `/model Everyday help`、`/model Code`） |
| **`/usage`** | 额度 | 同步官方 Gemini Web `Usage limits` 百分比与重置时间，并展示本地 5h/今日账本 |
| **`/web <问题>`** | 工具 | 绕过 MCP，调用原生 Google Search 联网搜索并保留可点击 Markdown 引用链接 |
| **`/raw <问题>`** | 工具 | 仅本轮跳过 `@MCP` 自动前缀 |
| **`/mcp <问题>`** | 工具 | 仅本轮强制附加 `@MCP` 工具前缀 |
| **`@img:<路径>`** | 多模态 | 附加本地 PNG/JPG/WEBP/GIF 图片（路径含空格请加引号：`@img:"D:\a b\1.png"`） |
| **`Ctrl+T`** | 快捷键 | 打开零复制多轮思考轨迹查看层（`←`/`→` 切换第 1..N 轮，`Esc`/`Ctrl+T` 返回原视角） |
| **`F2`** | 快捷键 | 一键循环切换思考轨迹显示模式（`单行折叠滚动` → `完全隐藏` → `默认展开`） |
| **`Ctrl+C`** | 快捷键 | 强行打断当前生成（真实点击网页端 **Stop** 按钮并立刻释放桥接锁） |
| **`Alt+Enter`** | 快捷键 | 多行输入换行 |
| **`/exit`** / 点窗口 **`X`** | 退出 | 退出 CLI 并自动关闭本地桥接服务与专用后台浏览器，零进程残留 |

---

## 工作原理与架构

```mermaid
flowchart LR
    CLI["独立 TUI CLI\n(bridge/cli.py)\nRich + prompt_toolkit"]
    UI["伴生小窗 (/ui)\nhttp://127.0.0.1:18765"]
    SRV["本地 FastAPI 桥接\n(bridge/server.py)\n127.0.0.1:18765 + 随机 Token"]
    SW["MV3 扩展后台 Worker\n(bridge-ws.js)\nWebSocket + 标签页调度"]
    DOM["页面脚本\n(bridge-dom.js + Always Allow)\ngemini.google.com/app"]
    MCP["任意 Gemini 网页端 MCP 工具\n(如 local-shell-mcp / GitHub / 数据库)"]

    CLI <-->|"Gemini v1beta SSE\n(streamGenerateContent)"| SRV
    UI <-->|"REST + /ws/companion"| SRV
    SRV <-->|"/ws/extension"| SW
    SW <-->|"chrome.tabs / runtime"| DOM
    DOM <-->|"原生 @Chip 触发 + 自动放行"| MCP
```

---

## 浏览器兼容性说明

| 浏览器 | 支持状态 | 说明 |
| --- | --- | --- |
| **Microsoft Edge** | **推荐（默认）** | 开箱体验最佳，默认 `-Browser auto` / `-Browser edge` 优先调用；完美支持 `WS_EX_TOOLWINDOW` 桌面+任务栏双隐身且零降频。 |
| **Google Chrome** | **兼容支持** | Chrome **137+** 屏蔽了 `--load-extension` 启动参数。使用 `-Browser chrome` 启动后，只需在 CLI 输 `/browser` 唤出窗口，在 `chrome://extensions` 开启 **开发者模式** → **加载已解压的扩展程序** 选一次 `extension/` 目录即可永久生效。 |

---

<a id="mcp-setup"></a>
## 连接 MCP 工具（不锁定 LSM + 个人单机不组网 LSM 简明部署）

本工具**不锁定任何特定 MCP**，只要能在 Gemini 网页端挂载的 MCP Connector 都能直接使用：
- **随时热切换**：输入 `/ui` → **MCP 自动前缀控制** → 直接修改 `App 名称` 与 `Chip 搜索词`（如 `LSM`、`GitHub Mcp`），无需重启；
- **多 MCP 自由混用**：默认模板（`config.example.json`）采用 **`手动 (/mcp)`** 模式，平时不自动加前缀，需要哪个工具就直接在问题里打 `@对应工具名 ...`。

> [!IMPORTANT]
> **首次 `@` 唤起词必须与你在 Gemini 网页端填写的 Connector 名称一致**：配置模板中预填的示例值为 `App 名称 = Local Shell Mcp`、`Chip 搜索词 = Local`（默认模式为 `手动`，不会主动附加）。当你切换为 **`仅首轮` / `总是`** 或使用 `/mcp` 时，如果你在 Gemini 网页端把 Connector 命名为简写（例如 **`LSM`**）或其他名称，请务必先在 `/ui` 中将 **`App 名称` 与 `Chip 搜索词` 同步改为该名称**（例如都填 `LSM`），否则首轮 `@` 芯片无法准确匹配。

### 附：个人单机 `local-shell-mcp`（LSM）不组网部署简述

如果你想让 Gemini 网页端直接操作**你当前这一台本地电脑**的文件和终端，而**不需要买 VPS、不需要多节点组网**：

> [!TIP]
> **可选：AI Agent 一句话一键配置单机 LSM（独立方案，不改动本项目主体）**

```text
请在独立目录 D:\LSM-Standalone 下帮我配置个人单机 local-shell-mcp（不要修改 gemini-web-bridge-cli 主体代码）：
1) 创建独立 Python 虚拟环境并安装 local-shell-mcp；
2) 生成一个随机 32 字节 Bearer Token，把工作目录严格限定在我指定的单个开发目录（禁止设为 C:\ 或用户主目录），编写仅监听 127.0.0.1 的启动脚本和一键停止脚本；
3) 检查本机是否有 cloudflared（没有则指导我用 winget 安装），给我单通道 Cloudflare Tunnel 启动命令；
4) 启动后把需要填写到 Gemini 网页端 Connector 设置页的 3 项参数（Connector 名称、HTTPS 隧道地址、Bearer Token）直接打印给我即可（无需你操作浏览器或登录 Google，我自己粘贴保存一次即可）。
```

手动步骤概览：
1. **本机安装 LSM**：在独立 Python 虚拟环境中安装 `local-shell-mcp`（`pip install local-shell-mcp`）。
2. **本机安全启动**：将 `LOCAL_SHELL_MCP_WORKSPACE_ROOT` 严格限定在你允许操作的工作目录（切勿设为 `C:\` 或用户主目录），开启 Bearer Token 鉴权，仅监听 `127.0.0.1:<端口>`。
3. **单通道 HTTPS 穿透（无需组网）**：用个人免费隧道把这一个本地端口映射为 HTTPS 地址供 Gemini 网页端访问，例如 **Cloudflare Tunnel**（`cloudflared tunnel --url http://127.0.0.1:<端口>`）或 **Tailscale Funnel** —— **无需 VPS、无需 WireGuard 组网、无需路由器端口转发**。
4. **在 Gemini 网页端添加 Connector**：把隧道 HTTPS 地址和 Bearer Token 填入 Gemini 网页端的扩展/Connector 设置（例如命名为 `Local Shell Mcp`）。
5. **开启免手工确认**：在 CLI 输 `/ui` 填入对应的 `App 名称`，模式选 **`仅首轮`**（每个会话只在第一句声明一次 `@工具名`，后续自动延续），扩展内置的 `Always Allow` 会自动帮你点击工具授权卡片，实现全自动编程体验。

> **安全提醒**：连接云端模型前，务必收紧本地 MCP 的工作目录白名单并开启防误删策略；不用时随手关闭临时隧道。

---

## 接入第三方客户端与外部 Agent（本机回环适配器）

除内置 TUI CLI 外，本桥接还提供**纯本机回环（`127.0.0.1`）OpenAI Chat 兼容适配层**（底层依然 100% 走你本机已登录的官方浏览器，**不抓 Cookie、非逆向 RPC、严禁暴露到公网**）：

| 参数 | 填写值 |
| --- | --- |
| **Base URL** | `http://127.0.0.1:18765/v1` |
| **API Key** | 项目根目录 `secrets.json` 中的 `bridge_token`（支持 `Authorization: Bearer` 与 `x-goog-api-key`） |
| **Model** | `gemini-web`（或 `gemini-2.5-pro` 等任意别名） |
| **已支持能力** | `POST /v1/chat/completions`（流式 SSE + `[DONE]`、非流式、`reasoning_content` 思考流、多轮 `messages`、`system` 指令、Base64 `image_url` 图片）与 `GET /v1/models` |

- **开箱直连的常用工具**：
  - **Cline / Roo Code**（VS Code 插件，走 XML 文本工具协议可直接读改代码）、**Aider**（`aider --openai-api-base http://127.0.0.1:18765/v1 --openai-api-key <token> --model openai/gemini-web`）、**Cherry Studio**、**Open WebUI**、**Continue**、**T3 Code** 及任意 OpenAI SDK。
  - *注：Cursor 的自定义 Base URL 经由 Cursor 云端中转，默认无法访问本机 `127.0.0.1`。*
- **外部 Agent / 脚本通过管道子进程调用 CLI（`-p` + `--json`）**：
  ```powershell
  # 直接管道传日志或代码片段，输出结构化 JSON（含 answer 与 thoughts）
  Get-Content .\error.log | .\venv\Scripts\python.exe bridge\cli.py -p "定位报错根因并给出修复补丁" --json
  ```
- **进阶玩法：作为 Claude Code / Codex / Antigravity 的零成本「第二大脑」（附现成 Skill 模板）**：
  - 无需安装任何插件、无需改动代码——只要本桥接在后台运行，把仓库内置的纯文档 Skill 模板 [`examples/skill/gemini-web-assistant/SKILL.md`](examples/skill/gemini-web-assistant/SKILL.md) 复制到你的主 Agent 的 `skills/` 目录即可开箱即用。
  - 之后你的主 Agent 在写代码时，就可以随时通过 `bridge/cli.py -p ... --json` 召唤本机 Gemini 网页端帮忙做 `/web` 联网查证、Diff 代码二审、长日志排错或 `@img:` 截图分析。

### 内置零依赖 MCP (`stdio`) 服务

面向支持 MCP 的客户端（Claude Code、Codex、DeepSeek Harness、Cherry Studio 等），仓库内置 `bridge/mcp_tool_server.py`，**仅依赖 Python 标准库**即可将已运行的 `127.0.0.1:18765` 桥接封装为标准 MCP `stdio` 服务（零额外依赖、零 `env` 传密钥、直连回环地址绕过系统代理）：

- **暴露工具（5 个）**：
  - `gemini_web_consult` — 单次高密度顾问召唤（`raw` / `web` / `mcp`），默认新开对话并加时间戳括号头，支持 `media_paths`、可选思考过程，以及严格 UTF-16 字数预算裁剪与原子落盘。
  - `gemini_web_callback` — 定向回传既有网页对话（封装 `POST /api/callback`，复用防撞锁，支持 `target`、`wait_lock_sec`、`restore_url`、`caller_prefix`）。
  - `gemini_web_status` — 查询 `/api/health` + `/api/state`（扩展连接、`page_healthy`、当前模型、思考深度与对话模式）。
  - `gemini_web_ask` / `gemini_web_search` — 向后兼容保留的旧工具别名。
- **常用启动参数**：`--server-name`（默认 `gemini-web-bridge`）、`--caller`、`--bracket-style ascii|fullwidth`、`--ephemeral`、`--max-utf16-chars`、`--overflow-dir`、`--include-reasoning`。
- **MCP 客户端配置示例**：
  ```json
  {
    "mcpServers": {
      "gemini-web-bridge": {
        "command": "python",
        "args": [
          "<REPO_DIR>/bridge/mcp_tool_server.py",
          "--server-name", "gemini-web-bridge",
          "--caller", "Agent",
          "--bracket-style", "ascii",
          "--max-utf16-chars", "3500"
        ]
      }
    }
  }
  ```

---

## 多账号切换

每个 Google 账号使用各自独立的 `profiles/<账号ID>/` 浏览器目录，Cookie、登录态、MCP 绑定与额度账本完全隔离：
- **图形化切换**：CLI 输入 `/ui` → 顶部「账号」栏点 **`+ 新增`**（如 `work`）→ 选中后点 **`切换`**；
- **命令行切换（Windows）**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Switch-Profile.ps1 -Profile work -Label "工作号"`；
- **命令行切换（macOS）**：`./scripts/mac/switch-profile.sh --profile work --label "工作号"`。

### 可选：Windows 系统托盘看守脚本（`scripts/Tray-Watch.ps1`）

纯可选零依赖 PowerShell + WinForms 托盘工具（不自动安装、不写开机自启）。本地请求自动绕过系统代理，基于 `/api/health`（含 `page_healthy`）实时显示绿/黄/灰状态灯，支持右键快速启停/重启服务、显隐后台浏览器（`/api/browser/visibility`）以及打开伴生面板 `/ui`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File .\scripts\Tray-Watch.ps1
```

---

## 风险提示、合理使用与 Tool Call 说明

> **⚠️ 账号与风控风险提示（请务必阅读）**
> - 本项目**不是反代、不抓 Cookie、不走第三方中转**，仅在本机 `127.0.0.1` 驱动你本人登录的官方网页。
> - 但**浏览器自动化本身处于 Google 服务条款的灰色地带**。如果你滥用 `/goal` 无人值守 24 小时高频狂刷或并发轰炸，**仍可能触发人机验证（CAPTCHA）、临时限流甚至账号风控**。
> - 为将行为控制在接近真人的温和节奏，`/goal` 已内置 3 重保护：**默认 3 秒轮间冷却**（`--cooldown`）、**默认 12 轮上限**（`--max`）、**官方剩余配额 ≤10% 自动暂停**（`--min-quota`）。请合理、节制使用，风险自负。

- **关于原生 Tool Call 支持**：
  - **Gemini 网页端侧**：支持原生工具调用——在网页端挂载任意 MCP Connector（如 `local-shell-mcp`、GitHub MCP）后，模型会触发原生工具调用卡片并由扩展自动放行。
  - **桥接 HTTP API 侧**：`/v1beta/models/...:streamGenerateContent` 与 `/v1/chat/completions` 当前仅转发文本、图片与思考流，**暂不支持**协议级 JSON `functionCall` / `tool_calls` 往返（因此 Cline / Roo Code / Aider 这类走 XML/文本 Diff 的工具可直接改代码，而强依赖 JSON `tool_use` 的客户端仅限纯对话）。

---

## 隐私与安全防泄漏检查清单

项目 `.gitignore` 已默认拦截所有敏感与运行期文件，推送 GitHub 前运行 `git status` 确认不包含以下目录/文件即可放心开源：
- `profiles/` *（含 Google 登录 Cookie，**切勿提交**）*
- `secrets.json` 与 `extension/src/shared/bridge-bootstrap.js` *（本地随机鉴权 Token）*
- `config.json` *（含个人 MCP 名称与自定义前缀，仓库只提交 `config.example.json`）*
- `logs/`、`media/`、`handoffs/`、`goals/`、`venv/`、`*.lnk`

---

## 开源协议

基于 [MIT License](LICENSE) 开源，欢迎 Star、Fork 与 PR！
