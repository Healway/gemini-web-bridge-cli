/*
 * Always Allow 自动确认 —— 定位与安全判定核心（纯 DOM，无 chrome.* 依赖）
 * -------------------------------------------------------------
 * 这一层只做三件事：找候选、判安全、挑目标。
 * 不做点击、不做调度，因此可以直接注入任意页面单独验证（选项页的"测试"功能就是这么用的）。
 *
 * 暴露：globalThis.AACore
 */
(function (root) {
  'use strict';

  const CANDIDATE_SELECTOR = [
    'button',
    '[role="button"]',
    'a[href]',
    '[role="menuitem"]',
    'input[type="button"]',
    'input[type="submit"]'
  ].join(',');

  const NBSP_RE = /[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\ufeff]/g;

  /** 文本归一化：统一空白、大小写，便于中英文与排版差异下的稳定比较 */
  function normalize(text) {
    return String(text == null ? '' : text)
      .replace(NBSP_RE, ' ')
      .replace(/[\r\n\t]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  }

  /** 元素可见文字：优先 innerText（贴合用户可见），退化到 textContent */
  function visibleText(el) {
    if (!el) return '';
    return normalize(el.innerText != null ? el.innerText : el.textContent);
  }

  /** 无障碍标签：aria-label / aria-labelledby / title */
  function ariaText(el) {
    if (!el || !el.getAttribute) return '';
    const label = el.getAttribute('aria-label');
    if (label) return normalize(label);
    const by = el.getAttribute('aria-labelledby');
    if (by) {
      const parts = by.split(/\s+/)
        .map(function (id) {
          const n = el.ownerDocument && el.ownerDocument.getElementById(id);
          return n ? n.textContent : '';
        })
        .filter(Boolean);
      if (parts.length) return normalize(parts.join(' '));
    }
    return normalize(el.getAttribute('title') || '');
  }

  function isCssVisible(el) {
    if (!el || !el.isConnected) return false;
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      const style = root.getComputedStyle(cur);
      if (!style || style.visibility === 'hidden' || style.display === 'none' || Number(style.opacity) === 0 ||
          cur.hidden || cur.getAttribute('aria-hidden') === 'true') {
        return false;
      }
    }
    return true;
  }

  function isVisible(el) {
    if (!isCssVisible(el)) return false;
    const rect = el.getBoundingClientRect();
    if (rect.width >= 2 && rect.height >= 2) return true;
    // Hidden/offscreen Chromium windows (e.g. Bridge background Edge) can report 0x0 rects
    // even while the React confirmation card is mounted and clickable.
    const keepAwake = !!(document.documentElement && document.documentElement.dataset.aaKeepAwake === '1');
    if (keepAwake && el.matches && el.matches('button[data-testid="confirmation-primary-button-0"], div:has(> button[data-testid="confirmation-primary-button-0"])')) {
      return true;
    }
    return false;
  }

  /** 禁用态判定：覆盖原生 disabled、aria-disabled 与 Material / Gemini 的样式类 */
  function isDisabled(el) {
    if (!el || !el.getAttribute) return true;
    if (el.disabled === true) return true;
    if (normalize(el.getAttribute('aria-disabled')) === 'true') return true;
    if (el.classList && (el.classList.contains('mat-mdc-button-disabled') || el.classList.contains('lm-disabled'))) return true;
    if (el.closest && el.closest('.lm-disabled, .gem-button-disabled, .mat-mdc-button-disabled, [aria-disabled="true"]')) return true;
    const style = root.getComputedStyle(el);
    if (style.pointerEvents === 'none') return true;
    return false;
  }

  /** 元素是否与视口相交：历史轮次留在 DOM 里的旧卡片会被滚到视口外，靠这个区分 */
  function inViewport(el) {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    return r.bottom > 0 && r.top < root.innerHeight && r.right > 0 && r.left < root.innerWidth;
  }

  /** 比较两个节点的文档顺序：x 在 y 之前返回 -1 */
  function compareDomOrder(x, y) {
    if (x === y) return 0;
    const pos = x.compareDocumentPosition(y);
    if (pos & 4 /* DOCUMENT_POSITION_FOLLOWING */) return -1;
    if (pos & 2 /* DOCUMENT_POSITION_PRECEDING */) return 1;
    return 0;
  }

  /**
   * 命中测试：按钮中心点最上层元素必须是自己（或自己的后代 / 祖先）。
   * 用于识别"按钮被遮罩层 / 加载骨架屏 / 另一个弹窗挡住"的情况，避免点空。
   */
  function hitTest(el) {
    const rect = el.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    if (cx < 0 || cy < 0 || cx > root.innerWidth || cy > root.innerHeight) {
      // 不在视口内：交给调用方滚动后复检，这里不阻断
      return true;
    }
    const top = (el.ownerDocument || document).elementFromPoint(cx, cy);
    if (!top) return true;
    if (top === el) return true;
    if (el.contains(top)) return true;
    if (top.contains && top.contains(el)) return true;
    return false;
  }

  function matchesText(text, value, mode) {
    const hay = normalize(text);
    const needle = String(value == null ? '' : value);
    switch (mode) {
      case 'contains':
        return hay.indexOf(normalize(needle)) !== -1;
      case 'regex':
        try {
          return new RegExp(needle, 'i').test(String(text == null ? '' : text).trim());
        } catch (e) {
          return false;
        }
      case 'exact':
      default:
        return hay === normalize(needle);
    }
  }

  /**
   * 文案指纹匹配：普通项按"归一化子串"比较；re: 开头按正则（不区分大小写）。
   * 这样 UI 文案改版时只改配置，不用改代码。
   */
  function matchesNeedle(text, needle) {
    const raw = String(needle == null ? '' : needle).trim();
    if (!raw) return false;
    if (raw.slice(0, 3).toLowerCase() === 're:') {
      try {
        return new RegExp(raw.slice(3), 'i').test(String(text == null ? '' : text));
      } catch (e) {
        return false;
      }
    }
    return normalize(text).indexOf(normalize(raw)) !== -1;
  }

  function globToRegExp(pattern) {
    const escaped = String(pattern)
      .replace(/[.+^${}()|[\]\\]/g, '\\$&')
      .replace(/\*/g, '.*')
      .replace(/\?/g, '.');
    return new RegExp('^' + escaped + '$', 'i');
  }

  /**
   * URL 匹配：支持三种写法
   *   https://gemini.google.com/*      通配（* 匹配任意字符）
   *   https://example.com/chat         前缀匹配
   *   re:^https://.*\.example\.com/    正则（re: 前缀）
   */
  function matchesUrl(url, patterns) {
    if (!url || !patterns || !patterns.length) return false;
    for (let i = 0; i < patterns.length; i++) {
      const raw = String(patterns[i] || '').trim();
      if (!raw) continue;
      if (raw.slice(0, 3).toLowerCase() === 're:') {
        try {
          if (new RegExp(raw.slice(3)).test(url)) return true;
        } catch (e) { /* 非法正则忽略 */ }
        continue;
      }
      if (/[*?]/.test(raw)) {
        if (globToRegExp(raw).test(url)) return true;
        continue;
      }
      if (url.indexOf(raw) === 0) return true;
    }
    return false;
  }

  function safeQueryAll(scopeEl, selector) {
    try {
      return Array.prototype.slice.call(scopeEl.querySelectorAll(selector));
    } catch (e) {
      return [];
    }
  }

  function safeClosest(el, selector) {
    try {
      return el.closest ? el.closest(selector) : null;
    } catch (e) {
      return null;
    }
  }

  function closestIn(el, selectors) {
    for (let i = 0; i < (selectors || []).length; i++) {
      const sel = String(selectors[i] || '').trim();
      if (!sel) continue;
      const hit = safeClosest(el, sel);
      if (hit) return hit;
    }
    return null;
  }

  function uniqueNodes(list) {
    if (!list || list.length < 2) return list || [];
    return Array.from(new Set(list));
  }

  function requiresContainer(rule, safety) {
    return (safety ? safety.requireContainer !== false : true) && (!rule || rule.requireContainer !== false);
  }

  /** 按策略收集候选元素（不做安全过滤） */
  function collectCandidates(doc, strategy) {
    const out = [];
    if (!strategy || strategy.enabled === false) return out;
    const value = String(strategy.value == null ? '' : strategy.value);
    if (!value) return out;

    const roots = strategy.scope
      ? safeQueryAll(doc, strategy.scope)
      : [doc];
    if (!roots.length) return out;

    const type = strategy.type || 'css';

    if (type === 'css') {
      for (let i = 0; i < roots.length; i++) {
        out.push.apply(out, safeQueryAll(roots[i], value));
      }
      return uniqueNodes(out);
    }

    // text / aria：遍历可点击元素池逐个人工比对，比 CSS :has-text 更可控
    for (let i = 0; i < roots.length; i++) {
      const pool = safeQueryAll(roots[i], CANDIDATE_SELECTOR);
      for (let j = 0; j < pool.length; j++) {
        const el = pool[j];
        const label = type === 'aria' ? (ariaText(el) || visibleText(el)) : (visibleText(el) || ariaText(el));
        if (!label) continue;
        if (matchesText(label, value, strategy.matchMode || 'exact')) out.push(el);
      }
    }
    return uniqueNodes(out);
  }

  /**
   * 语言无关定位：在每张确认卡片的按钮组里，取"最右"（DOM 顺序最后）的那个可点按钮。
   * Gemini 的按钮组顺序恒为 [拒绝, 允许一次, 完全允许]，因此最后一项就是最宽松的授权。
   * 不依赖任何文案，界面语言改成什么都能命中；文案判据降级为可选保险。
   */
  function collectCardLast(doc, rule, safety) {
    const out = [];
    const selectors = (rule.containerSelectors || []).filter(Boolean);
    if (!selectors.length) return out;
    const minBtns = (safety && safety.minCardButtons) || 2;
    const cards = safeQueryAll(doc, selectors.join(','));

    for (let i = 0; i < cards.length; i++) {
      const card = cards[i];
      // React/Neon confirmation cards: primary button may sit in its own wrapper div;
      // verify a sibling/same-response secondary button exists before accepting.
      const reactPrimary = card.querySelector ? card.querySelector('button[data-testid="confirmation-primary-button-0"]') : null;
      if (reactPrimary && isVisible(reactPrimary) && !isDisabled(reactPrimary)) {
        const respScope = safeClosest(reactPrimary, '[data-test-id="model-response"], model-response') || card.parentElement || doc;
        const secBtns = safeQueryAll(respScope, 'button[data-testid^="confirmation-secondary-button-"]').filter(function (b) {
          return isCssVisible(b) && !isDisabled(b);
        });
        if (secBtns.length >= 1) {
          out.push(reactPrimary);
          continue;
        }
      }
      const groups = safeQueryAll(card, '.button-group');
      const group = groups.length ? groups[groups.length - 1] : card;
      const btns = safeQueryAll(group, 'button, [role="button"]');
      if (btns.length < minBtns) continue;

      for (let j = btns.length - 1; j >= 0; j--) {
        const b = btns[j];
        if (!isVisible(b) || isDisabled(b)) continue;
        out.push(b);
        break;
      }
    }
    return uniqueNodes(out);
  }

  /** 卡片指纹：用于"同一张卡片不重复点" */
  function fingerprint(text, extra) {
    const base = normalize(text).slice(0, 240);
    let hash = 0;
    for (let i = 0; i < base.length; i++) {
      hash = (hash * 31 + base.charCodeAt(i)) | 0;
    }
    return (extra ? normalize(extra).slice(0, 40) + '|' : '') + (hash >>> 0).toString(36);
  }

  /** 生成可读的元素路径，用于日志与设置页展示 */
  function describe(el) {
    if (!el) return '';
    if (!el.tagName) return String(el);
    let out = el.tagName.toLowerCase();
    if (el.id) out += '#' + el.id;
    const cls = (el.className && typeof el.className === 'string')
      ? el.className.trim().split(/\s+/).filter(function (c) { return c && c.indexOf('ng-') !== 0; }).slice(0, 3)
      : [];
    if (cls.length) out += '.' + cls.join('.');
    const text = visibleText(el).slice(0, 30);
    if (text) out += ' "' + text + '"';
    return out;
  }

  /**
   * 单元素安全判定。返回 { ok, reason, card, cardText }
   */
  function validate(el, rule, safety, strategy) {
    if (!el || !el.isConnected) return { ok: false, reason: 'detached' };
    if (isDisabled(el)) return { ok: false, reason: 'disabled' };
    if (!isVisible(el)) return { ok: false, reason: 'invisible' };

    const text = visibleText(el);
    const aria = ariaText(el);
    const label = text || aria;
    if (!label) return { ok: false, reason: 'no-label' };

    // 1) 禁用词：同时校验可见文字与 aria-label，绝不点"不要/拒绝/取消"
    const denyHaystack = (text && aria && text !== aria) ? (text + ' ' + aria) : label;
    const denies = (safety && safety.denyKeywords) || [];
    for (let i = 0; i < denies.length; i++) {
      const kw = normalize(denies[i]);
      if (kw && denyHaystack.indexOf(kw) !== -1) return { ok: false, reason: 'deny-keyword:' + denies[i] };
    }

    // 2) 容器约束：同时尊重全局 safety.requireContainer 与单条规则的 rule.requireContainer
    const selectors = (rule && rule.containerSelectors) || [];
    const needContainer = requiresContainer(rule, safety);
    const card = needContainer ? closestIn(el, selectors) : (closestIn(el, selectors) || safeClosest(el, '[role="dialog"]'));
    if (needContainer && !card) return { ok: false, reason: 'outside-container' };

    const cardText = card ? normalize(card.innerText || card.textContent) : '';

    // 3) 卡片文案指纹：确认这是"让 Gemini 使用某工具"的授权卡片
    const needles = (safety && safety.cardTextIncludes) || [];
    if (card && needles.length) {
      const mode = (safety && safety.cardTextIncludesMode) || 'any';
      const hit = mode === 'all'
        ? needles.every(function (n) { return matchesNeedle(cardText, n); })
        : needles.some(function (n) { return matchesNeedle(cardText, n); });
      if (!hit) return { ok: false, reason: 'card-text-mismatch' };
    }

    // 4) 遮挡检测
    if (!hitTest(el)) return { ok: false, reason: 'covered' };

    return { ok: true, card: card, cardText: cardText, text: text || aria };
  }

  /**
   * 主入口：按策略顺序查找可点击目标。
   * 返回 { target, strategy, text, card, cardText, rejected[], containers, tried }
   *
   * 选择规则（重要）：
   *   Gemini 不销毁历史轮次的确认卡片，DOM 里可能同时存在多张。
   *   因此同一策略内命中多个按钮时，优先"在视口内"，其次"文档顺序最靠后（最新）"，
   *   避免去点用户已经划过去的旧卡片。
   */
  function findTarget(doc, rule, safety) {
    const result = {
      target: null,
      strategy: null,
      text: '',
      card: null,
      cardText: '',
      rejected: [],
      containers: 0,
      tried: 0
    };
    if (!doc || !rule) return result;

    const needContainer = requiresContainer(rule, safety);
    const containerSelectors = (rule.containerSelectors || []).filter(Boolean);

    // 快路径：容器不存在直接返回，心跳扫描的代价接近于零
    if (needContainer) {
      result.containers = containerSelectors.length
        ? safeQueryAll(doc, containerSelectors.join(',')).filter(isVisible).length
        : 0;
      if (!result.containers) return result;
    }

    const strategies = (rule.strategies || []).filter(function (s) {
      return s && s.enabled !== false && (s.value || s.type === 'card-last');
    });

    for (let i = 0; i < strategies.length; i++) {
      const strategy = strategies[i];
      const candidates = strategy.type === 'card-last'
        ? collectCardLast(doc, rule, safety)
        : collectCandidates(doc, strategy);
      result.tried += candidates.length;

      const valid = [];
      for (let j = 0; j < candidates.length; j++) {
        const el = candidates[j];
        const verdict = validate(el, rule, safety, strategy);
        if (verdict.ok) {
          valid.push({ el: el, verdict: verdict });
        } else {
          result.rejected.push({
            text: visibleText(el).slice(0, 40),
            strategy: strategy.id || strategy.type,
            reason: verdict.reason,
            path: describe(el)
          });
        }
      }
      if (!valid.length) continue;

      const preferView = !safety || safety.preferInViewport !== false;
      if (valid.length > 1) {
        valid.sort(function (a, b) {
          if (preferView) {
            const av = inViewport(a.el) ? 1 : 0;
            const bv = inViewport(b.el) ? 1 : 0;
            if (av !== bv) return bv - av;
          }
          // 文档顺序靠后的（更新的那一轮）优先
          return compareDomOrder(b.el, a.el);
        });
      }

      const chosen = valid[0];
      result.target = chosen.el;
      result.strategy = strategy;
      result.text = chosen.verdict.text || visibleText(chosen.el);
      result.card = chosen.verdict.card || null;
      result.cardText = chosen.verdict.cardText || '';
      result.fingerprint = fingerprint(result.cardText, result.text);
      result.alternatives = valid.length - 1;
      return result;
    }
    return result;
  }

  /**
   * 折叠态卡片：先展开再找按钮。
   * Gemini 的授权卡片在部分布局下默认收起，只显示 "Let Gemini use xxx?" 这一行。
   * 在后台标签页模式（onlyWhenVisible: false）下，若长输出把折叠卡片顶出视口，
   * 当视口内没有待展开卡片时，放宽限制并展开文档顺序最新的那张折叠卡片。
   */
  function expandIfCollapsed(doc, rule, safety) {
    if (!rule || !requiresContainer(rule, safety)) return 0;
    if (safety && safety.autoExpand === false) return 0;
    const selectors = (rule.containerSelectors || []).filter(Boolean);
    if (!selectors.length) return 0;

    const containers = uniqueNodes(safeQueryAll(doc, selectors.join(',')));
    const allowOffscreen = !safety || !safety.onlyWhenVisible;
    const inViewRows = [];
    const offscreenRows = [];
    const seenRows = new Set();

    for (let i = 0; i < containers.length; i++) {
      const card = containers[i];
      if (!isVisible(card)) continue;
      // 卡片里已经有可点的动作按钮（排除折叠展开把手自身），不需要展开
      const hasAction = safeQueryAll(card, CANDIDATE_SELECTOR).some(function (b) {
        if (b.getAttribute && b.getAttribute('aria-expanded') === 'false') return false;
        if (b.closest && b.closest('[aria-expanded="false"]')) return false;
        return isVisible(b) && !isDisabled(b) && visibleText(b);
      });
      if (hasAction) continue;

      const rows = safeQueryAll(card, '[aria-expanded="false"]');
      let toggleRow = null;
      for (let j = 0; j < rows.length; j++) {
        const row = rows[j];
        if (!isVisible(row) || isDisabled(row)) continue;
        // 只按结构判断：卡片内 aria-expanded=false 且带文字的行就是展开把手，不看语言
        if (!visibleText(row)) continue;
        toggleRow = row;
        break;
      }
      if (!toggleRow || seenRows.has(toggleRow)) continue;
      seenRows.add(toggleRow);

      if (inViewport(card)) {
        inViewRows.push(toggleRow);
      } else if (allowOffscreen) {
        offscreenRows.push(toggleRow);
      }
    }

    const targets = inViewRows.length
      ? inViewRows
      : (offscreenRows.length ? [offscreenRows[offscreenRows.length - 1]] : []);

    let expanded = 0;
    for (let i = 0; i < targets.length; i++) {
      try {
        targets[i].click();
        expanded++;
      } catch (e) { /* 忽略 */ }
    }
    return expanded;
  }

  root.AACore = {
    normalize: normalize,
    visibleText: visibleText,
    ariaText: ariaText,
    isVisible: isVisible,
    isDisabled: isDisabled,
    inViewport: inViewport,
    compareDomOrder: compareDomOrder,
    hitTest: hitTest,
    matchesText: matchesText,
    matchesNeedle: matchesNeedle,
    matchesUrl: matchesUrl,
    globToRegExp: globToRegExp,
    requiresContainer: requiresContainer,
    collectCandidates: collectCandidates,
    collectCardLast: collectCardLast,
    validate: validate,
    findTarget: findTarget,
    expandIfCollapsed: expandIfCollapsed,
    fingerprint: fingerprint,
    describe: describe,
    closestIn: closestIn,
    CANDIDATE_SELECTOR: CANDIDATE_SELECTOR
  };
})(typeof globalThis !== 'undefined' ? globalThis : window);
