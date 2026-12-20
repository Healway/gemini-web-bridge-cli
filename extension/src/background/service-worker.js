/*
 * Always Allow 自动确认 —— 后台 Service Worker
 * -------------------------------------------------------------
 * 职责：
 *   1. 首次安装写入默认配置、按已授权规则动态注册非静态站点的 content script
 *   2. 维护工具栏角标（session 持久化会话计数 + alarms 定时清角标）
 *   3. 串行汇总本地时区统计、处理快捷键
 */
if (typeof importScripts === 'function') {
  importScripts('/src/shared/config.js');
}

const DYNAMIC_ID = 'aa-dynamic';
const DYNAMIC_AWAKE_ID = 'aa-dynamic-awake';
const STATIC_HOST_RE = /^https:\/\/([^/]+\.)?gemini\.google(\.com)?\//i;
const CLEAR_BADGE_ALARM = 'aa-clear-badge';
const SESSION_CLICKS_KEY = 'aa_session_clicks';
const BADGE_CLEAR_AT_KEY = 'aa_badge_clear_at';
const BADGE_FLASH_MS = 4000;

let fallbackSessionClicks = 0;
let fallbackBadgeClearAt = 0;
let localBadgeTimer = 0;
let statsQueue = Promise.resolve();
let reconcileQueue = Promise.resolve();

/* ---------------------------------------------------------- session 存储助手 */

async function getSessionState() {
  if (chrome.storage && chrome.storage.session) {
    try {
      const res = await chrome.storage.session.get([SESSION_CLICKS_KEY, BADGE_CLEAR_AT_KEY]);
      return {
        sessionClicks: Number(res[SESSION_CLICKS_KEY]) || 0,
        badgeClearAt: Number(res[BADGE_CLEAR_AT_KEY]) || 0
      };
    } catch (e) { /* fallback */ }
  }
  return {
    sessionClicks: fallbackSessionClicks,
    badgeClearAt: fallbackBadgeClearAt
  };
}

async function setSessionState(patch) {
  if (typeof patch.sessionClicks === 'number') fallbackSessionClicks = patch.sessionClicks;
  if (typeof patch.badgeClearAt === 'number') fallbackBadgeClearAt = patch.badgeClearAt;
  if (chrome.storage && chrome.storage.session) {
    try {
      const payload = {};
      if (typeof patch.sessionClicks === 'number') payload[SESSION_CLICKS_KEY] = patch.sessionClicks;
      if (typeof patch.badgeClearAt === 'number') payload[BADGE_CLEAR_AT_KEY] = patch.badgeClearAt;
      await chrome.storage.session.set(payload);
    } catch (e) { /* ignore */ }
  }
}

/* ---------------------------------------------------------------- 动态注入 */

/**
 * 把启用规则里的非静态 http(s) URL 模式转为动态 content script：
 * - 已被 manifest 静态注入覆盖的 Gemini 域名不重复注册
 * - 仅对用户通过「授权站点」显式授予主机权限的域名生效，绝不干扰未授权页面
 */
function reconcileDynamicScripts(config) {
  const run = reconcileQueue.then(function () {
    return _reconcileDynamicScriptsImpl(config);
  }, function () {
    return _reconcileDynamicScriptsImpl(config);
  });
  reconcileQueue = run.catch(function () {});
  return run;
}

async function _reconcileDynamicScriptsImpl(config) {
  const cfg = config || (await AAConfig.load());
  const patterns = new Set();

  for (const rule of (cfg && cfg.rules) || []) {
    if (!rule || rule.enabled === false) continue;
    for (const p of rule.urlPatterns || []) {
      const mp = AAConfig.toMatchPattern(p);
      if (!mp) continue;
      if (STATIC_HOST_RE.test(mp)) continue;
      patterns.add(mp);
    }
  }

  if (!chrome.scripting) return { registered: [], skipped: [] };

  try {
    const existing = await chrome.scripting.getRegisteredContentScripts({ ids: [DYNAMIC_ID, DYNAMIC_AWAKE_ID] });
    if (existing && existing.length) {
      await chrome.scripting.unregisterContentScripts({ ids: existing.map(function (s) { return s.id; }) });
    }
  } catch (e) { /* 未注册过，忽略 */ }

  const candidates = Array.from(patterns);
  if (!candidates.length) return { registered: [], skipped: [] };

  const granted = [];
  const skipped = [];
  for (const p of candidates) {
    let ok = false;
    try {
      ok = await chrome.permissions.contains({ origins: [p] });
    } catch (e) {
      ok = false;
    }
    (ok ? granted : skipped).push(p);
  }

  if (granted.length) {
    try {
      const scripts = [{
        id: DYNAMIC_ID,
        matches: granted,
        js: [
          'src/shared/config.js',
          'src/content/core.js',
          'src/content/engine.js',
          'src/content/boot.js'
        ],
        runAt: 'document_idle',
        allFrames: false,
        persistAcrossSessions: true
      }];
      const s = (cfg && cfg.safety) || {};
      if (cfg && cfg.enabled && !s.onlyWhenVisible && s.keepPageAwake !== false) {
        scripts.push({
          id: DYNAMIC_AWAKE_ID,
          matches: granted,
          js: ['src/content/keep-awake.js'],
          runAt: 'document_start',
          world: 'MAIN',
          allFrames: false,
          persistAcrossSessions: true
        });
      }
      await chrome.scripting.registerContentScripts(scripts);
    } catch (e) {
      console.warn('[AlwaysAllow] 动态注入注册失败', e);
    }
  }

  return { registered: granted, skipped: skipped };
}

/* -------------------------------------------------------------------- 角标 */

async function setBadgeVisual(text, bgColor) {
  if (bgColor) {
    await chrome.action.setBadgeBackgroundColor({ color: bgColor });
    if (chrome.action.setBadgeTextColor) {
      try { await chrome.action.setBadgeTextColor({ color: '#ffffff' }); } catch (e) { /* Chrome < 110 */ }
    }
  }
  await chrome.action.setBadgeText({ text: text });
}

async function clearBadgeIfDue(force) {
  if (localBadgeTimer) {
    clearTimeout(localBadgeTimer);
    localBadgeTimer = 0;
  }
  const config = await AAConfig.load();
  if (!config.enabled) {
    await setSessionState({ badgeClearAt: 0 });
    try { await chrome.alarms.clear(CLEAR_BADGE_ALARM); } catch (e) { /* ignore */ }
    await setBadgeVisual('OFF', '#6b7280');
    return;
  }
  if (!force) {
    const ss = await getSessionState();
    if (ss.badgeClearAt && Date.now() + 200 < ss.badgeClearAt) {
      return; // 有更新的点击延长了展示时间，暂不清除
    }
  }
  await setSessionState({ badgeClearAt: 0 });
  try { await chrome.alarms.clear(CLEAR_BADGE_ALARM); } catch (e) { /* ignore */ }
  await setBadgeVisual('', null);
}

async function updateBadge() {
  const config = await AAConfig.load();
  if (!config.enabled) {
    await clearBadgeIfDue(true);
    return;
  }
  const ss = await getSessionState();
  if (ss.badgeClearAt && Date.now() < ss.badgeClearAt) {
    await setBadgeVisual(String(ss.sessionClicks > 999 ? '999+' : ss.sessionClicks), '#15803d');
    return;
  }
  await setBadgeVisual('', null);
}

async function flashClickBadge(sessionClicks) {
  const clearAt = Date.now() + BADGE_FLASH_MS;
  await setSessionState({ badgeClearAt: clearAt });
  await setBadgeVisual(String(sessionClicks > 999 ? '999+' : sessionClicks), '#15803d');

  // 使用 chrome.alarms 兜底，防止 MV3 Service Worker 休眠导致角标永久卡死
  try {
    await chrome.alarms.clear(CLEAR_BADGE_ALARM);
    chrome.alarms.create(CLEAR_BADGE_ALARM, { when: clearAt });
  } catch (e) { /* ignore */ }

  // 活跃态下的 4s 精确清除，避免打包扩展下 alarm 最小间隔被拉长
  if (localBadgeTimer) clearTimeout(localBadgeTimer);
  localBadgeTimer = setTimeout(function () {
    localBadgeTimer = 0;
    clearBadgeIfDue(false);
  }, BADGE_FLASH_MS + 50);
}

/* -------------------------------------------------------------------- 统计 */

function recordClickSerialized() {
  statsQueue = statsQueue.then(async function () {
    const day = AAConfig.localDayKey();
    const stats = await AAConfig.loadStats();
    if (stats.day !== day) {
      stats.day = day;
      stats.todayClicks = 0;
    }
    stats.totalClicks = (stats.totalClicks || 0) + 1;
    stats.todayClicks = (stats.todayClicks || 0) + 1;
    stats.lastAt = Date.now();
    await AAConfig.saveStats(stats);

    const ss = await getSessionState();
    const nextClicks = ss.sessionClicks + 1;
    await setSessionState({ sessionClicks: nextClicks });
    await flashClickBadge(nextClicks);
  }).catch(function (e) {
    console.warn('[AlwaysAllow] 统计写入异常', e);
  });
  return statsQueue;
}

/* -------------------------------------------------------------------- 事件 */

if (chrome.alarms && chrome.alarms.onAlarm) {
  chrome.alarms.onAlarm.addListener(function (alarm) {
    if (alarm && alarm.name === CLEAR_BADGE_ALARM) {
      clearBadgeIfDue(false);
    }
  });
}

chrome.runtime.onInstalled.addListener(async function (details) {
  const config = await AAConfig.load();
  await AAConfig.save(config); // 补齐新增默认字段
  await reconcileDynamicScripts();
  await updateBadge();
  if (details.reason === 'install' && chrome.runtime && typeof chrome.runtime.openOptionsPage === 'function') {
    try { chrome.runtime.openOptionsPage(); } catch (e) { /* ignore */ }
  }
});

chrome.runtime.onStartup.addListener(async function () {
  await reconcileDynamicScripts();
  await updateBadge();
});

chrome.storage.onChanged.addListener(function (changes, area) {
  if (area !== 'local' || !changes[AAConfig.STORAGE_KEY]) return;
  AAConfig.load().then(async function (config) {
    await reconcileDynamicScripts(config);
    await updateBadge();
  });
});

if (chrome.permissions && chrome.permissions.onAdded) {
  chrome.permissions.onAdded.addListener(function () {
    reconcileDynamicScripts();
  });
}
if (chrome.permissions && chrome.permissions.onRemoved) {
  chrome.permissions.onRemoved.addListener(function () {
    reconcileDynamicScripts();
  });
}

chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg || typeof msg !== 'object') return;

  switch (msg.type) {
    case 'AA_EVENT':
      if (msg.event === 'click') {
        recordClickSerialized();
      }
      return;

    case 'AA_HELLO':
      return;

    case 'AA_GET_STATS':
      (async function () {
        const stats = await AAConfig.loadStats();
        const today = AAConfig.localDayKey();
        if (stats.day !== today) {
          stats.day = today;
          stats.todayClicks = 0;
        }
        const ss = await getSessionState();
        sendResponse({ ok: true, stats: stats, sessionClicks: ss.sessionClicks });
      })();
      return true;

    case 'AA_RECONCILE':
      (async function () {
        const config = msg.config || (await AAConfig.load());
        const out = await reconcileDynamicScripts(config);
        sendResponse({ ok: true, result: out });
      })();
      return true;

    case 'AA_RESET_BADGE':
      (async function () {
        await setSessionState({ sessionClicks: 0, badgeClearAt: 0 });
        await clearBadgeIfDue(true);
      })();
      return;

    default:
      return;
  }
});

if (chrome.commands && chrome.commands.onCommand) {
  chrome.commands.onCommand.addListener(async function (command) {
    if (command !== 'toggle-enabled') return;
    const config = await AAConfig.load();
    config.enabled = !config.enabled;
    await AAConfig.save(config);
    await updateBadge();
  });
}

// Service Worker 冷启动时也校准一次
(async function () {
  await reconcileDynamicScripts();
  await updateBadge();
})();

// Gemini Web Local Bridge WebSocket client (preserves all Always Allow behavior above)
if (typeof importScripts === 'function') {
  importScripts('/src/shared/bridge-bootstrap.js', '/src/background/bridge-ws.js');
}
