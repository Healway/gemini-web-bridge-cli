/*
 * Always Allow 自动确认 —— 共享配置模型
 * -------------------------------------------------------------
 * 经典脚本（非 ES Module），可同时被以下运行环境加载：
 *   1. content script（manifest 中按顺序注入）
 *   2. service worker（importScripts）
 *   3. 选项页 / 弹窗页（<script src>）
 *
 * 暴露：globalThis.AAConfig
 *   - DEFAULTS / clone / merge
 *   - load() / save() / subscribe() / reset()
 *   - uid()
 */
(function (root) {
  'use strict';

  const STORAGE_KEY = 'aa_config';
  const STATS_KEY = 'aa_stats';
  const GEMINI_HOST_PATTERNS = [
    'https://gemini.google.com/*',
    'https://*.gemini.google.com/*',
    'https://*.gemini.google/*'
  ];

  function uid(prefix) {
    return (prefix || 'id') + '_' + Math.random().toString(36).slice(2, 7) + Date.now().toString(36).slice(-3);
  }

  /** 判断 URL 是否为可注入的普通 http(s) 页面 */
  function isHttpUrl(url) {
    if (!url || typeof url !== 'string') return false;
    try {
      const parsed = new URL(url);
      return parsed.protocol === 'http:' || parsed.protocol === 'https:';
    } catch (e) {
      return false;
    }
  }

  /** 将规则中的 http(s) URL 模式规范化为 Chrome match pattern（用于权限与动态注册） */
  function toMatchPattern(pattern) {
    const raw = String(pattern || '').trim();
    if (!raw || raw.slice(0, 3).toLowerCase() === 're:') return null;
    if (!/^https?:\/\//i.test(raw)) return null;
    try {
      // 剔除 #hash 与 ?query（Chrome MatchPattern 不接受 fragment，且对 query 不友好）
      const cleaned = raw.split('#')[0].split('?')[0];
      const m = cleaned.match(/^(https?:\/\/)([^/]+)(\/.*)?$/i);
      if (!m) return null;
      const scheme = m[1].toLowerCase();
      // 剥离 :port（Chrome host match pattern 中不带端口即可匹配该主机所有端口，且权限 API 拒绝带端口）
      const host = m[2].replace(/:\d+$/, '');
      if (!host) return null;
      let path = m[3] || '/*';
      if (path.indexOf('*') === -1) {
        path = path + '*';
      }
      return scheme + host + path;
    } catch (e) {
      return null;
    }
  }

  /** 判断 URL 是否属于默认静态覆盖的 Gemini 域名 */
  function isGeminiUrl(url) {
    if (!url || typeof url !== 'string') return false;
    try {
      const parsed = new URL(url);
      if (parsed.protocol !== 'https:') return false;
      const host = parsed.hostname.toLowerCase();
      return host === 'gemini.google.com' ||
        host.endsWith('.gemini.google.com') ||
        host === 'gemini.google' ||
        host.endsWith('.gemini.google');
    } catch (e) {
      return false;
    }
  }

  /** 判断一条 URL 规则模式是否指向 Gemini 域名 */
  function isGeminiPattern(pattern) {
    const raw = String(pattern || '').trim();
    if (!raw) return false;
    if (raw.slice(0, 3).toLowerCase() === 're:') {
      return /gemini\\?\.google(\\.com)?/i.test(raw);
    }
    const sample = raw.replace(/\*/g, 'sub').replace(/\?/g, 'x');
    return isGeminiUrl(sample);
  }

  /** 返回本地时区的 YYYY-MM-DD 日期键 */
  function localDayKey(date) {
    const d = date instanceof Date ? date : new Date();
    try {
      const key = d.toLocaleDateString('sv-SE');
      if (/^\d{4}-\d{2}-\d{2}$/.test(key)) return key;
    } catch (e) { /* fallback below */ }
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + day;
  }

  /* ---------------------------------------------------------------
   * 默认规则：针对 Google Gemini 的「工具调用确认卡片」
   * 真实 DOM（2026-11 实测）：
   *   <remy-confirmation-card-v2 class="collapsible draft-approval">
   *     <gem-banner class="remy-confirmation-card-v2 ...">
   *       <div class="v2-body-content">
   *         <div class="body-row body-row--disclosure">
   *           <p>Let Gemini use <strong>plan manage</strong>?</p>
   *         </div>
   *         <div class="button-row">
   *           <div class="button-group">
   *             <gem-button class="secondary-button"><button>Don't allow</button></gem-button>
   *             <gem-button class="secondary-button"><button>Allow once</button></gem-button>
   *             <gem-button class="primary-button"><button>Always allow</button></gem-button>
   *           </div>
   *         </div>
   *       </div>
   *     </gem-banner>
   *   </remy-confirmation-card-v2>
   * --------------------------------------------------------------- */
  function defaultGeminiRule() {
    return {
      id: 'gemini',
      name: 'Google Gemini · 工具确认卡片',
      enabled: true,
      urlPatterns: [
        'https://gemini.google.com/*',
        'https://*.gemini.google.com/*',
        'https://*.gemini.google/*'
      ],
      requireContainer: true,
      containerSelectors: [
        'remy-confirmation-card-v2',
        'gem-banner.remy-confirmation-card-v2',
        'div:has(> button[data-testid="confirmation-primary-button-0"])'
      ],
      strategies: [
        {
          id: 's_card_last',
          type: 'card-last',
          matchMode: 'exact',
          value: '*',
          scope: '',
          enabled: true,
          note: '首选，语言无关：确认卡片按钮组里最右（DOM 最后）的那个按钮'
        },
        {
          id: 's_text_exact',
          type: 'text',
          matchMode: 'exact',
          value: 'Always allow',
          scope: '',
          enabled: true,
          note: '首选：按钮可见文字精确匹配（忽略大小写与空白差异）'
        },
        {
          id: 's_text_regex',
          type: 'text',
          matchMode: 'regex',
          value: '^(always allow|始终允许|总是允许|永久允许)$',
          scope: '',
          enabled: true,
          note: '中文界面 / 文案微调时的兜底正则'
        },
        {
          id: 's_aria',
          type: 'aria',
          matchMode: 'exact',
          value: 'Always allow',
          scope: '',
          enabled: true,
          note: '无障碍标签匹配（纯图标按钮或内层文字被拆分时有效）'
        },
        {
          id: 's_css_primary',
          type: 'css',
          matchMode: 'exact',
          value: '.button-group gem-button.primary-button button, button[data-testid="confirmation-primary-button-0"]',
          scope: '',
          enabled: true,
          note: '结构兜底：Material/React 主操作按钮。仍须通过容器 + 卡片文案 + 禁用词三重校验'
        }
      ]
    };
  }

  const DEFAULTS = {
    schema: 1,
    enabled: true,
    debug: false,
    dryRun: false,
    rules: [defaultGeminiRule()],
    timing: {
      /* 首屏：等页面稳定后再扫第一次 */
      initialDelayMs: 150,
      /* DOM 变化后的防抖，避免流式输出时高频扫描 */
      mutationDebounceMs: 120,
      /* 两次扫描的最小间隔（节流） */
      minScanIntervalMs: 150,
      /* 刚打开页面时的快速轮询窗口：延迟弹窗多出现在这段时间 */
      fastPollWindowMs: 20000,
      fastPollMs: 400,
      /* 静默期心跳，兜底「DOM 未变化但按钮变为可点」这类情况 */
      idlePollMs: 1500,
      /* 点击后多久校验卡片是否消失 */
      verifyAfterClickMs: 800,
      /* 重试退避基数（第 n 次重试等待 n * base） */
      retryBackoffMs: 400,
      maxAttempts: 2,
      /* 同一张卡片（按卡片文案指纹）在窗口内最多点几次 */
      maxClicksPerCard: 10,
      cardWindowMs: 60000,
      /* 全局节流，防炸 */
      minIntervalMs: 800,
      maxClicksPerMinute: 40
    },
    safety: {
      /* 必须落在容器内才允许点击 */
      requireContainer: true,
      /* 命中禁用词直接拒绝 */
      denyKeywords: [
        "don't", 'do not', 'deny', 'never', 'cancel', 'block', 'revoke',
        '不要', '不允许', '拒绝', '取消', '禁止'
      ],
      /* 卡片正文必须包含其中之一，防止误点其它主按钮。
       * 中英文两套都留着：Gemini 的界面语言跟随账号/浏览器，同一卡片会呈现不同文案。
       * 以 re: 开头则按正则处理，改版时只改配置不改代码。 */
      cardTextIncludes: [],
      cardTextIncludesMode: 'any',
      /* 卡片按钮组至少要有几个按钮才认作"确认卡片"（语言无关的结构判据） */
      minCardButtons: 2,
      /* 同一策略命中多张卡片时，优先点击视口内、且文档顺序最新的那张 */
      preferInViewport: true,
      /* 鼠标正悬停在按钮附近时让路，避免抢用户的操作 */
      skipIfUserHovering: true,
      hoverWindowMs: 700,
      /* 标签页在后台时是否也点 */
      onlyWhenVisible: false,
      /* 后台保活：让页面始终认为自己处于前台可见，避免切走标签页后停止渲染确认卡片 */
      keepPageAwake: true,
      /* 卡片折叠时先展开（aria-expanded=false 的 disclosure 行） */
      autoExpand: true,
      /* 点击前短暂描边，便于观察（不影响点击） */
      debugHighlight: true
    }
  };

  function clone(value) {
    if (Array.isArray(value)) return value.map(clone);
    if (value && typeof value === 'object') {
      const out = {};
      for (const k of Object.keys(value)) out[k] = clone(value[k]);
      return out;
    }
    return value;
  }

  function isPlainObject(v) {
    return !!v && typeof v === 'object' && !Array.isArray(v);
  }

  /**
   * 用 patch 覆盖 base：数组整体替换，对象递归合并，保证新版本新增的默认字段自动补齐。
   */
  function merge(base, patch) {
    if (!isPlainObject(patch)) return base;
    for (const k of Object.keys(patch)) {
      const pv = patch[k];
      if (Array.isArray(pv)) base[k] = clone(pv);
      else if (isPlainObject(pv)) {
        base[k] = isPlainObject(base[k]) ? merge(base[k], pv) : clone(pv);
      } else if (pv !== undefined) base[k] = pv;
    }
    return base;
  }

  function sanitizeConfig(raw) {
    const merged = merge(clone(DEFAULTS), isPlainObject(raw) ? raw : {});
    if (!Array.isArray(merged.rules)) merged.rules = [defaultGeminiRule()];
    merged.rules = merged.rules.filter(isPlainObject).map(function (r, idx) {
      const strategies = Array.isArray(r.strategies)
        ? r.strategies.filter(isPlainObject).map(function (st) {
            return {
              id: typeof st.id === 'string' && st.id ? st.id : uid('s'),
              type: ['card-last', 'text', 'css', 'aria'].indexOf(st.type) !== -1 ? st.type : 'text',
              matchMode: ['exact', 'contains', 'regex'].indexOf(st.matchMode) !== -1 ? st.matchMode : 'exact',
              value: st.value == null ? '' : String(st.value),
              scope: st.scope == null ? '' : String(st.scope),
              enabled: st.enabled !== false,
              note: st.note ? String(st.note) : undefined
            };
          })
        : [];
      const containerSelectors = Array.isArray(r.containerSelectors) ? r.containerSelectors.map(String).filter(Boolean) : [];
      const ruleId = typeof r.id === 'string' && r.id ? r.id : uid('rule_' + idx);
      if (ruleId === 'gemini') {
        const reactSel = 'div:has(> button[data-testid="confirmation-primary-button-0"])';
        for (const stale of [
          'div:has(> button[data-testid="confirmation-primary-button-0"]):has(> button[data-testid^="confirmation-secondary-button-"])',
          'div:has(button[data-testid="confirmation-primary-button-0"]):has(button[data-testid^="confirmation-secondary-button-"])'
        ]) {
          const idx = containerSelectors.indexOf(stale);
          if (idx !== -1) containerSelectors.splice(idx, 1);
        }
        if (containerSelectors.indexOf(reactSel) === -1) {
          containerSelectors.push(reactSel);
        }
      }
      return {
        id: ruleId,
        name: r.name == null ? '未命名规则' : String(r.name),
        enabled: r.enabled !== false,
        urlPatterns: Array.isArray(r.urlPatterns) ? r.urlPatterns.map(String).filter(Boolean) : [],
        requireContainer: r.requireContainer !== false,
        containerSelectors: containerSelectors,
        strategies: strategies
      };
    });
    return merged;
  }

  function load() {
    return new Promise(function (resolve) {
      try {
        chrome.storage.local.get([STORAGE_KEY], function (res) {
          if (chrome.runtime && chrome.runtime.lastError) {
            resolve(clone(DEFAULTS));
            return;
          }
          const stored = res && res[STORAGE_KEY];
          resolve(sanitizeConfig(stored || {}));
        });
      } catch (e) {
        resolve(clone(DEFAULTS));
      }
    });
  }

  function save(config) {
    return new Promise(function (resolve, reject) {
      try {
        const clean = sanitizeConfig(config);
        const payload = {};
        payload[STORAGE_KEY] = clean;
        chrome.storage.local.set(payload, function () {
          if (chrome.runtime && chrome.runtime.lastError) {
            reject(new Error(chrome.runtime.lastError.message || 'storage.set failed'));
            return;
          }
          resolve(clean);
        });
      } catch (e) {
        reject(e);
      }
    });
  }

  function reset() {
    const fresh = clone(DEFAULTS);
    return save(fresh);
  }

  function subscribe(fn) {
    const listener = function (changes, area) {
      if (area !== 'local' || !changes[STORAGE_KEY]) return;
      load().then(fn);
    };
    chrome.storage.onChanged.addListener(listener);
    return function () { chrome.storage.onChanged.removeListener(listener); };
  }

  function loadStats() {
    return new Promise(function (resolve) {
      try {
        chrome.storage.local.get([STATS_KEY], function (res) {
          if (chrome.runtime && chrome.runtime.lastError) {
            resolve({ totalClicks: 0, todayClicks: 0, day: '', lastAt: 0 });
            return;
          }
          resolve((res && res[STATS_KEY]) || { totalClicks: 0, todayClicks: 0, day: '', lastAt: 0 });
        });
      } catch (e) {
        resolve({ totalClicks: 0, todayClicks: 0, day: '', lastAt: 0 });
      }
    });
  }

  function saveStats(stats) {
    return new Promise(function (resolve) {
      try {
        const payload = {};
        payload[STATS_KEY] = stats;
        chrome.storage.local.set(payload, function () {
          void (chrome.runtime && chrome.runtime.lastError);
          resolve(stats);
        });
      } catch (e) {
        resolve(stats);
      }
    });
  }

  root.AAConfig = {
    STORAGE_KEY: STORAGE_KEY,
    STATS_KEY: STATS_KEY,
    GEMINI_HOST_PATTERNS: GEMINI_HOST_PATTERNS,
    DEFAULTS: DEFAULTS,
    defaultGeminiRule: defaultGeminiRule,
    sanitizeConfig: sanitizeConfig,
    isHttpUrl: isHttpUrl,
    toMatchPattern: toMatchPattern,
    isGeminiUrl: isGeminiUrl,
    isGeminiPattern: isGeminiPattern,
    localDayKey: localDayKey,
    clone: clone,
    merge: merge,
    uid: uid,
    load: load,
    save: save,
    reset: reset,
    subscribe: subscribe,
    loadStats: loadStats,
    saveStats: saveStats
  };
})(typeof globalThis !== 'undefined' ? globalThis : self);
