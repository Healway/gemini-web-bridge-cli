(function () {
  'use strict';

  const I18N = {
    zh: {
      title: 'Gemini 网页桥接伴生窗',
      langBtn: 'EN',
      btnHideBrowser: '隐藏网页',
      btnShowBrowser: '显示网页',
      toastBrowserHidden: '已将 Gemini 浏览器隐藏到后台运行',
      toastBrowserShown: '已恢复显示 Gemini 浏览器窗口',
      wsConnected: 'WS: 已连接',
      wsOffline: 'WS: 未连接',
      aaTitle: 'Always Allow 自动确认次数（今日 / 累计）',
      noTab: '未检测到已连接的 https://gemini.google.com 标签页',
      secAccountModel: '账号目录、模型与对话模式',
      lblProfile: '账号',
      btnSwitch: '切换',
      btnAdd: '+ 新增',
      phProfileId: '账号 ID（如 alt1, pro2）',
      phProfileLabel: '显示名称',
      phMcpApp: 'MCP 应用名 (Local Shell Mcp)',
      phChipQuery: '气泡词',
      btnCreate: '创建',
      lblModel: '模型',
      lblThink: '思考',
      toastThinkSwitched: '已切换思考深度为 ',
      btnApply: '应用',
      tipRefreshModels: '刷新网页端可用模型',
      optClickRefresh: '(点击 ↻ 加载模型)',
      optOffline: '(扩展未连接)',
      lblWebMode: '模式',
      chatModeChat: 'Chat（默认对话）',
      chatModeTask: 'Task（自主任务）',
      secContext: '会话上下文护栏',
      turnsUnit: '轮',
      toolCards: '工具卡片',
      chkAutoHandoff: '满阈值自动滚存',
      handoffQueued: '已暂存交接摘要（下轮自动注入）',
      btnHandoff: '一键滚存交接 (/handoff)',
      btnRollingOver: '正在滚存交接...',
      btnNewChat: '新建对话 (/new)',
      secUsage: '官方配额与本地账本',
      btnRefreshUsage: '同步官方额度',
      btnSyncing: '同步中...',
      lblCurUsage: '当前窗口用量（官方）',
      lblWkUsage: '每周限额（官方）',
      notSynced: '尚未同步',
      clickSync: '点击同步官方额度',
      syncedAt: '已同步 ',
      lastCheck: '上次检测 ',
      quotaNoticePrefix: '限额提示：',
      ledger5h: (t, tc, tok) => `近 5 小时本地：${t} 轮 · ${tc} 次工具 · ~${tok} tok`,
      ledgerToday: (t, tc, tok) => `今日累计本地：${t} 轮 · ${tc} 次工具 · ~${tok} tok`,
      byModelToday: '按模型分布（今日）：',
      secMcp: 'MCP 自动前缀控制',
      hintAutoSave: '自动写入 config.json',
      hintSaving: '保存中...',
      hintSaved: '已保存',
      hintSaveErr: '保存失败',
      modeAlways: '始终附加',
      modeFirstTurn: '仅首轮',
      modeManual: '手动 (/mcp)',
      phAppName: '已绑定应用名（如 Local Shell Mcp）',
      chkTriggerChip: '触发真实 @Chip 弹窗选择',
      optExtraFirst: '附加提示: 仅首轮',
      optExtraAlways: '附加提示: 始终',
      phExtraPrefix: '可选附加指令前缀...',
      secUpload: '图片拖拽 / 粘贴速传',
      chkInjectGemini: '直接注入网页输入框',
      dropTitle: '拖入图片、点击选择，或直接按 Ctrl+V 粘贴截图',
      dropSub: '自动保存至 media\\ 并复制 @img:... 到剪贴板（供 agy CLI 使用）',
      uploading: '正在上传 ',
      savedFile: '已保存',
      injectedOk: '已注入 Gemini 输入框！',
      toastInjected: '已注入 Gemini 并复制 @img 指令',
      toastSavedCopy: '已保存并复制 @img 指令',
      secMedia: '媒体画廊',
      chkAutoOpen: '收到新图自动打开',
      mediaEmpty: '暂无已保存图片。',
      copied: '已复制 ',
      copiedUrl: '已复制 file:/// 链接',
      toastCreatedProfile: '已创建账号目录 ',
      toastSwitchedProfile: '已切换至账号 ',
      toastLaunchedBrowser: ' 并拉起浏览器',
      toastModelsRefreshed: '已刷新模型列表',
      toastModelSwitched: '已切换模型为 ',
      toastModeSwitched: '已切换网页模式为 ',
      toastUsageRefreshed: '已同步官方额度',
      toastNewChat: '已开启新对话并清零计数',
      toastHandoffDone: '滚存交接完成！新对话已就绪',
      toastNeedProfileId: '请输入账号 ID（字母/数字/-/_）',
      toastSelectModel: '请先选择一个模型',
      updateAvailable: (latest, cur) => `✦ 发现新版本 v${latest}（当前 v${cur}）· 在 CLI 输入 /update 安全升级`,
      updateReleaseNotes: '查看更新日志',
      extOutdated: (ver, minVer) => `⚠ 扩展版本 (${ver}) 低于要求 (v${minVer})`,
      btnReloadExt: '↻ 一键刷新扩展',
      btnReloadingExt: '刷新中...',
      toastExtReloaded: (v) => `扩展已热重载 (v${v})`,
      toastExtReloadFailed: '扩展热重载失败，请在 edge://extensions 手动刷新',
    },
    en: {
      title: 'Gemini Web Bridge',
      langBtn: '中文',
      btnHideBrowser: 'Hide Web',
      btnShowBrowser: 'Show Web',
      toastBrowserHidden: 'Gemini browser hidden in background',
      toastBrowserShown: 'Gemini browser window restored',
      wsConnected: 'WS: Connected',
      wsOffline: 'WS: Offline',
      aaTitle: 'Always Allow auto-confirm clicks (today / total)',
      noTab: 'No active https://gemini.google.com tab connected',
      secAccountModel: 'Account Profile, Model & Mode',
      lblProfile: 'Profile',
      btnSwitch: 'Switch',
      btnAdd: '+ Add',
      phProfileId: 'Profile ID (e.g. alt1, pro2)',
      phProfileLabel: 'Display label',
      phMcpApp: 'MCP App Name (Local Shell Mcp)',
      phChipQuery: 'Chip query',
      btnCreate: 'Create',
      lblModel: 'Model',
      lblThink: 'Think',
      toastThinkSwitched: 'Switched thinking level to ',
      btnApply: 'Apply',
      tipRefreshModels: 'Read available models from Gemini Web',
      optClickRefresh: '(Click ↻ to load models)',
      optOffline: '(Extension offline)',
      lblWebMode: 'Mode',
      chatModeChat: 'Chat (Default)',
      chatModeTask: 'Task (Agentic)',
      secContext: 'Session Context Meter',
      turnsUnit: 'turns',
      toolCards: 'Tool cards',
      chkAutoHandoff: 'Auto-handoff at limit',
      handoffQueued: 'Handoff brief queued for next turn',
      btnHandoff: 'Handoff Rollover (/handoff)',
      btnRollingOver: 'Rolling over...',
      btnNewChat: 'New Chat (/new)',
      secUsage: 'Usage Limits & Local Ledger',
      btnRefreshUsage: 'Refresh Official',
      btnSyncing: 'Syncing...',
      lblCurUsage: 'Current Usage (Official)',
      lblWkUsage: 'Weekly Limit (Official)',
      notSynced: 'Not synced yet',
      clickSync: 'Click Refresh Official',
      syncedAt: 'Synced ',
      lastCheck: 'Last check ',
      quotaNoticePrefix: 'Quota notice: ',
      ledger5h: (t, tc, tok) => `5h local: ${t} turns · ${tc} tools · ~${tok} tok`,
      ledgerToday: (t, tc, tok) => `Today local: ${t} turns · ${tc} tools · ~${tok} tok`,
      byModelToday: 'By model (today): ',
      secMcp: 'MCP Prefix Controls',
      hintAutoSave: 'Auto-saved to config.json',
      hintSaving: 'Saving...',
      hintSaved: 'Saved',
      hintSaveErr: 'Save error',
      modeAlways: 'Always',
      modeFirstTurn: 'First Turn',
      modeManual: 'Manual',
      phAppName: 'Connected App Name (e.g. Local Shell Mcp)',
      chkTriggerChip: 'Trigger real @Chip popover',
      optExtraFirst: 'Extra: First turn',
      optExtraAlways: 'Extra: Always',
      phExtraPrefix: 'Optional extra instruction prefix...',
      secUpload: 'Quick Image Upload / Paste',
      chkInjectGemini: 'Inject to Gemini',
      dropTitle: 'Drop image here, click to pick, or press Ctrl+V',
      dropSub: 'Saves to media\\ and copies @img:... for agy CLI',
      uploading: 'Uploading ',
      savedFile: 'Saved',
      injectedOk: 'Injected into Gemini!',
      toastInjected: 'Injected into Gemini & copied @img',
      toastSavedCopy: 'Saved & copied @img directive',
      secMedia: 'Media Gallery',
      chkAutoOpen: 'Auto-open new',
      mediaEmpty: 'No images saved yet.',
      copied: 'Copied ',
      copiedUrl: 'Copied file:/// link',
      toastCreatedProfile: 'Created profile ',
      toastSwitchedProfile: 'Switched to profile ',
      toastLaunchedBrowser: ' & launched browser',
      toastModelsRefreshed: 'Models refreshed',
      toastModelSwitched: 'Switched model to ',
      toastModeSwitched: 'Switched web mode to ',
      toastUsageRefreshed: 'Official usage refreshed',
      toastNewChat: 'Opened new Gemini chat',
      toastHandoffDone: 'Handoff complete! Fresh chat ready.',
      toastNeedProfileId: 'Enter a profile ID (letters/numbers/-/_)',
      toastSelectModel: 'Select a model first',
      updateAvailable: (latest, cur) => `✦ New version v${latest} available (current v${cur}) · run /update in CLI`,
      updateReleaseNotes: 'Release notes',
      extOutdated: (ver, minVer) => `⚠ Extension (${ver}) is older than v${minVer}`,
      btnReloadExt: '↻ Reload Extension',
      btnReloadingExt: 'Reloading...',
      toastExtReloaded: (v) => `Extension reloaded (${v})`,
      toastExtReloadFailed: 'Reload failed; please click Reload in edge://extensions',
    },
  };

  let lang = localStorage.getItem('gwb_lang') || 'zh';
  if (!I18N[lang]) lang = 'zh';
  let currentState = null;
  let configDebounce = 0;
  let toastTimer = 0;

  const $ = (id) => document.getElementById(id);
  const tr = (key) => (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;

  function applyStaticI18n() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    document.title = tr('title');
    $('btnLangToggle').textContent = tr('langBtn');
    document.querySelectorAll('[data-i18n]').forEach((el) => {
      const k = el.getAttribute('data-i18n');
      if (k) el.textContent = tr(k);
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
      const k = el.getAttribute('data-i18n-placeholder');
      if (k) el.setAttribute('placeholder', tr(k));
    });
    document.querySelectorAll('[data-i18n-title]').forEach((el) => {
      const k = el.getAttribute('data-i18n-title');
      if (k) el.setAttribute('title', tr(k));
    });
  }

  function showToast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add('hidden'), 2600);
  }

  async function api(path, opts) {
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.error || ('HTTP ' + res.status));
    }
    return data;
  }

  function renderState(st) {
    if (!st) return;
    currentState = st;

    // Sync initial language from config.json only if user hasn't set localStorage
    if (!localStorage.getItem('gwb_lang') && st.config && st.config.ui && st.config.ui.language && I18N[st.config.ui.language]) {
      lang = st.config.ui.language;
      applyStaticI18n();
    }

    const ext = st.extension;
    const connected = !!st.extension_connected;

    // Header
    const pageUnhealthy = !!(connected && ext && ext.page_healthy === false);
    $('wsDot').classList.toggle('online', connected && !pageUnhealthy);
    const wsBadge = $('wsBadge');
    if (pageUnhealthy) {
      const issue = ext.page_issue || 'unhealthy';
      wsBadge.textContent = issue === 'signed_out' ? 'Signed out' : ('Page issue: ' + issue);
      wsBadge.className = 'pill err';
    } else {
      wsBadge.textContent = connected ? tr('wsConnected') : tr('wsOffline');
      wsBadge.className = 'pill ' + (connected ? 'ok' : 'err');
    }

    const aa = (ext && ext.aa_stats) || {};
    $('aaBadge').textContent = `AA: ${aa.todayClicks || 0}/${aa.totalClicks || 0}`;
    $('tabUrl').textContent = (ext && ext.url) ? ext.url : tr('noTab');

    renderUpdateBanners(st.update, st);

    // Profiles dropdown
    const profCfg = (st.config && st.config.profiles) || { active: 'default', items: {} };
    const sel = $('profileSelect');
    const items = profCfg.items || {};
    const activeId = profCfg.active || 'default';
    sel.innerHTML = '';
    Object.keys(items).forEach((pid) => {
      const opt = document.createElement('option');
      opt.value = pid;
      opt.textContent = `${pid} (${items[pid].label || pid})`;
      if (pid === activeId) opt.selected = true;
      sel.appendChild(opt);
    });

    // Models dropdown
    const modelSel = $('modelSelect');
    const activeModel = (ext && ext.active_model) || '';
    const models = (ext && ext.available_models) || [];
    const list = models.length ? models.slice() : (activeModel ? [activeModel] : []);
    if (activeModel && !list.some((m) => m.toLowerCase() === activeModel.toLowerCase())) {
      list.unshift(activeModel);
    }
    modelSel.innerHTML = '';
    if (!list.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = connected ? tr('optClickRefresh') : tr('optOffline');
      modelSel.appendChild(opt);
    } else {
      list.forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m;
        opt.textContent = m;
        if (m.toLowerCase() === activeModel.toLowerCase()) opt.selected = true;
        modelSel.appendChild(opt);
      });
    }

    // Thinking level segmented control
    const liveThink = ((ext && ext.thinking_level) || '').toLowerCase();
    $('thinkCurrent').textContent = (ext && ext.thinking_level) ? ext.thinking_level : '—';
    document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.think === liveThink);
    });

    // Chat / Task mode segmented control
    const liveMode = ((ext && ext.chat_mode) || (st.config && st.config.gemini_mode) || 'chat').toLowerCase();
    document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.chatmode === liveMode);
    });

    // Context meter
    const sess = st.session || {};
    const estTok = sess.est_total_tokens || 0;
    const hardTok = sess.hard_warn_tokens || 250000;
    const pct = Math.min(100, Math.round((estTok / hardTok) * 100));
    $('contextSummary').textContent = `${sess.turn_count || 0} ${tr('turnsUnit')} · ~${Math.round(estTok / 1000)}K / ${Math.round(hardTok / 1000)}K`;
    const bar = $('contextBar');
    bar.style.width = pct + '%';
    bar.className = 'meter-fill ' + (sess.guard_level === 'hard' ? 'hard' : sess.guard_level === 'soft' ? 'soft' : '');
    $('toolCardStat').textContent = `${tr('toolCards')}: ${sess.tool_card_count || 0}`;
    $('handoffBadge').textContent = sess.has_pending_handoff ? tr('handoffQueued') : '';

    // Official Usage + Local Ledger
    const usage = st.usage || {};
    const off = usage.official || {};
    const notice = usage.quota_notice;
    const noticeEl = $('quotaNotice');
    if (notice && notice.message) {
      noticeEl.textContent = tr('quotaNoticePrefix') + notice.message;
      noticeEl.classList.remove('hidden');
    } else {
      noticeEl.classList.add('hidden');
    }

    if (off.currentPct != null) {
      $('offCurPct').textContent = off.currentPct + '%';
      $('offCurBar').style.width = Math.min(100, off.currentPct) + '%';
      $('offCurBar').className = 'meter-fill ' + (off.currentPct >= 90 ? 'hard' : off.currentPct >= 70 ? 'soft' : '');
      $('offCurReset').textContent = off.currentReset || (off.fetchedAt ? tr('syncedAt') + off.fetchedAt.slice(11, 19) : '');
    } else {
      $('offCurPct').textContent = '—';
      $('offCurBar').style.width = '0%';
      $('offCurReset').textContent = off.note || off.error || tr('notSynced');
    }

    if (off.weeklyPct != null) {
      $('offWkPct').textContent = off.weeklyPct + '%';
      $('offWkBar').style.width = Math.min(100, off.weeklyPct) + '%';
      $('offWkBar').className = 'meter-fill ' + (off.weeklyPct >= 90 ? 'hard' : off.weeklyPct >= 70 ? 'soft' : '');
      $('offWkReset').textContent = off.weeklyReset || '';
    } else {
      $('offWkPct').textContent = '—';
      $('offWkBar').style.width = '0%';
      $('offWkReset').textContent = off.fetchedAt ? tr('lastCheck') + off.fetchedAt.slice(11, 19) : tr('clickSync');
    }

    const r5 = usage.rolling_5h || { turns: 0, tool_cards: 0, est_tokens: 0, by_model: {} };
    const td = usage.today || { turns: 0, tool_cards: 0, est_tokens: 0, by_model: {} };
    $('ledger5h').textContent = I18N[lang].ledger5h(r5.turns, r5.tool_cards, (r5.est_tokens || 0).toLocaleString());
    $('ledgerToday').textContent = I18N[lang].ledgerToday(td.turns, td.tool_cards, (td.est_tokens || 0).toLocaleString());
    const parts = Object.entries(td.by_model || {}).map(([m, s]) => `${m}: ${s.turns}`);
    $('ledgerBreakdown').textContent = parts.length ? tr('byModelToday') + parts.join(' | ') : '';

    // MCP Prefix controls
    const mcp = (st.config && st.config.mcp_prefix) || {};
    const mode = mcp.mode || 'always';
    document.querySelectorAll('#modeSegmented .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.mode === mode);
    });
    if (document.activeElement !== $('cfgAppName')) $('cfgAppName').value = mcp.app_name || 'Local Shell Mcp';
    if (document.activeElement !== $('cfgChipQuery')) $('cfgChipQuery').value = mcp.chip_query || 'Local';
    $('cfgTriggerChip').checked = mcp.trigger_chip !== false;
    $('cfgExtraScope').value = mcp.extra_prefix_scope || 'first_turn';
    if (document.activeElement !== $('cfgExtraPrefix')) $('cfgExtraPrefix').value = mcp.extra_prefix || '';

    const mediaCfg = (st.config && st.config.media) || {};
    $('cfgAutoOpenMedia').checked = !!mediaCfg.auto_open_image;
    const cgCfg = (st.config && st.config.context_guard) || {};
    $('cfgAutoHandoff').checked = !!cgCfg.auto_handoff;
    $('mediaCount').textContent = st.media_count || 0;
  }

  function scheduleSaveConfig() {
    clearTimeout(configDebounce);
    $('saveHint').textContent = tr('hintSaving');
    configDebounce = setTimeout(async () => {
      const activeSeg = document.querySelector('#modeSegmented .seg-btn.active');
      const mode = activeSeg ? activeSeg.dataset.mode : 'always';
      const appName = $('cfgAppName').value.trim() || 'Local Shell Mcp';
      const chipQuery = $('cfgChipQuery').value.trim() || 'Local';
      try {
        const updated = await api('/api/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ui: { language: lang },
            mcp_prefix: {
              mode: mode,
              app_name: appName,
              chip_query: chipQuery,
              trigger_chip: $('cfgTriggerChip').checked,
              fallback_plain_prefix: '@' + appName + ' ',
              extra_prefix: $('cfgExtraPrefix').value,
              extra_prefix_scope: $('cfgExtraScope').value,
            },
            media: {
              auto_open_image: $('cfgAutoOpenMedia').checked,
            },
            context_guard: {
              auto_handoff: $('cfgAutoHandoff').checked,
            },
          }),
        });
        renderState(updated);
        $('saveHint').textContent = tr('hintSaved');
      } catch (err) {
        $('saveHint').textContent = tr('hintSaveErr');
        showToast(err.message);
      }
    }, 300);
  }

  async function loadMedia() {
    try {
      const data = await api('/api/media');
      renderMedia(data.items || []);
    } catch (e) { /* ignore */ }
  }

  function renderMedia(items) {
    $('mediaCount').textContent = items.length;
    const grid = $('mediaGrid');
    if (!items.length) {
      grid.innerHTML = `<div class="small-meta">${tr('mediaEmpty')}</div>`;
      return;
    }
    grid.innerHTML = '';
    items.slice(0, 18).forEach((item) => {
      const card = document.createElement('div');
      card.className = 'media-item';
      const isVideo = String(item.mime_type || '').toLowerCase().startsWith('video/');
      const mediaEl = document.createElement(isVideo ? 'video' : 'img');
      mediaEl.src = item.http_url;
      mediaEl.title = item.path;
      if (isVideo) {
        mediaEl.controls = true;
        mediaEl.muted = true;
        mediaEl.preload = 'metadata';
        mediaEl.style.width = '100%';
        mediaEl.style.maxHeight = '120px';
      } else {
        mediaEl.alt = item.filename;
        mediaEl.onclick = () => api('/api/media/open', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ filename: item.filename }),
        }).catch(() => window.open(item.http_url, '_blank'));
      }

      const acts = document.createElement('div');
      acts.className = 'media-actions';

      const tagPrefix = isVideo ? '@video' : '@img';
      const btnImg = document.createElement('button');
      btnImg.className = 'btn';
      btnImg.textContent = tagPrefix;
      btnImg.onclick = () => {
        const d = item.path.includes(' ') ? `${tagPrefix}:"${item.path}"` : `${tagPrefix}:${item.path}`;
        navigator.clipboard.writeText(d).then(() => showToast(tr('copied') + d));
      };

      const btnLink = document.createElement('button');
      btnLink.className = 'btn';
      btnLink.textContent = 'URL';
      btnLink.onclick = () => {
        navigator.clipboard.writeText(item.file_url).then(() => showToast(tr('copiedUrl')));
      };

      acts.appendChild(btnImg);
      acts.appendChild(btnLink);
      card.appendChild(mediaEl);
      card.appendChild(acts);
      grid.appendChild(card);
    });
  }

  async function uploadFile(file) {
    if (!file) return;
    const fb = $('uploadFeedback');
    fb.textContent = tr('uploading') + (file.name || 'image') + '...';
    fb.classList.remove('hidden');

    const fd = new FormData();
    fd.append('file', file, file.name || 'pasted.png');
    fd.append('inject', $('chkInjectComposer').checked ? 'true' : 'false');

    try {
      const res = await api('/api/media/upload', { method: 'POST', body: fd });
      const dir = res.img_directive || '';
      fb.innerHTML = `${tr('savedFile')} <code>${res.item.filename}</code>` +
        (res.injected ? ` · <strong>${tr('injectedOk')}</strong>` : (res.inject_error ? ` · (${res.inject_error})` : '')) +
        `<br/><code>${dir}</code>`;
      if (dir && navigator.clipboard) {
        navigator.clipboard.writeText(dir).catch(() => {});
      }
      showToast(res.injected ? tr('toastInjected') : tr('toastSavedCopy'));
      loadMedia();
    } catch (err) {
      fb.textContent = err.message;
      showToast(err.message);
    }
  }

  // Hide / Show Gemini browser window
  let browserHidden = false;
  $('btnToggleBrowser').onclick = async () => {
    const action = browserHidden ? 'show' : 'hide';
    try {
      const res = await api('/api/browser/visibility', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      });
      if (res.ok) {
        browserHidden = !!res.hidden;
        $('btnToggleBrowser').textContent = browserHidden ? tr('btnShowBrowser') : tr('btnHideBrowser');
        showToast(browserHidden ? tr('toastBrowserHidden') : tr('toastBrowserShown'));
      } else {
        showToast(res.error || 'No browser window found');
      }
    } catch (err) {
      showToast(err.message);
    }
  };

  // Language switcher
  $('btnLangToggle').onclick = () => {
    lang = lang === 'zh' ? 'en' : 'zh';
    localStorage.setItem('gwb_lang', lang);
    applyStaticI18n();
    if (currentState) renderState(currentState);
    loadMedia();
    api('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ui: { language: lang } }),
    }).catch(() => {});
  };

  // Thinking level switcher
  document.querySelectorAll('#thinkingSegmented .seg-btn').forEach((btn) => {
    btn.onclick = async () => {
      const target = btn.dataset.think;
      try {
        const res = await api('/api/thinking/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target }),
        });
        renderState(res.state);
        showToast(res.ok ? tr('toastThinkSwitched') + target : ((res.result && res.result.error) || 'Failed'));
      } catch (err) {
        showToast(err.message);
      }
    };
  });

  // Chat / Task mode switcher
  document.querySelectorAll('#chatModeSegmented .seg-btn').forEach((btn) => {
    btn.onclick = async () => {
      const target = btn.dataset.chatmode;
      try {
        const res = await api('/api/mode/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target }),
        });
        renderState(res.state);
        showToast(res.ok ? tr('toastModeSwitched') + target.toUpperCase() : ((res.result && res.result.error) || 'Failed'));
      } catch (err) {
        showToast(err.message);
      }
    };
  });

  // Event bindings
  document.querySelectorAll('#modeSegmented .seg-btn').forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll('#modeSegmented .seg-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      scheduleSaveConfig();
    };
  });

  ['cfgAppName', 'cfgChipQuery', 'cfgExtraPrefix'].forEach((id) => {
    $(id).addEventListener('input', scheduleSaveConfig);
  });
  ['cfgTriggerChip', 'cfgExtraScope', 'cfgAutoOpenMedia', 'cfgAutoHandoff'].forEach((id) => {
    $(id).addEventListener('change', scheduleSaveConfig);
  });

  $('btnToggleAddProfile').onclick = () => $('addProfileBox').classList.toggle('hidden');

  $('btnCreateProfile').onclick = async () => {
    const id = $('newProfileId').value.trim();
    if (!id) return showToast(tr('toastNeedProfileId'));
    try {
      const st = await api('/api/profiles/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: id,
          label: $('newProfileLabel').value.trim() || id,
          mcp_app_name: $('newProfileApp').value.trim() || 'Local Shell Mcp',
          chip_query: $('newProfileChip').value.trim() || 'Local',
        }),
      });
      renderState(st);
      $('newProfileId').value = '';
      $('newProfileLabel').value = '';
      $('addProfileBox').classList.add('hidden');
      showToast(tr('toastCreatedProfile') + id);
    } catch (err) {
      showToast(err.message);
    }
  };

  $('btnSwitchProfile').onclick = async () => {
    const id = $('profileSelect').value;
    try {
      const res = await api('/api/profiles/switch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: id, launch: true }),
      });
      renderState(res.state);
      showToast(tr('toastSwitchedProfile') + id + (res.launched ? tr('toastLaunchedBrowser') : ''));
    } catch (err) {
      showToast(err.message);
    }
  };

  $('btnRefreshModels').onclick = async () => {
    try {
      const res = await api('/api/models/list', { method: 'POST' });
      renderState(res.state);
      showToast(tr('toastModelsRefreshed'));
    } catch (err) {
      showToast(err.message);
    }
  };

  $('btnSwitchModel').onclick = async () => {
    const target = $('modelSelect').value;
    if (!target) return showToast(tr('toastSelectModel'));
    try {
      const res = await api('/api/models/switch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target: target }),
      });
      renderState(res.state);
      showToast(res.ok ? tr('toastModelSwitched') + target : (res.result && res.result.error) || 'Failed');
    } catch (err) {
      showToast(err.message);
    }
  };

  $('btnRefreshUsage').onclick = async () => {
    $('btnRefreshUsage').disabled = true;
    $('btnRefreshUsage').textContent = tr('btnSyncing');
    try {
      const res = await api('/api/usage/refresh', { method: 'POST' });
      renderState(res.state);
      showToast(tr('toastUsageRefreshed'));
    } catch (err) {
      showToast(err.message);
    } finally {
      $('btnRefreshUsage').disabled = false;
      $('btnRefreshUsage').textContent = tr('btnRefreshUsage');
    }
  };

  $('btnNewChat').onclick = async () => {
    try {
      const res = await api('/api/session/new', { method: 'POST' });
      renderState(res.state);
      showToast(tr('toastNewChat'));
    } catch (err) {
      showToast(err.message);
    }
  };

  $('btnHandoff').onclick = async () => {
    $('btnHandoff').disabled = true;
    $('btnHandoff').textContent = tr('btnRollingOver');
    try {
      const res = await api('/api/session/handoff', { method: 'POST' });
      renderState(res.state);
      showToast(res.ok ? tr('toastHandoffDone') : (res.error || 'Failed'));
    } catch (err) {
      showToast(err.message);
    } finally {
      $('btnHandoff').disabled = false;
      $('btnHandoff').textContent = tr('btnHandoff');
    }
  };

  // Drag & Drop + Paste
  const dz = $('dropZone');
  dz.onclick = () => $('fileInput').click();
  $('fileInput').onchange = (e) => {
    if (e.target.files && e.target.files[0]) uploadFile(e.target.files[0]);
    e.target.value = '';
  };
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    dz.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]);
  });
  window.addEventListener('paste', (e) => {
    const items = (e.clipboardData && e.clipboardData.items) || [];
    for (const it of items) {
      if (it.type && it.type.startsWith('image/')) {
        const f = it.getAsFile();
        if (f) {
          e.preventDefault();
          uploadFile(f);
          break;
        }
      }
    }
  });

  function connectCompanionWS() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws/companion`);
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === 'STATE') renderState(msg.state);
        else if (msg.type === 'MEDIA_ADDED') loadMedia();
      } catch (e) {}
    };
    ws.onclose = () => setTimeout(connectCompanionWS, 2000);
  }

  let latestUpdateInfo = null;

  function renderUpdateBanners(upd, st) {
    if (upd) latestUpdateInfo = upd;
    const info = upd || latestUpdateInfo;
    const updEl = $('updateBanner');
    if (updEl) {
      if (info && info.has_update && info.latest_version && !info.disabled) {
        const cur = info.current_version || (st && st.bridge_version) || '';
        const text = typeof tr('updateAvailable') === 'function'
          ? tr('updateAvailable')(info.latest_version, cur)
          : `v${info.latest_version}`;
        updEl.innerHTML = '';
        updEl.appendChild(document.createTextNode(text + ' '));
        if (info.release_url) {
          const a = document.createElement('a');
          a.href = info.release_url;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = tr('updateReleaseNotes');
          updEl.appendChild(a);
        }
        updEl.classList.remove('hidden');
      } else {
        updEl.classList.add('hidden');
      }
    }

    const extEl = $('extOutdatedBanner');
    if (extEl && st) {
      if (st.extension_connected && st.extension_outdated && st.extension) {
        const msg = typeof tr('extOutdated') === 'function'
          ? tr('extOutdated')(st.extension.version || '?', st.min_extension_version || '')
          : 'Extension outdated';
        extEl.innerHTML = '';
        const span = document.createElement('span');
        span.textContent = msg;
        const btn = document.createElement('button');
        btn.className = 'notice-btn';
        btn.textContent = tr('btnReloadExt');
        btn.onclick = async () => {
          btn.disabled = true;
          btn.textContent = tr('btnReloadingExt');
          try {
            const res = await api('/api/extension/reload', { method: 'POST' });
            if (res && res.ok && res.reconnected) {
              toast(typeof tr('toastExtReloaded') === 'function' ? tr('toastExtReloaded')(res.new_version || '') : 'Reloaded');
              api('/api/state').then(renderState).catch(() => {});
            } else {
              toast((res && res.error) || tr('toastExtReloadFailed'));
              btn.disabled = false;
              btn.textContent = tr('btnReloadExt');
            }
          } catch (e) {
            toast(tr('toastExtReloadFailed'));
            btn.disabled = false;
            btn.textContent = tr('btnReloadExt');
          }
        };
        extEl.appendChild(span);
        extEl.appendChild(btn);
        extEl.classList.remove('hidden');
      } else {
        extEl.classList.add('hidden');
      }
    }
  }

  applyStaticI18n();
  api('/api/state').then(renderState).catch(() => {});
  api('/api/update/check').then((upd) => renderUpdateBanners(upd, currentState)).catch(() => {});
  loadMedia();
  connectCompanionWS();
})();
