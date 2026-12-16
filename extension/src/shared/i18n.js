/*
 * Gemini Web Bridge / Always Allow — Modular i18n
 * -------------------------------------------------------------
 * Classic script (non-ES module) attached to globalThis.GWBI18n.
 * Default language: "en". Additional locales can be registered via
 * GWBI18n.registerLocale(lang, dict).
 */
(function (root) {
  'use strict';

  const STORAGE_KEY = 'gwb_ext_lang';
  const DEFAULT_LANG = 'zh';

  const LOCALES = {
    en: {
      // Popup
      'popup.title': 'Always Allow Auto-Confirm',
      'popup.masterSwitchTitle': 'Master switch (Alt+Shift+A)',
      'popup.detecting': 'Checking…',
      'popup.pageClicksTitle': 'Auto-clicks on this page',
      'popup.pageMetric': 'This page',
      'popup.dryRunTitle': 'Dry-run mode',
      'popup.dryRunDesc': 'Detect and log only, do not click',
      'popup.debugTitle': 'Debug logs',
      'popup.debugDesc': 'Output diagnostics in page console',
      'popup.scanNow': 'Scan Now',
      'popup.settings': 'Settings',
      'popup.statsLine': 'Today {today} · Total {total}',
      'popup.stateDisabled': 'Disabled',
      'popup.ruleDisabledHint': 'Press Alt+Shift+A to enable quickly',
      'popup.stateUnauthorized': 'Unauthorized page',
      'popup.ruleUnauthorizedHint': 'Isolated · Add a rule & grant permission in Settings',
      'popup.stateNotInjected': 'Script not injected',
      'popup.ruleNotInjectedHint': 'Click "Scan Now" to inject',
      'popup.stateDryRunMonitoring': 'Dry-run monitoring',
      'popup.stateMonitoring': 'Monitoring',
      'popup.statePaused': 'Paused',
      'popup.stateNoMatch': 'No rule matched',
      'popup.ruleNoMatchHint': 'Current page does not match any enabled rule',
      'popup.hintClicked': 'Clicked: {text}',
      'popup.hintDryRunOn': 'Dry-run enabled',
      'popup.hintDryRunOff': 'Real clicks restored',
      'popup.hintUnauthorized': 'Page not authorized; grant site permission in Settings',
      'popup.hintCannotScan': 'Cannot scan this page',
      'popup.hintScanned': 'Scanned · {clicks} click(s)',
      'popup.langLabel': 'Language',

      // Options — static UI
      'options.title': 'Always Allow · Settings',
      'options.scopeTag': 'Auto-Confirm Engine · v1.3.0',
      'options.navAria': 'Settings navigation',
      'options.navRules': 'Rules & Strategies',
      'options.navSafety': 'Safety & Guards',
      'options.navTiming': 'Timing & Rate Limit',
      'options.navDiagnostics': 'Diagnostics & Backup',
      'options.quickStatus': 'Quick Status',
      'options.shortcutToggle': 'Shortcut toggle',
      'options.targetPage': 'Target Page',
      'options.targetTabAria': 'Target authorized tab',
      'options.refreshTabsTitle': 'Refresh authorized tabs',
      'options.openGemini': 'Open Gemini',
      'options.dirtyUnsaved': 'Unsaved changes',
      'options.dirtySynced': 'Synced',
      'options.resetDefaults': 'Reset Defaults',
      'options.saveChanges': 'Save Changes',
      'options.rulesHeading': 'Rules & Locator Strategies',
      'options.rulesDesc': 'Built-in Gemini rules; add other sites and grant permissions as needed. Unauthorized pages are never injected or touched.',
      'options.addRule': '+ Add Rule',
      'options.safetyHeading': 'Safety & Anti-Misclick',
      'options.safetyDesc': 'Before clicking, verify container scope, button count, deny keywords, and user hover state in order.',
      'options.timingHeading': 'Timing & Rate Limit',
      'options.timingDesc': 'Control scan debouncing during streaming, background heartbeat, post-click retry, and global rate limits.',
      'options.diagHeading': 'Diagnostics & Config Backup',
      'options.diagDesc': 'Run read-only DOM inspection on the selected authorized tab at the top without triggering real clicks.',
      'options.hitTestHeading': 'Page Hit Test',
      'options.hitTestDesc': 'Automatically match enabled rules and report matched buttons, container counts, and rejected candidates.',
      'options.runDiagTest': 'Run Diagnostics',
      'options.diagOutput': 'Diagnostic Output',
      'options.copyJson': 'Copy JSON',
      'options.importExportHeading': 'Import & Export',
      'options.importExportDesc': 'Save current draft as a JSON file, or restore from backup (click "Save Changes" after import to apply).',
      'options.exportJson': 'Export JSON',
      'options.importJson': 'Import JSON',

      // Options — tabs & quick switches
      'options.tabDefaultTitle': 'Webpage',
      'options.tabAutoSelect': 'Auto-select ({count} authorized tab(s))',
      'options.tabNoneFound': 'No open authorized tabs detected',
      'options.quickEnable': 'Enable auto-click',
      'options.quickDryRun': 'Dry-run mode',
      'options.quickDebug': 'Debug logs',

      // Options — timing
      'options.timingGroupScan': 'Scanning & Polling',
      'options.timingGroupVerify': 'Click Verification & Retry',
      'options.timingGroupRate': 'Rate Limiting',
      'options.unitMs': 'ms',
      'options.unitCount': 'times',
      'options.unitButtons': 'buttons',
      'options.timing.initialDelayMs.label': 'Initial Scan Delay',
      'options.timing.initialDelayMs.hint': 'Wait time for SPA rendering after page load',
      'options.timing.mutationDebounceMs.label': 'DOM Mutation Debounce',
      'options.timing.mutationDebounceMs.hint': 'Coalescing window during frequent streaming DOM updates',
      'options.timing.minScanIntervalMs.label': 'Min Scan Interval',
      'options.timing.minScanIntervalMs.hint': 'Hard throttle between two scans',
      'options.timing.fastPollWindowMs.label': 'Fast Poll Window',
      'options.timing.fastPollWindowMs.hint': 'High-frequency capture window right after page open',
      'options.timing.fastPollMs.label': 'Fast Poll Interval',
      'options.timing.fastPollMs.hint': 'Polling interval during the fast window',
      'options.timing.idlePollMs.label': 'Idle Heartbeat Interval',
      'options.timing.idlePollMs.hint': 'Fallback check interval during quiet periods',
      'options.timing.verifyAfterClickMs.label': 'Post-Click Verify Delay',
      'options.timing.verifyAfterClickMs.hint': 'Wait time after click to check if card disappeared',
      'options.timing.retryBackoffMs.label': 'Retry Backoff Base',
      'options.timing.retryBackoffMs.hint': 'Retry n waits n × this value',
      'options.timing.maxAttempts.label': 'Max Click Attempts',
      'options.timing.maxAttempts.hint': 'Maximum attempts for the same button (including first)',
      'options.timing.maxClicksPerCard.label': 'Max Clicks Per Card',
      'options.timing.maxClicksPerCard.hint': 'Counted by card text fingerprint to prevent loops',
      'options.timing.cardWindowMs.label': 'Card Count Window',
      'options.timing.cardWindowMs.hint': 'Sliding time window for per-card click counting',
      'options.timing.minIntervalMs.label': 'Min Click Interval',
      'options.timing.minIntervalMs.hint': 'Global throttle to prevent accidental double-clicks',
      'options.timing.maxClicksPerMinute.label': 'Max Clicks Per Minute',
      'options.timing.maxClicksPerMinute.hint': 'Auto-pauses until next window when exceeded',

      // Options — safety
      'options.safetyGroupBehavior': 'Behavior Guards',
      'options.safety.requireContainer.title': 'Must be inside container',
      'options.safety.requireContainer.desc': 'Only allow clicking buttons inside rule container selectors — first line of defense against misclicks.',
      'options.safety.autoExpand.title': 'Auto-expand collapsed cards',
      'options.safety.autoExpand.desc': 'When a confirmation card is collapsed by default, click the expand row before clicking Allow.',
      'options.safety.skipIfUserHovering.title': 'Yield on mouse hover',
      'options.safety.skipIfUserHovering.desc': 'Pause auto-clicking when the pointer is hovering near the target button to avoid interfering with manual actions.',
      'options.safety.backgroundClick.title': 'Click in background tabs',
      'options.safety.backgroundClick.desc': 'Continue auto-confirming when tab is in background, and expand collapsed cards scrolled out of view.',
      'options.safety.keepPageAwake.title': 'Keep page active (prevent background throttling)',
      'options.safety.keepPageAwake.desc': 'Mask tab-switch and blur events so Gemini stays active and emits confirmation cards in the background.',
      'options.safety.debugHighlight.title': 'Highlight outline before click',
      'options.safety.debugHighlight.desc': 'Show a 500ms blue outline on the target button before clicking for visual verification.',
      'options.safetyGroupStructure': 'Structure & Text Validation',
      'options.safety.hoverWindowMs.label': 'Hover Yield Window',
      'options.safety.hoverWindowMs.hint': 'How long to wait after pointer leaves button before resuming auto-click.',
      'options.safety.minCardButtons.label': 'Min Buttons in Card',
      'options.safety.minCardButtons.hint': 'Button group must contain at least this many buttons to be treated as a confirmation card (language-agnostic).',
      'options.safety.denyKeywords.label': 'Deny Keywords (one per line)',
      'options.safety.denyKeywords.hint': 'Buttons matching any deny keyword are immediately rejected, overriding all locator strategies.',
      'options.safety.cardTextIncludes.label': 'Required Card Text (optional)',
      'options.safety.cardTextIncludes.hint': 'Leave empty for pure structural matching (recommended, language-agnostic); supports plain substrings or re: regex.',
      'options.safety.cardTextIncludesMode.label': 'Text Match Mode',
      'options.safety.modeAny': 'Match any (any)',
      'options.safety.modeAll': 'Match all (all)',

      // Options — rules & strategies
      'options.rule.enabled': 'Enabled',
      'options.rule.disabled': 'Disabled',
      'options.rule.unnamed': 'Unnamed rule',
      'options.rule.noUrl': 'No URL set',
      'options.rule.nameLabel': 'Rule Name',
      'options.rule.namePlaceholder': 'e.g. Google Gemini · Tool Confirmation Card',
      'options.rule.urlLabel': 'URL Patterns (one per line)',
      'options.rule.urlHint': 'Supports wildcards like https://example.com/*, prefixes, or re: regex. For non-Gemini sites, click "Authorize Site" below.',
      'options.rule.containerLabel': 'Container Selectors (one per line)',
      'options.rule.containerHint': 'Buttons must reside inside these containers to be clicked. Gemini uses remy-confirmation-card-v2 by default.',
      'options.rule.strategiesLabel': 'Locator Strategies',
      'options.rule.strategiesHint': 'Tried from top to bottom; picks the first button passing all safety checks.',
      'options.rule.addStrategy': '+ Add Strategy',
      'options.rule.testRule': 'Test Rule',
      'options.rule.pickButton': 'Pick Button',
      'options.rule.authorizeSite': 'Authorize Site',
      'options.rule.deleteRule': 'Delete Rule',
      'options.rule.confirmDelete': 'Delete rule "{name}"?',
      'options.rule.unnamedShort': 'Unnamed',
      'options.rule.newSiteName': 'New Site Rule',
      'options.strategy.typeCardLast': 'Rightmost in card (lang-agnostic)',
      'options.strategy.typeText': 'Text (text)',
      'options.strategy.typeCss': 'Selector (css)',
      'options.strategy.typeAria': 'ARIA (aria)',
      'options.strategy.modeExact': 'Exact',
      'options.strategy.modeContains': 'Contains',
      'options.strategy.modeRegex': 'Regex',
      'options.strategy.colType': 'Type',
      'options.strategy.colMode': 'Match Mode',
      'options.strategy.colValue': 'Value / Selector',
      'options.strategy.colScope': 'Scope (optional)',
      'options.strategy.colEnabled': 'Enabled',
      'options.strategy.scopePlaceholder': 'Scoped container selector',
      'options.strategy.cardLastModeTitle': 'card-last locates by structure; no match mode needed',
      'options.strategy.cssModeTitle': 'CSS selector does not use text match mode',
      'options.strategy.cardLastValueTitle': 'card-last automatically picks the rightmost button in card',
      'options.strategy.cardLastValuePlaceholder': 'Auto-picks rightmost button in card',
      'options.strategy.cardLastScopeTitle': 'card-last uses container selectors above as scope',
      'options.strategy.enableTitle': 'Enable this strategy',
      'options.strategy.moveUpTitle': 'Move up (higher priority)',
      'options.strategy.moveDownTitle': 'Move down',
      'options.strategy.deleteTitle': 'Delete',

      // Options — toasts, confirms, logs
      'options.toast.noAuthorizedTab': 'No open authorized tab found; open the target page or click "Authorize Site"',
      'options.toast.hit': 'Matched: {text}',
      'options.toast.hitButtonFallback': 'button',
      'options.toast.noHitSwitched': 'No match; switched to diagnostic output',
      'options.log.testFailed': 'Test failed: {err}\n\nMake sure the target tab has finished loading and host permission was granted via "Authorize Site".',
      'options.picker.tip': 'Click the button to auto-click · Esc to cancel',
      'options.toast.pickCancelled': 'Pick cancelled',
      'options.toast.pickAdded': 'Strategy added; remember to click "Save Changes"',
      'options.log.pickFailed': 'Pick failed: {err}\n\nMake sure you have clicked "Authorize Site" for this domain.',
      'options.toast.noPermUrls': 'This rule has no http(s) URL patterns to authorize',
      'options.toast.permGranted': 'Authorized: {origins}',
      'options.toast.permDenied': 'Permission denied; auto-injection will not run on this site',
      'options.toast.permFailed': 'Authorization failed: {err}',
      'options.toast.importInvalid': 'Invalid config format (JSON object required)',
      'options.toast.importSuccess': 'Draft imported; click "Save Changes" to apply',
      'options.toast.importParseError': 'Failed to parse JSON',
      'options.toast.savePendingOrigin': 'Saved (for new sites, click "Authorize Site" on the rule and refresh the tab)',
      'options.toast.saveSuccess': 'Saved; open pages will hot-reload immediately',
      'options.toast.saveFailed': 'Save failed: {err}',
      'options.toast.tabsRefreshed': 'Refreshed: found {count} authorized tab(s)',
      'options.confirm.reset': 'Reset to default settings? Current custom rules will be replaced (won\'t overwrite saved config until you click "Save Changes").',
      'options.toast.resetSuccess': 'Default draft restored; click "Save Changes" to apply',
      'options.log.testFailedGemini': 'Test failed: {err}\n\nMake sure the target tab is a loaded Gemini page.',
      'options.log.noRuleUrlMatch': 'Target page did not match any enabled rule URL pattern',
      'options.toast.noRuleMatch': 'Target page matched no rules',
      'options.toast.copiedLog': 'Diagnostic output copied',
      'options.toast.copyFailed': 'Copy failed'
    },

    zh: {
      // Popup
      'popup.title': 'Always Allow 自动确认',
      'popup.masterSwitchTitle': '总开关（Alt+Shift+A）',
      'popup.detecting': '检测中…',
      'popup.pageClicksTitle': '本页自动点击次数',
      'popup.pageMetric': '本页',
      'popup.dryRunTitle': '试运行模式',
      'popup.dryRunDesc': '仅检测与记录，不触发点击',
      'popup.debugTitle': '调试日志',
      'popup.debugDesc': '在页面控制台输出诊断信息',
      'popup.scanNow': '立即扫描',
      'popup.settings': '设置',
      'popup.statsLine': '今日 {today} · 累计 {total}',
      'popup.stateDisabled': '已停用',
      'popup.ruleDisabledHint': '按 Alt+Shift+A 可快速启用',
      'popup.stateUnauthorized': '未授权页面',
      'popup.ruleUnauthorizedHint': '已自动隔离 · 可在设置中新增规则并授权',
      'popup.stateNotInjected': '未注入脚本',
      'popup.ruleNotInjectedHint': '点击「立即扫描」补注入',
      'popup.stateDryRunMonitoring': '试运行监控中',
      'popup.stateMonitoring': '监控中',
      'popup.statePaused': '已暂停',
      'popup.stateNoMatch': '未命中规则',
      'popup.ruleNoMatchHint': '当前页面未匹配任何启用规则',
      'popup.hintClicked': '已点击：{text}',
      'popup.hintDryRunOn': '已开启试运行',
      'popup.hintDryRunOff': '已恢复真实点击',
      'popup.hintUnauthorized': '当前页面未授权，请先在设置中授权站点',
      'popup.hintCannotScan': '该页面无法扫描',
      'popup.hintScanned': '已扫描 · 点击 {clicks} 次',
      'popup.langLabel': '语言',

      // Options — static UI
      'options.title': 'Always Allow · 设置',
      'options.scopeTag': '自动确认引擎 · v1.3.0',
      'options.navAria': '设置导航',
      'options.navRules': '规则与策略',
      'options.navSafety': '安全与防误触',
      'options.navTiming': '时序与限流',
      'options.navDiagnostics': '诊断与备份',
      'options.quickStatus': '快捷状态',
      'options.shortcutToggle': '快捷键切换',
      'options.targetPage': '目标页面',
      'options.targetTabAria': '目标已授权标签页',
      'options.refreshTabsTitle': '刷新已授权标签页列表',
      'options.openGemini': '打开 Gemini',
      'options.dirtyUnsaved': '有未保存修改',
      'options.dirtySynced': '已同步',
      'options.resetDefaults': '恢复默认',
      'options.saveChanges': '保存更改',
      'options.rulesHeading': '规则与定位策略',
      'options.rulesDesc': '内置 Gemini 规则，支持按需添加其他站点并单独授权；未授权页面不会被注入或干扰。',
      'options.addRule': '+ 新增规则',
      'options.safetyHeading': '安全与防误触',
      'options.safetyDesc': '在真实点击前依次校验容器归属、按钮数量、禁用词与用户悬停状态。',
      'options.timingHeading': '时序与限流',
      'options.timingDesc': '控制流式输出期间的扫描防抖、后台心跳、点击后校验重试及全局频率上限。',
      'options.diagHeading': '诊断与配置备份',
      'options.diagDesc': '对顶部选中的已授权标签页执行只读 DOM 检测，不触发任何真实点击。',
      'options.hitTestHeading': '页面命中测试',
      'options.hitTestDesc': '自动匹配启用规则并报告命中的按钮、容器数量以及被拦截的候选项。',
      'options.runDiagTest': '运行诊断测试',
      'options.diagOutput': '诊断输出',
      'options.copyJson': '复制 JSON',
      'options.importExportHeading': '导入与导出',
      'options.importExportDesc': '将当前草稿保存为 JSON 文件，或从备份文件恢复配置（导入后需点击「保存更改」生效）。',
      'options.exportJson': '导出 JSON',
      'options.importJson': '导入 JSON',

      // Options — tabs & quick switches
      'options.tabDefaultTitle': '网页',
      'options.tabAutoSelect': '自动选择（{count} 个已授权标签页）',
      'options.tabNoneFound': '未检测到已打开的已授权标签页',
      'options.quickEnable': '启用自动点击',
      'options.quickDryRun': '试运行模式',
      'options.quickDebug': '调试日志',

      // Options — timing
      'options.timingGroupScan': '扫描与轮询',
      'options.timingGroupVerify': '点击校验与重试',
      'options.timingGroupRate': '限流保护',
      'options.unitMs': 'ms',
      'options.unitCount': '次',
      'options.unitButtons': '个',
      'options.timing.initialDelayMs.label': '首次扫描延迟',
      'options.timing.initialDelayMs.hint': '页面加载后等待 SPA 渲染的时间',
      'options.timing.mutationDebounceMs.label': 'DOM 变化防抖',
      'options.timing.mutationDebounceMs.hint': '流式输出频繁更新 DOM 时的合并窗口',
      'options.timing.minScanIntervalMs.label': '扫描最小间隔',
      'options.timing.minScanIntervalMs.hint': '两次扫描之间的硬节流',
      'options.timing.fastPollWindowMs.label': '快速轮询窗口',
      'options.timing.fastPollWindowMs.hint': '页面刚打开时的高频捕捉窗口',
      'options.timing.fastPollMs.label': '快速轮询间隔',
      'options.timing.fastPollMs.hint': '窗口期内的轮询频率',
      'options.timing.idlePollMs.label': '空闲心跳间隔',
      'options.timing.idlePollMs.hint': '静默期的兜底检查周期',
      'options.timing.verifyAfterClickMs.label': '点击后校验延迟',
      'options.timing.verifyAfterClickMs.hint': '点击后检查卡片是否消失的等待时间',
      'options.timing.retryBackoffMs.label': '重试退避基数',
      'options.timing.retryBackoffMs.hint': '第 n 次重试等待 n × 该值',
      'options.timing.maxAttempts.label': '最大点击尝试',
      'options.timing.maxAttempts.hint': '同一按钮最多尝试次数（含首次）',
      'options.timing.maxClicksPerCard.label': '同卡片点击上限',
      'options.timing.maxClicksPerCard.hint': '按卡片文案指纹计数，防死循环',
      'options.timing.cardWindowMs.label': '卡片计数窗口',
      'options.timing.cardWindowMs.hint': '同卡片计数的滑动时间窗',
      'options.timing.minIntervalMs.label': '两次点击最小间隔',
      'options.timing.minIntervalMs.hint': '全局节流，防止误连点',
      'options.timing.maxClicksPerMinute.label': '每分钟点击上限',
      'options.timing.maxClicksPerMinute.hint': '超出后自动暂停等待下个窗口',

      // Options — safety
      'options.safetyGroupBehavior': '行为护栏',
      'options.safety.requireContainer.title': '必须位于容器内',
      'options.safety.requireContainer.desc': '仅允许点击落在规则容器选择器内部的按钮，是防误触的第一道边界。',
      'options.safety.autoExpand.title': '自动展开折叠卡片',
      'options.safety.autoExpand.desc': '当授权卡片默认折叠时，先点击展开行再触发允许按钮。',
      'options.safety.skipIfUserHovering.title': '鼠标悬停时让路',
      'options.safety.skipIfUserHovering.desc': '检测到指针正停留在目标按钮附近时暂停自动点击，避免与手动操作冲突。',
      'options.safety.backgroundClick.title': '后台标签页也点击',
      'options.safety.backgroundClick.desc': '开启后切走标签页仍会自动确认，且长输出把折叠卡片顶出视口时也会尝试展开。',
      'options.safety.keepPageAwake.title': '保持页面前台状态（防后台休眠）',
      'options.safety.keepPageAwake.desc': '向页面屏蔽切走标签页与失焦事件，让 Gemini 等页面始终认为自己在前台，避免后台挂起不弹出确认卡片。',
      'options.safety.debugHighlight.title': '点击前高亮描边',
      'options.safety.debugHighlight.desc': '点击前给目标按钮叠加 500ms 蓝色轮廓，便于肉眼确认命中位置。',
      'options.safetyGroupStructure': '结构与文本校验',
      'options.safety.hoverWindowMs.label': '悬停让路窗口',
      'options.safety.hoverWindowMs.hint': '指针离开按钮后等待多久恢复自动点击。',
      'options.safety.minCardButtons.label': '卡片最少按钮数',
      'options.safety.minCardButtons.hint': '按钮组内至少包含该数量按钮才视作授权确认卡片（语言无关）。',
      'options.safety.denyKeywords.label': '禁用词（每行一个）',
      'options.safety.denyKeywords.hint': '按钮文字命中任意禁用词即直接拒绝，优先级高于一切定位策略。',
      'options.safety.cardTextIncludes.label': '卡片文案要求（可选）',
      'options.safety.cardTextIncludes.hint': '留空表示纯结构判定（推荐，不随语言变化）；填写后支持普通子串或 re: 前缀正则。',
      'options.safety.cardTextIncludesMode.label': '文案匹配模式',
      'options.safety.modeAny': '任一命中（any）',
      'options.safety.modeAll': '全部命中（all）',

      // Options — rules & strategies
      'options.rule.enabled': '启用',
      'options.rule.disabled': '停用',
      'options.rule.unnamed': '未命名规则',
      'options.rule.noUrl': '未设置 URL',
      'options.rule.nameLabel': '规则名称',
      'options.rule.namePlaceholder': '例如：Google Gemini · 工具确认卡片',
      'options.rule.urlLabel': 'URL 匹配（每行一条）',
      'options.rule.urlHint': '支持通配 https://example.com/*、前缀或 re: 正则。非 Gemini 站点请点击下方「授权站点」授予访问权限。',
      'options.rule.containerLabel': '容器选择器（每行一条）',
      'options.rule.containerHint': '按钮必须落在这些容器内才允许点击。Gemini 默认使用 remy-confirmation-card-v2。',
      'options.rule.strategiesLabel': '定位策略',
      'options.rule.strategiesHint': '按从上到下优先级依次尝试，取第一个通过所有安全校验的按钮。',
      'options.rule.addStrategy': '+ 添加策略',
      'options.rule.testRule': '测试此规则',
      'options.rule.pickButton': '拾取页面按钮',
      'options.rule.authorizeSite': '授权站点',
      'options.rule.deleteRule': '删除规则',
      'options.rule.confirmDelete': '确定删除规则「{name}」？',
      'options.rule.unnamedShort': '未命名',
      'options.rule.newSiteName': '新站点规则',
      'options.strategy.typeCardLast': '卡片最右（不分语言）',
      'options.strategy.typeText': '文字（text）',
      'options.strategy.typeCss': '选择器（css）',
      'options.strategy.typeAria': '无障碍（aria）',
      'options.strategy.modeExact': '精确',
      'options.strategy.modeContains': '包含',
      'options.strategy.modeRegex': '正则',
      'options.strategy.colType': '类型',
      'options.strategy.colMode': '匹配方式',
      'options.strategy.colValue': '值 / 选择器',
      'options.strategy.colScope': '作用域（可选）',
      'options.strategy.colEnabled': '启用',
      'options.strategy.scopePlaceholder': '限定范围选择器',
      'options.strategy.cardLastModeTitle': 'card-last 策略按结构定位，无需匹配方式',
      'options.strategy.cssModeTitle': 'CSS 选择器不使用文本匹配方式',
      'options.strategy.cardLastValueTitle': 'card-last 策略自动取卡片最右侧按钮，无需填写值',
      'options.strategy.cardLastValuePlaceholder': '自动取卡片最右侧按钮',
      'options.strategy.cardLastScopeTitle': 'card-last 策略使用上方容器选择器作为范围',
      'options.strategy.enableTitle': '启用该策略',
      'options.strategy.moveUpTitle': '上移（提高优先级）',
      'options.strategy.moveDownTitle': '下移',
      'options.strategy.deleteTitle': '删除',

      // Options — toasts, confirms, logs
      'options.toast.noAuthorizedTab': '找不到已打开的已授权标签页，请先打开目标页面或点「授权站点」',
      'options.toast.hit': '命中：{text}',
      'options.toast.hitButtonFallback': '按钮',
      'options.toast.noHitSwitched': '未命中，已切换到诊断输出',
      'options.log.testFailed': '测试失败：{err}\n\n请确认目标标签页已加载完成，且已通过「授权站点」授予该域名主机权限。',
      'options.picker.tip': '点击需要自动点击的按钮 · Esc 取消',
      'options.toast.pickCancelled': '已取消拾取',
      'options.toast.pickAdded': '已添加定位策略，记得点击「保存更改」',
      'options.log.pickFailed': '拾取失败：{err}\n\n请确认已为该站点点击「授权站点」授予访问权限。',
      'options.toast.noPermUrls': '该规则没有可用于授权的 http(s) URL 模式',
      'options.toast.permGranted': '已授权：{origins}',
      'options.toast.permDenied': '未授权，该站点的自动注入不会生效',
      'options.toast.permFailed': '授权失败：{err}',
      'options.toast.importInvalid': '配置文件格式无效（需要 JSON 对象）',
      'options.toast.importSuccess': '已导入草稿，点击「保存更改」生效',
      'options.toast.importParseError': 'JSON 解析失败',
      'options.toast.savePendingOrigin': '已保存（新站点请点对应规则的「授权站点」并刷新目标页生效）',
      'options.toast.saveSuccess': '已保存，已打开的页面会立刻热更新',
      'options.toast.saveFailed': '保存失败：{err}',
      'options.toast.tabsRefreshed': '已刷新：找到 {count} 个已授权标签页',
      'options.confirm.reset': '恢复默认配置？当前自定义规则会被替换（点击「保存更改」前不会覆盖已保存配置）。',
      'options.toast.resetSuccess': '已恢复默认草稿，点击「保存更改」生效',
      'options.log.testFailedGemini': '测试失败：{err}\n\n请确认目标标签页为已加载完成的 Gemini 页面。',
      'options.log.noRuleUrlMatch': '目标页面没有命中任何启用规则的 URL 模式',
      'options.toast.noRuleMatch': '目标页没有命中规则',
      'options.toast.copiedLog': '已复制诊断输出',
      'options.toast.copyFailed': '复制失败'
    }
  };

  let currentLang = DEFAULT_LANG;

  function registerLocale(lang, dict) {
    if (!lang || !dict || typeof dict !== 'object') return;
    const code = String(lang).trim();
    if (!code) return;
    if (!LOCALES[code]) {
      LOCALES[code] = {};
    }
    Object.assign(LOCALES[code], dict);
  }

  function getAvailableLanguages() {
    return Object.keys(LOCALES);
  }

  function getLanguage() {
    return currentLang;
  }

  function setLanguage(lang) {
    currentLang = (lang && LOCALES[lang]) ? lang : DEFAULT_LANG;
    return currentLang;
  }

  async function loadLanguage() {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        const res = await chrome.storage.local.get(STORAGE_KEY);
        const stored = res && res[STORAGE_KEY];
        if (stored && LOCALES[stored]) {
          currentLang = stored;
          return currentLang;
        }
      }
    } catch (e) { /* fall back to localStorage */ }

    try {
      if (typeof localStorage !== 'undefined') {
        const stored = localStorage.getItem(STORAGE_KEY);
        if (stored && LOCALES[stored]) {
          currentLang = stored;
          return currentLang;
        }
      }
    } catch (e) { /* ignore */ }

    currentLang = DEFAULT_LANG;
    return currentLang;
  }

  async function saveLanguage(lang) {
    const resolved = setLanguage(lang);
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(STORAGE_KEY, resolved);
      }
    } catch (e) { /* ignore */ }

    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        const payload = {};
        payload[STORAGE_KEY] = resolved;
        await chrome.storage.local.set(payload);
      }
    } catch (e) { /* ignore */ }

    return resolved;
  }

  function t(key, vars) {
    const active = LOCALES[currentLang];
    const fallback = LOCALES[DEFAULT_LANG];
    let raw;
    if (active && Object.prototype.hasOwnProperty.call(active, key)) {
      raw = active[key];
    } else if (fallback && Object.prototype.hasOwnProperty.call(fallback, key)) {
      raw = fallback[key];
    } else {
      return key;
    }

    if (typeof raw === 'function') {
      return String(raw(vars || {}));
    }
    if (raw == null) return key;

    let str = String(raw);
    if (vars && typeof vars === 'object') {
      str = str.replace(/\{(\w+)\}/g, function (match, name) {
        if (Object.prototype.hasOwnProperty.call(vars, name) && vars[name] != null) {
          return String(vars[name]);
        }
        return match;
      });
    }
    return str;
  }

  function applyI18n(rootEl) {
    const scope = rootEl || (typeof document !== 'undefined' ? document : null);
    if (!scope) return;

    if (typeof document !== 'undefined' && document.documentElement) {
      document.documentElement.lang = currentLang === 'zh' ? 'zh-CN' : currentLang;
    }

    if (typeof scope.querySelectorAll !== 'function') return;

    scope.querySelectorAll('[data-i18n]').forEach(function (el) {
      const k = el.getAttribute('data-i18n');
      if (k) el.textContent = t(k);
    });
    scope.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) {
      const k = el.getAttribute('data-i18n-placeholder');
      if (k) el.setAttribute('placeholder', t(k));
    });
    scope.querySelectorAll('[data-i18n-title]').forEach(function (el) {
      const k = el.getAttribute('data-i18n-title');
      if (k) el.setAttribute('title', t(k));
    });
  }

  const api = {
    STORAGE_KEY: STORAGE_KEY,
    DEFAULT_LANG: DEFAULT_LANG,
    LOCALES: LOCALES,
    registerLocale: registerLocale,
    getAvailableLanguages: getAvailableLanguages,
    getLanguage: getLanguage,
    setLanguage: setLanguage,
    loadLanguage: loadLanguage,
    saveLanguage: saveLanguage,
    t: t,
    applyI18n: applyI18n
  };

  root.GWBI18n = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : self);
