/*
 * Gemini Web Local Bridge —— Content Script DOM Engine
 * -----------------------------------------------------------------
 * Injected on https://gemini.google.com/* alongside Always Allow (boot.js).
 * Responsibilities:
 *   1. Locate rich-text composer and inject @chip MCP mention (@Local -> Local Shell Mcp)
 *   2. Inject image attachments via ClipboardEvent('paste') with <input type="file"> fallback
 *   3. Stream newly generated model responses as clean Markdown (preserving code blocks,
 *      tables, headings, lists, and Google Search citation links)
 *   4. Accurate multi-step MCP turn-done detection (waits for Stop button, confirmation cards,
 *      and tool spinners to clear + settle_ms)
 *   5. Capture generated output images via Service Worker authenticated fetch
 *   6. Live model picker enumeration & switching + rate-limit/error banner watching
 */
(function (root) {
  'use strict';

  if (root.__GEMINI_BRIDGE_DOM_BOOTED__) return;
  root.__GEMINI_BRIDGE_DOM_BOOTED__ = true;

  let activeTurn = null;
  let lastQuotaBannerText = '';
  const pageBootAt = Date.now();
  let lastEmittedHealthKey = '';

  function getPageBootAt() {
    return typeof root.__GEMINI_BRIDGE_BOOT_AT__ === 'number' ? root.__GEMINI_BRIDGE_BOOT_AT__ : pageBootAt;
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function normText(s) {
    return String(s || '').replace(/\s+/g, ' ').trim();
  }

  function isCssVisible(el) {
    if (!el || !el.isConnected) return false;
    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
      const style = window.getComputedStyle(cur);
      if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0' ||
          cur.hidden || cur.getAttribute('aria-hidden') === 'true') {
        return false;
      }
    }
    return true;
  }

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function sendBridgeEvent(event) {
    try {
      const p = chrome.runtime.sendMessage({ type: 'BRIDGE_EVENT', event: event });
      if (p && typeof p.catch === 'function') p.catch(function () {});
    } catch (e) { /* ignore */ }
  }

  function dispatchRealClick(el) {
    if (!el) return;
    try {
      const rect = el.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const base = {
        bubbles: true,
        cancelable: true,
        composed: true,
        view: window,
        clientX: cx,
        clientY: cy,
        button: 0,
        buttons: 1
      };
      try { el.dispatchEvent(new PointerEvent('pointerdown', Object.assign({}, base, { pointerType: 'mouse', isPrimary: true }))); } catch (e) {}
      try { el.dispatchEvent(new MouseEvent('mousedown', base)); } catch (e) {}
      try { el.dispatchEvent(new PointerEvent('pointerup', Object.assign({}, base, { pointerType: 'mouse', isPrimary: true, buttons: 0 }))); } catch (e) {}
      try { el.dispatchEvent(new MouseEvent('mouseup', Object.assign({}, base, { buttons: 0 }))); } catch (e) {}
      el.click();
    } catch (e) {
      try { el.click(); } catch (e2) {}
    }
  }

  /* ------------------------------------------------------ DOM Discovery */

  function findEditor() {
    const selectors = [
      'rich-textarea div.ql-editor[contenteditable="true"]',
      'div.ql-editor[contenteditable="true"]',
      'rich-textarea [contenteditable="true"]',
      'div[role="textbox"][contenteditable="true"]',
      '[contenteditable="true"][aria-label*="prompt" i]',
      '[contenteditable="true"][aria-label*="Ask" i]',
      '[contenteditable="true"][aria-label*="Gemini" i]',
      '[contenteditable="true"][aria-label*="输入" i]'
    ];
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const el of list) {
        if (isVisible(el)) return el;
      }
    }
    return null;
  }

  function findSendButton() {
    const selectors = [
      'button.send-button',
      'button[aria-label*="Send message" i]',
      'button[aria-label="Send" i]',
      'button[aria-label*="发送"]',
      'button[mattooltip*="Send" i]',
      'button[data-test-id="send-button"]',
      '.send-button-container button'
    ];
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const btn of list) {
        if (!isVisible(btn)) continue;
        // Skip stop button if it shares container
        if (isStopButtonElement(btn)) continue;
        if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
        return btn;
      }
    }
    return null;
  }

  function isStopButtonElement(el) {
    if (!el || !isVisible(el)) return false;
    const aria = normText(el.getAttribute('aria-label') || el.getAttribute('mattooltip') || '').toLowerCase();
    if (/(^|\b)(stop|cancel)(\s*(response|generating|task))?(\b|$)|停止(生成|回答|任务)?|取消任务/.test(aria)) return true;
    const stopIcons = el.querySelectorAll(
      '.stop-icon, mat-icon[fonticon="stop"], mat-icon[data-mat-icon-name="stop"], mat-icon[fonticon="stop_circle"], mat-icon[data-mat-icon-name="stop_circle"]'
    );
    for (const ic of stopIcons) {
      if (isVisible(ic)) return true;
    }
    return false;
  }

  function isStopButtonVisible() {
    const candidates = document.querySelectorAll(
      'button[aria-label*="Stop" i], button[aria-label*="停止"], button.stop, .stop-icon, mat-icon[fonticon="stop"], button.send-button'
    );
    for (const el of candidates) {
      if (!isVisible(el)) continue;
      if (isStopButtonElement(el)) return true;
    }
    return false;
  }

  function getVisibleConfirmationCards(scopeEl) {
    const rootEl = scopeEl || document;
    const cards = rootEl.querySelectorAll('remy-confirmation-card-v2, gem-banner.remy-confirmation-card-v2');
    const visible = [];
    const seen = new Set();
    for (const c of cards) {
      if (!isVisible(c)) continue;
      // Only count as an active pending approval card if it still has visible action buttons
      // (after Always Allow clicks it, Gemini may keep a completed/collapsed card element in DOM)
      const btns = Array.from(c.querySelectorAll('button')).filter(function (b) {
        return isVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
      });
      if (btns.length >= 2) {
        seen.add(c);
        visible.push(c);
      }
    }
    // React/Neon UI confirmation cards: require both primary and secondary enabled buttons in the same response container
    // Use CSS visibility (not bounding rect) so hidden/background browser windows still detect and approve pending cards.
    const reactPrimaryBtns = rootEl.querySelectorAll('button[data-testid="confirmation-primary-button-0"]');
    for (const btn of reactPrimaryBtns) {
      if (!isCssVisible(btn) || btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
      const respScope = btn.closest('[data-test-id="model-response"], model-response') || rootEl;
      if (!respScope || seen.has(respScope)) continue;
      const secBtns = Array.from(respScope.querySelectorAll('button[data-testid^="confirmation-secondary-button-"]')).filter(function (b) {
        return isCssVisible(b) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
      });
      if (secBtns.length >= 1) {
        seen.add(respScope);
        visible.push(respScope);
      }
    }
    return visible;
  }

  function getResponseContainers() {
    const primary = Array.from(document.querySelectorAll('model-response, [data-test-id="model-response"]'));
    if (primary.length) return primary;
    const secondary = Array.from(document.querySelectorAll('.response-container, message-content, [data-model-response-turn-id]'));
    return secondary;
  }

  function countExistingUserTurns() {
    const userTurns = document.querySelectorAll('user-query, .user-query-container, [data-test-id="user-query"]');
    return userTurns.length;
  }

  function hasActiveToolOrThinkingSpinner(container) {
    if (getVisibleConfirmationCards().length > 0) return true;
    const rootEl = container || document;
    const spinners = rootEl.querySelectorAll(
      'mat-progress-bar, mat-progress-spinner, [role="progressbar"], .loading-indicator, .tool-loading, .image-loader, .shimmer, [aria-busy="true"]'
    );
    for (const sp of spinners) {
      if (!isVisible(sp)) continue;
      // Ignore composer upload spinners if checking response container
      if (container && !container.contains(sp)) continue;
      return true;
    }
    // Check explicit "Running ..." / "Using ..." / "Thinking" live status inside latest response
    if (container) {
      const chips = container.querySelectorAll('tool-call-card, .tool-call-status, .thinking-indicator, model-thoughts[aria-busy="true"]');
      for (const ch of chips) {
        if (!isVisible(ch)) continue;
        const txt = normText(ch.textContent).toLowerCase();
        if (/(running|calling|executing|searching|loading|正在运行|正在调用|思考中)/.test(txt)) {
          // Only treat as spinning if an animation/spinner or progress icon is inside
          if (ch.querySelector('svg, mat-progress-spinner, .spinner, [class*="spin"], [class*="pulse"]')) {
            return true;
          }
        }
      }
    }
    return false;
  }

  function detectComposerOrPageError(container) {
    // Check explicit error nodes (may appear inside a response container) and generic snackbars/alerts.
    const explicitErrNodes = document.querySelectorAll(
      '.error-message, .rate-limit-banner, .quota-banner, message-error'
    );
    const genericAlertNodes = document.querySelectorAll(
      '.mat-mdc-snack-bar-label, .mat-mdc-snack-bar-container, snack-bar-container, [role="alert"], [role="alertdialog"]'
    );
    const excludedAncestor = 'model-response, user-query, message-content, .response-container, [data-model-response-turn-id], [data-message-author-role], [role="dialog"], [role="menu"], [role="listbox"]';
    const candidates = [];
    for (const el of explicitErrNodes) candidates.push({ el, explicit: true });
    for (const el of genericAlertNodes) candidates.push({ el, explicit: false });
    for (const item of candidates) {
      const el = item.el;
      if (!isVisible(el)) continue;
      if (!item.explicit && el.closest && el.closest(excludedAncestor)) continue;
      const txt = normText(el.textContent);
      if (!txt || txt.length < 3) continue;
      const lower = txt.toLowerCase();
      if (/(context\s*length|conversation.*too\s*long|token\s*limit|对话过长|上下文已满|超出长度)/.test(lower)) {
        return { code: 'context_limit', error: txt };
      }
      if (/(limit\s*reached|reached\s*your\s*limit|try\s*again\s*(at|after|later)|quota|usage\s*limit|达到上限|限额)/.test(lower)) {
        emitQuotaNoticeIfNew(txt);
        return { code: 'quota_limit', error: txt };
      }
      if (/(something\s*went\s*wrong|unable\s*to\s*process|unable\s*to\s*connect|network\s*error|couldn't\s*load|failed\s*to\s*load|出了点问题|出错|无法处理|无法连接|网络错误|加载失败|请求失败|发生错误|已离线)/.test(lower)) {
        return { code: 'upstream_error', error: txt };
      }
    }
    if (container) {
      const errInResp = container.querySelector('message-error, .error-message, .error-container, [data-test-id="error-message"]');
      if (errInResp && isVisible(errInResp)) {
        const txt = normText(errInResp.textContent);
        if (txt) return { code: 'upstream_error', error: txt };
      }
    }
    return null;
  }

  function emitQuotaNoticeIfNew(text) {
    const cleaned = normText(text);
    if (!cleaned || cleaned === lastQuotaBannerText) return;
    lastQuotaBannerText = cleaned;
    const resetMatch = cleaned.match(/(?:until|after|at|重置时间|恢复时间)\s*([^.。\n]{2,40})/i);
    sendBridgeEvent({
      type: 'QUOTA_NOTICE',
      message: cleaned,
      resetAt: resetMatch ? normText(resetMatch[1]) : ''
    });
  }

  /* --------------------------------------------------- Model Switcher */

  function findModelPickerButton() {
    const selectors = [
      'bard-mode-switcher button',
      '[data-test-id="bard-mode-menu-button"]',
      'button[aria-label*="model" i]',
      'button[aria-label*="模式"]',
      'button[aria-label*="模型"]',
      'button.input-area-switch',
      'model-picker button',
      '.logo-pill-btn'
    ];
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const btn of list) {
        if (!isVisible(btn)) continue;
        const txt = normText(btn.textContent);
        if (txt && txt.length <= 50) return btn;
      }
    }
    // Fallback: look in header/composer bar for known Gemini tier labels
    const btns = document.querySelectorAll('button');
    for (const btn of btns) {
      if (!isVisible(btn)) continue;
      const txt = normText(btn.textContent);
      if (/^(Fast|Thinking|Pro|Flash|2\.5\s*(Pro|Flash)|3\.\d+|Gemini\s*\d|快速|思考|专业)/i.test(txt) && txt.length <= 40) {
        return btn;
      }
    }
    return null;
  }

  function getActiveModelAndThinking() {
    const btn = findModelPickerButton();
    if (!btn) return { activeModel: '', thinkingLevel: '' };
    const clone = btn.cloneNode(true);
    clone.querySelectorAll('mat-icon, svg, .mat-icon, [aria-hidden="true"]').forEach(function (n) { n.remove(); });
    // Collect distinct text segments to avoid mashing "Neon" + "Medium" into "NeonMedium"
    let raw = normText(clone.textContent);
    if (!raw) {
      const aria = normText(btn.getAttribute('aria-label') || '');
      const am = aria.match(/^selected\s+model\s*:\s*(.+)$/i);
      if (am) raw = normText(am[1]);
    }
    const levelRe = /(Minimal|Low|Medium|High|Max|极简|低|中|高|最高)$/i;
    const m = raw.match(levelRe);
    if (m && raw.length > m[1].length) {
      const modelPart = normText(raw.slice(0, raw.length - m[1].length));
      return { activeModel: modelPart || raw, thinkingLevel: m[1] };
    }
    return { activeModel: raw, thinkingLevel: '' };
  }

  function getActiveModelLabel() {
    return getActiveModelAndThinking().activeModel;
  }

  function getActiveThinkingLevel() {
    return getActiveModelAndThinking().thinkingLevel;
  }

  async function closeVisibleMenus() {
    const backdrops = document.querySelectorAll('.cdk-overlay-backdrop.cdk-overlay-backdrop-showing, .cdk-overlay-backdrop');
    backdrops.forEach(function (bd) {
      try { bd.click(); } catch (e) {}
    });
    const escOpts = { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true };
    try { document.dispatchEvent(new KeyboardEvent('keydown', escOpts)); } catch (e) {}
    try { if (document.body) document.body.dispatchEvent(new KeyboardEvent('keydown', escOpts)); } catch (e) {}
    try { window.dispatchEvent(new KeyboardEvent('keydown', escOpts)); } catch (e) {}
    await sleep(180);
  }

  function extractMenuItemSegments(el) {
    const clone = el.cloneNode(true);
    clone.querySelectorAll('mat-icon, svg, .mat-icon').forEach(function (n) { n.remove(); });
    const segments = [];
    if (typeof document !== 'undefined' && document.createTreeWalker && typeof NodeFilter !== 'undefined') {
      const walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT, null);
      let tNode;
      while ((tNode = walker.nextNode())) {
        const seg = normText(tNode.nodeValue);
        if (seg && segments[segments.length - 1] !== seg) {
          segments.push(seg);
        }
      }
    } else {
      const walk = function (node) {
        if (!node) return;
        if (node.nodeType === Node.TEXT_NODE) {
          const seg = normText(node.nodeValue);
          if (seg && segments[segments.length - 1] !== seg) segments.push(seg);
          return;
        }
        if (node.childNodes) {
          for (let i = 0; i < node.childNodes.length; i++) walk(node.childNodes[i]);
        }
      };
      walk(clone);
    }
    return segments;
  }

  function collectVisibleMenuItems(beforeButtons) {
    const items = [];
    const seen = new Set();
    const nodes = document.querySelectorAll(
      '.cdk-overlay-container [role="menuitem"], .cdk-overlay-container [role="menuitemradio"], .cdk-overlay-container [role="option"], .cdk-overlay-container button, .cdk-overlay-container .mat-mdc-menu-item, .cdk-overlay-container [tabindex="0"], [role="menu"] [role="menuitem"], [role="menu"] [role="menuitemradio"], [role="menu"] button, [role="listbox"] [role="option"], [role="dialog"] button, .mat-mdc-menu-panel button, .mat-mdc-menu-panel [role="menuitem"], .mat-mdc-menu-panel [role="menuitemradio"], bard-mode-switcher-menu button, bard-mode-switcher-menu [role="menuitem"], bard-mode-switcher-menu [role="menuitemradio"], [data-test-id*="bard-mode-option"]'
    );
    const allCandidates = Array.from(nodes);
    if (beforeButtons) {
      document.querySelectorAll('button, [role="menuitem"], [role="menuitemradio"], [role="option"]').forEach(function (el) {
        if (!beforeButtons.has(el)) allCandidates.push(el);
      });
    }
    for (const el of allCandidates) {
      if (!isVisible(el)) continue;
      // Avoid duplicate parent/child matches when an inner button sits inside a menuitem wrapper
      if (allCandidates.some(function (other) { return other !== el && el.contains(other) && isVisible(other); })) {
        continue;
      }
      const iconTexts = Array.from(el.querySelectorAll('mat-icon, .mat-icon'))
        .map(function (n) { return normText(n.textContent).toLowerCase(); });
      const locked = !!(
        el.disabled ||
        el.getAttribute('aria-disabled') === 'true' ||
        iconTexts.some(function (t) { return t === 'lock' || t === 'lock_outline' || t === 'locked'; })
      );
      const selected = !!(
        el.getAttribute('aria-checked') === 'true' ||
        el.getAttribute('aria-selected') === 'true' ||
        iconTexts.some(function (t) { return t === 'check' || t === 'done' || t === 'check_circle'; })
      );
      const segments = extractMenuItemSegments(el);
      const fullText = normText(segments.join(' '));
      if (!fullText || fullText.length > 220) continue;
      // Preserve both title and model subtitle (e.g. "Everyday help — 4 Hydrogen", "Deeper analysis — 4 Neon")
      let label = segments.length >= 2
        ? (segments[0] + ' — ' + segments[1])
        : segments[0];
      label = normText(label).slice(0, 80);
      if (locked && label.indexOf('(locked)') === -1) {
        label = label + ' (locked)';
      }
      const key = label.toLowerCase();
      if (!label || seen.has(key)) continue;
      seen.add(key);
      items.push({ el: el, label: label, description: fullText, locked: locked, selected: selected });
    }
    return items;
  }

  function filterModelMenuItems(items) {
    return items.filter(function (it) {
      const l = it.label.trim();
      if (/^(full table|list view|close|dismiss|upgrade|unlock\b|learn more)/i.test(l)) return false;
      if (/^\d{1,3}\s*—\s*[A-Z][a-z]?$/i.test(l)) return false;
      return true;
    });
  }

  async function openModelPickerMenu(btn) {
    // Ensure no stale overlay from an earlier call is still open and intercepting clicks
    await closeVisibleMenus();
    const before = new Set(document.querySelectorAll('button, [role="menuitem"], [role="menuitemradio"], [role="option"]'));
    dispatchRealClick(btn);
    const deadline = Date.now() + 1400;
    let retriedPlainClick = false;
    let rawItems = [];
    while (Date.now() < deadline) {
      await sleep(120);
      rawItems = collectVisibleMenuItems(before);
      if (rawItems.length) break;
      const overlayItems = collectVisibleMenuItems(null);
      if (overlayItems.length) {
        rawItems = overlayItems;
        break;
      }
      if (!retriedPlainClick && Date.now() > deadline - 700) {
        retriedPlainClick = true;
        try { btn.click(); } catch (e) {}
      }
    }
    if (!rawItems.length) return [];

    // Gemini 4 model picker can open in periodic-table ("Full table") view;
    // switch to "List view" so we get the clean human-readable model list.
    const listViewBtn = rawItems.find(function (it) { return /^list\s*view$/i.test(it.label); });
    const hasPeriodicCells = rawItems.some(function (it) { return /^\d{1,3}\s*—\s*[A-Z][a-z]?$/i.test(it.label); });
    if (listViewBtn && hasPeriodicCells) {
      dispatchRealClick(listViewBtn.el);
      await sleep(300);
      const afterList = collectVisibleMenuItems(before);
      if (afterList.length) rawItems = afterList;
    }

    return filterModelMenuItems(rawItems);
  }

  /* --------------------------------------------------- Chat / Task Mode */

  function findChatModeButtons() {
    const out = { chat: null, task: null };
    const candidates = document.querySelectorAll(
      'button, a, label, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], [tabindex="0"], span, div'
    );
    for (const el of candidates) {
      if (!isVisible(el)) continue;
      // Ignore large containers; Chat/Task pills are compact (~24-220px wide, <76px tall)
      const r = el.getBoundingClientRect();
      if (r.width < 20 || r.width > 220 || r.height < 16 || r.height > 76) continue;
      const clone = el.cloneNode(true);
      if (clone.querySelectorAll) {
        clone.querySelectorAll('mat-icon, svg, .mat-icon').forEach(function (n) { n.remove(); });
      }
      const rawTxt = normText(clone.textContent).toLowerCase();
      if (rawTxt !== 'chat' && rawTxt !== 'task' && rawTxt !== '对话' && rawTxt !== '聊天' && rawTxt !== '任务') {
        continue;
      }
      const clickTarget = el.closest('button, a, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], label') || el;
      // Never mistake sidebar conversation links/labels or chat message bodies for Chat/Task mode pills.
      if (safeClosest(clickTarget, 'nav, aside, bard-sidenav, side-navigation-content, conversations-list, .conversation-items-container, [data-test-id="conversation"], .conversation, [role="navigation"], model-response, user-query, message-content, .response-container')) {
        continue;
      }
      if (clickTarget.tagName === 'A' && /\/app\/[a-zA-Z0-9_-]+/i.test(String((clickTarget.getAttribute && clickTarget.getAttribute('href')) || ''))) {
        continue;
      }
      if (clickTarget !== el) {
        const ctRect = safeGetRect(clickTarget);
        if (!ctRect || ctRect.width < 20 || ctRect.width > 220 || ctRect.height < 16 || ctRect.height > 76) {
          continue;
        }
        try {
          const ctClone = clickTarget.cloneNode(true);
          if (ctClone && ctClone.querySelectorAll) {
            ctClone.querySelectorAll('mat-icon, svg, .mat-icon').forEach(function (n) {
              if (n && n.remove) n.remove();
            });
          }
          const ctTxt = normText((ctClone && ctClone.textContent) || '').toLowerCase();
          if (ctTxt !== rawTxt) continue;
        } catch (_e) { continue; }
      }
      if ((rawTxt === 'chat' || rawTxt === '对话' || rawTxt === '聊天') && !out.chat) {
        out.chat = clickTarget;
      } else if ((rawTxt === 'task' || rawTxt === '任务') && !out.task) {
        out.task = clickTarget;
      }
      if (out.chat && out.task) break;
    }
    return out;
  }

  function getActiveChatMode() {
    const btns = findChatModeButtons();
    // Inside an existing chat (/app/<id>), Chat/Task pills are hidden — return '' so we don't overwrite 'Task' with 'Chat'!
    if (!btns.chat && !btns.task) return '';
    const isActiveBtn = function (el) {
      if (!el) return false;
      if (el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-pressed') === 'true' || el.getAttribute('aria-checked') === 'true') {
        return true;
      }
      const cls = String(el.className || '').toLowerCase();
      if (/(selected|active|checked|mdc-tab--active)/.test(cls)) return true;
      return false;
    };
    if (isActiveBtn(btns.task)) return 'Task';
    if (isActiveBtn(btns.chat)) return 'Chat';
    // Fallback: compare background color / elevation between chat and task pills
    if (btns.chat && btns.task) {
      const bgChat = window.getComputedStyle(btns.chat).backgroundColor;
      const bgTask = window.getComputedStyle(btns.task).backgroundColor;
      if (bgTask !== bgChat && bgChat === 'rgba(0, 0, 0, 0)') return 'Task';
    }
    return 'Chat';
  }

  async function switchChatMode(target) {
    const want = String(target || '').toLowerCase();
    let btns = findChatModeButtons();
    let el = want === 'task' ? btns.task : btns.chat;

    // Gemini only renders the Chat/Task pill toggle on the New Chat landing page (/app).
    // If we are inside an existing chat, click New Chat first.
    if (!el && location.pathname !== '/app') {
      await openNewChat(true);
    }

    // Even when already on /app (e.g. right after /new or initial page boot),
    // Angular may still be asynchronously hydrating the Chat/Task pills — wait briefly!
    if (!el) {
      const deadline = Date.now() + 4000;
      while (Date.now() < deadline) {
        await sleep(200);
        btns = findChatModeButtons();
        el = want === 'task' ? btns.task : btns.chat;
        if (el) break;
      }
    }

    if (!el) {
      return {
        ok: false,
        needsNavigateToApp: location.pathname !== '/app',
        chatMode: getActiveChatMode(),
        error: 'Chat/Task toggle button not found on page.'
      };
    }
    dispatchRealClick(el);
    await sleep(350);
    return { ok: true, chatMode: want === 'task' ? 'Task' : 'Chat' };
  }

  function isReallyVisible(el) {
    if (!el || !el.isConnected) return false;
    if (typeof isCssVisible === 'function' && !isCssVisible(el)) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  const EXCLUDED_CHAT_BODY_SEL = 'model-response, user-query, message-content, .response-container, [data-model-response-turn-id], [data-message-author-role], .cdk-overlay-container, [role="dialog"], [role="menu"], [role="listbox"]';

  const RESERVED_APP_SLUGS = new Set([
    'settings', 'usage', 'download', 'library', 'scheduled', 'students',
    'notebook', 'notebooks', 'gems', 'gem', 'agent', 'agents',
    'mystuff', 'my_stuff', 'saved-info', 'saved_info', 'extensions', 'apps',
    'updates', 'public', 'explore', 'search', 'activity', 'help', 'faq',
    'privacy', 'terms', 'images', 'billing', 'upgrade', 'pro', 'advanced',
    'workspace'
  ]);

  const STATIC_NAV_LABEL_RE = /^(?:gemini|agent|agents|all|all chats|recent|new chat|start new chat|library|images|scheduled|students|more|more options|notebooks|new notebook|gems|explore gems|my stuff|activity|settings|settings & help|filter|search|全部|最近|发起新对话|新对话|新建对话|库|图片|已安排|学生|更多|更多选项|笔记本|新建笔记本|探索\s*gem|设置|设置和帮助|活动记录|过滤|搜索|搜索对话内容)$/i;

  function isNotebookElement(el) {
    if (!el) return false;
    try {
      const href = String((el.getAttribute && el.getAttribute('href')) || '').toLowerCase();
      if (href.indexOf('/notebook') !== -1 || href.indexOf('/gems') !== -1) return true;
      const row = el.closest ? el.closest('[role="listitem"], li, side-nav-entry-button, a') : null;
      if (row && row.querySelector && row.querySelector('button[aria-label*="笔记本"], button[aria-label*="notebook" i]')) {
        return true;
      }
      if (el.querySelector && el.querySelector('button[aria-label*="笔记本"], button[aria-label*="notebook" i]')) {
        return true;
      }
    } catch (_e) { /* ignore */ }
    return false;
  }

  function safeQueryAll(rootNode, selector) {
    try {
      return rootNode && rootNode.querySelectorAll ? Array.from(rootNode.querySelectorAll(selector)) : [];
    } catch (_e) {
      return [];
    }
  }

  function safeClosest(el, selector) {
    try {
      return el && el.closest ? el.closest(selector) : null;
    } catch (_e) {
      return null;
    }
  }

  function safeGetRect(el) {
    try {
      return el && el.getBoundingClientRect ? el.getBoundingClientRect() : null;
    } catch (_e) {
      return null;
    }
  }

  function inspectSidebarHealth() {
    let domCount = 0;
    let visibleCount = 0;
    const seenKeys = new Set();

    // A) Standard <a href="/app/<id>"> conversation links
    const links = safeQueryAll(document, 'a[href*="/app/"]');
    for (const a of links) {
      if (safeClosest(a, EXCLUDED_CHAT_BODY_SEL)) continue;
      if (isNotebookElement(a)) continue;
      const href = String((a.getAttribute && a.getAttribute('href')) || '');
      const m = href.match(/\/app\/([a-zA-Z0-9_-]{8,})(?:[/?#]|$)/);
      if (!m) continue;
      const slug = m[1].toLowerCase();
      if (RESERVED_APP_SLUGS.has(slug)) continue;
      const key = 'id:' + slug;
      if (seenKeys.has(key)) continue;
      seenKeys.add(key);
      domCount += 1;
      if (isCssVisible(a)) visibleCount += 1;
    }

    // B) Fallback: non-<a> sidebar conversation rows
    const rowSel = '[data-test-id="conversation"], .conversation, conversations-list [role="listitem"], conversations-list [role="button"], .conversation-items-container [role="button"], .conversation-items-container a';
    const rows = safeQueryAll(document, rowSel);
    for (const row of rows) {
      if (safeClosest(row, EXCLUDED_CHAT_BODY_SEL)) continue;
      if (isNotebookElement(row)) continue;
      let innerLink = null;
      if (row.matches && row.matches('a[href*="/app/"]')) {
        innerLink = row;
      } else if (row.querySelector) {
        innerLink = row.querySelector('a[href*="/app/"]');
      }
      if (innerLink) {
        const href = String((innerLink.getAttribute && innerLink.getAttribute('href')) || '');
        const m = href.match(/\/app\/([a-zA-Z0-9_-]{8,})(?:[/?#]|$)/);
        if (m) {
          const slug = m[1].toLowerCase();
          if (RESERVED_APP_SLUGS.has(slug) || seenKeys.has('id:' + slug)) continue;
          seenKeys.add('id:' + slug);
          domCount += 1;
          if (isCssVisible(row)) visibleCount += 1;
          continue;
        }
      }
      let title = '';
      try {
        const clone = row.cloneNode(true);
        if (clone && clone.querySelectorAll) {
          clone.querySelectorAll('mat-icon, svg, button').forEach(function (n) {
            if (n && n.remove) n.remove();
          });
        }
        title = normText((clone && (clone.textContent || clone.innerText)) || '');
      } catch (_e) {
        title = normText(row.textContent || row.innerText || '');
      }
      if (!title || title.length < 2) continue;
      if (STATIC_NAV_LABEL_RE.test(title) || /^google\s*(?:账号|account)/i.test(title)) continue;
      const tKey = 'title:' + title.toLowerCase();
      if (seenKeys.has(tKey)) continue;
      seenKeys.add(tKey);
      domCount += 1;
      if (isCssVisible(row)) visibleCount += 1;
    }

    // C) Fallback: conversation row action menu buttons (e.g., "<title> 的更多选项")
    if (visibleCount === 0) {
      const actionBtnSel = '[data-test-id="actions-menu-button"], button[aria-label*="的更多选项"], button[aria-label*="More options for" i], button[aria-label*="Conversation options" i]';
      const btns = safeQueryAll(document, actionBtnSel);
      for (const btn of btns) {
        if (safeClosest(btn, EXCLUDED_CHAT_BODY_SEL)) continue;
        const aria = normText((btn.getAttribute && btn.getAttribute('aria-label')) || '');
        if (/笔记本|notebook/i.test(aria)) continue;
        if (/^(?:更多选项|more options|more actions|options)$/i.test(aria)) continue;
        if (isCssVisible(btn)) {
          domCount += 1;
          visibleCount += 1;
        }
      }
    }

    // Guard 1: Initial load grace period or visible spinner in sidebar
    let loading = false;
    try {
      if (typeof document !== 'undefined' && document.readyState && document.readyState !== 'complete') {
        loading = true;
      }
      if (!loading && (Date.now() - getPageBootAt()) < 8000) {
        loading = true;
      }
      if (!loading) {
        const navRoots = safeQueryAll(document, 'nav, aside, bard-sidenav, side-navigation-content, conversations-list, [role="navigation"]');
        const spinnerSel = 'mat-progress-spinner, mat-spinner, [role="progressbar"], .loading-spinner, [data-test-id*="loading"]';
        for (const nr of navRoots) {
          for (const sp of safeQueryAll(nr, spinnerSel)) {
            if (isCssVisible(sp)) {
              loading = true;
              break;
            }
          }
          if (loading) break;
        }
      }
    } catch (_e) { /* ignore */ }

    // Guard 2: User manually collapsed the "All / 全部" section
    let allSectionCollapsed = false;
    try {
      const secBtns = safeQueryAll(document, 'button, [role="button"]');
      for (const btn of secBtns) {
        if (!isCssVisible(btn)) continue;
        const aria = normText((btn.getAttribute && btn.getAttribute('aria-label')) || '');
        const txt = normText(btn.innerText || btn.textContent || '');
        const isAllBtn =
          /^(?:all|all chats|recent|全部|最近)$/i.test(txt) ||
          /展开\/收起[“"]?(?:全部|all)[”"]?|expand\/collapse.*all/i.test(aria);
        if (!isAllBtn) continue;
        const ctrl = safeClosest(btn, 'button, [role="button"]') || btn;
        const expanded = ctrl.getAttribute ? ctrl.getAttribute('aria-expanded') : null;
        if (expanded === 'false') {
          allSectionCollapsed = true;
          break;
        }
      }
    } catch (_e) { /* ignore */ }

    // Guard 3: Entire left sidebar is collapsed
    let sidebarCollapsed = false;
    try {
      const closeBtnSel = 'button[aria-label*="关闭边栏"], button[aria-label*="收起边栏"], button[aria-label*="Close sidebar" i], button[aria-label*="Collapse menu" i], button[aria-label*="Collapse sidebar" i]';
      const hasCloseBtn = safeQueryAll(document, closeBtnSel).some(isCssVisible);
      if (!hasCloseBtn) {
        const openBtnSel = '[data-test-id="side-nav-menu-button"], button[aria-label*="主菜单"], button[aria-label*="打开边栏"], button[aria-label*="展开边栏"], button[aria-label*="展开菜单"], button[aria-label*="Main menu" i], button[aria-label*="Open sidebar" i], button[aria-label*="Expand menu" i]';
        const openBtns = safeQueryAll(document, openBtnSel).filter(isCssVisible);
        if (openBtns.length > 0) {
          const explicitClosed = openBtns.some(function (b) {
            return b.getAttribute && b.getAttribute('aria-expanded') === 'false';
          });
          if (explicitClosed) {
            sidebarCollapsed = true;
          } else if (domCount === 0) {
            const firstRect = safeGetRect(openBtns[0]);
            if (firstRect && firstRect.width > 0) {
              const navProbeSel = 'nav, aside, bard-sidenav, side-navigation-content, [role="navigation"], a[aria-label*="发起新对话"], a[aria-label*="New chat" i], button[aria-label*="全部"], button[aria-label*="All" i]';
              const hasWideNav = safeQueryAll(document, navProbeSel).some(function (el) {
                if (!isCssVisible(el)) return false;
                const r = safeGetRect(el);
                return r && r.width >= 120;
              });
              if (!hasWideNav) sidebarCollapsed = true;
            }
          }
        }
      }
    } catch (_e) { /* ignore */ }

    return {
      domCount: domCount,
      visibleCount: visibleCount,
      loading: loading,
      collapsed: allSectionCollapsed || sidebarCollapsed,
      allSectionCollapsed: allSectionCollapsed,
      sidebarCollapsed: sidebarCollapsed
    };
  }

  function detectPageHealthIssues(editorFound) {
    try {
      const host = (location && location.hostname ? String(location.hostname) : '').toLowerCase();
      if (host && host !== 'gemini.google.com') {
        return { healthy: false, reason: 'auth_redirect', detail: location.href || host, sidebar: null };
      }
      if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        return { healthy: false, reason: 'browser_offline', detail: 'navigator.onLine is false', sidebar: null };
      }
      const authLinks = document.querySelectorAll(
        'a[href*="accounts.google.com/ServiceLogin"], a[href*="accounts.google.com/v3/signin"]'
      );
      for (const a of authLinks) {
        if (!isReallyVisible(a)) continue;
        if (a.closest('model-response, user-query, message-content, .cdk-overlay-container, [role="dialog"]')) continue;
        const r = a.getBoundingClientRect();
        if (r.width < 40 || r.height < 16) continue;
        return { healthy: false, reason: 'signed_out', detail: normText(a.innerText || a.textContent).slice(0, 80) || 'ServiceLogin link visible', sidebar: null };
      }
      const signedOutRe = /^(?:sign in to save your activity|登录即可保存活动记录)$/i;
      const navRoots = document.querySelectorAll('nav, aside, bard-sidenav, [role="navigation"]');
      for (const root of navRoots) {
        for (const el of root.querySelectorAll('a, button, span, div')) {
          if (el.children.length > 1) continue;
          const raw = el.textContent;
          if (!raw || raw.length > 80) continue;
          const txt = normText(raw);
          if (!txt || txt.length > 48 || !signedOutRe.test(txt)) continue;
          if (el.closest('model-response, user-query, message-content, .response-container, .cdk-overlay-container, [role="dialog"]')) continue;
          if (isReallyVisible(el)) {
            return { healthy: false, reason: 'signed_out', detail: txt, sidebar: null };
          }
        }
      }
      const errRe = /(?:network error|something went wrong|unable to connect|you(?:'re| are) offline|session expired|sign in again|couldn't load|failed to load|网络错误|出了点问题|无法连接|已离线|会话已过期|请重新登录|登录已过期|网络连接已断开|连接中断)/i;
      const excludedErrAncestor = 'model-response, user-query, message-content, .response-container, [data-model-response-turn-id], [data-message-author-role], .cdk-overlay-container, [role="dialog"], [role="listbox"], [role="menu"]';
      const scanPageLevelErrors = (selector) => {
        for (const el of document.querySelectorAll(selector)) {
          if (!isReallyVisible(el)) continue;
          if (el.closest(excludedErrAncestor)) continue;
          const txt = normText(el.innerText || el.textContent).slice(0, 200);
          if (txt && errRe.test(txt)) {
            return { healthy: false, reason: 'page_error', detail: txt.slice(0, 120), sidebar: null };
          }
        }
        return null;
      };
      const explicitHit = scanPageLevelErrors('message-error, .error-container, [data-test-id="error-message"], .error-message, .rate-limit-banner, .quota-banner');
      if (explicitHit) return explicitHit;
      const alertHit = scanPageLevelErrors('[role="alert"], [role="alertdialog"], .mat-mdc-snack-bar-label, .mat-mdc-snack-bar-container, snack-bar-container');
      if (alertHit) return alertHit;

      // Silent disconnect check: when logged out silently in background, Gemini SPA still renders
      // composer + cached account badge with no ServiceLogin button, leaving sidebar empty.
      if (editorFound) {
        const sb = inspectSidebarHealth();
        const busy = !!activeTurn || (typeof isStopButtonVisible === 'function' && isStopButtonVisible());
        if (sb.visibleCount === 0 && !sb.loading && !sb.collapsed && !busy) {
          return {
            healthy: false,
            reason: 'signed_out',
            detail: 'No conversation items in sidebar (session likely signed out)',
            sidebar: sb
          };
        }
        return { healthy: true, reason: '', detail: '', sidebar: sb };
      }
    } catch (_e) {
      return { healthy: true, reason: '', detail: '', sidebar: null };
    }
    return { healthy: true, reason: '', detail: '', sidebar: null };
  }

  function emitHealthIfChanged() {
    try {
      if (dismissTakeABreakDialog()) {
        // Let the dialog fade out before re-evaluating editor/sidebar visibility
        try {
          if (typeof setTimeout === 'function') {
            setTimeout(emitHealthIfChanged, 500);
          }
        } catch (_e) { /* ignore */ }
        return;
      }
      const edReady = !!findEditor();
      const health = detectPageHealthIssues(edReady);
      const href = (typeof location !== 'undefined' && location.href) ? String(location.href) : '';
      const pathOnly = (typeof location !== 'undefined' && location.pathname) ? String(location.pathname) : href.split('?')[0];
      const key = [edReady, health.healthy, health.reason, pathOnly].join('|');
      if (key !== lastEmittedHealthKey) {
        lastEmittedHealthKey = key;
        sendBridgeEvent({
          type: 'HEALTH_CHANGED',
          url: href,
          editorReady: edReady,
          pageHealthy: health.healthy,
          pageIssue: health.reason,
          pageIssueDetail: health.detail,
          sidebarTaskCount: health.sidebar ? health.sidebar.visibleCount : null,
          sidebarCollapsed: health.sidebar ? !!health.sidebar.collapsed : false
        });
      }
    } catch (_e) { /* ignore */ }
  }

  async function inspectDom(action) {
    const ed = findEditor();
    const picker = findModelPickerButton();
    const modeBtns = findChatModeButtons();
    const health = detectPageHealthIssues(!!ed);
    const info = {
      url: location.href,
      editorFound: !!ed,
      pageHealthy: health.healthy,
      pageIssue: health.reason,
      pageIssueDetail: health.detail,
      sidebarTaskCount: health.sidebar ? health.sidebar.visibleCount : null,
      sidebarCollapsed: health.sidebar ? !!health.sidebar.collapsed : false,
      editorTag: ed ? (ed.tagName + '.' + ed.className) : null,
      modelPickerText: getActiveModelLabel(),
      modelPickerTag: picker ? (picker.tagName + '.' + picker.className) : null,
      chatMode: getActiveChatMode(),
      hasChatBtn: !!modeBtns.chat,
      hasTaskBtn: !!modeBtns.task,
      responseCount: getResponseContainers().length,
      userTurnCount: countExistingUserTurns(),
      stopVisible: isStopButtonVisible(),
      activeCards: getVisibleConfirmationCards().length,
      spinning: hasActiveToolOrThinkingSpinner(getResponseContainers().slice(-1)[0] || null)
    };
    if (action === 'response') {
      const resps = getResponseContainers();
      const last = resps.length ? resps[resps.length - 1] : null;
      info.extractedThought = last ? extractThinkingText(last).slice(0, 600) : '';
      info.extractedMarkdown = last ? extractResponseMarkdown(last).slice(0, 600) : '';
      info.lastRespTags = last
        ? Array.from(last.querySelectorAll('*'))
            .map(function (el) { return el.tagName.toLowerCase(); })
            .filter(function (t, i, a) { return t.indexOf('-') !== -1 && a.indexOf(t) === i; })
            .slice(0, 40)
        : [];
    }
    if (action === 'mode_probe') {
      const describeEl = function (el) {
        if (!el) return null;
        const r = safeGetRect(el);
        return {
          tag: String(el.tagName || '').toLowerCase(),
          className: String(el.className || '').slice(0, 120),
          txt: normText(el.innerText || el.textContent).slice(0, 80),
          aria: normText((el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('mattooltip'))) || '').slice(0, 80),
          href: String((el.getAttribute && el.getAttribute('href')) || '').slice(0, 120),
          rect: r ? { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) } : null,
          htmlHead: String(el.outerHTML || '').slice(0, 180)
        };
      };
      info.chatBtnInfo = describeEl(modeBtns.chat);
      info.taskBtnInfo = describeEl(modeBtns.task);
      const seen = [];
      const els = document.querySelectorAll('button, a, mat-button-toggle, [role="tab"], [role="radio"], [role="button"], [tabindex="0"]');
      for (const el of els) {
        if (!isVisible(el)) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 16 || r.height < 16 || r.width > 320 || r.height > 90) continue;
        const txt = normText(el.innerText || el.textContent).slice(0, 60);
        const aria = normText(el.getAttribute('aria-label') || el.getAttribute('mattooltip') || '').slice(0, 60);
        if (!txt && !aria) continue;
        seen.push({
          tag: el.tagName.toLowerCase(),
          role: el.getAttribute('role') || '',
          txt: txt,
          aria: aria,
          w: Math.round(r.width),
          h: Math.round(r.height),
          x: Math.round(r.left),
          y: Math.round(r.top)
        });
        if (seen.length >= 60) break;
      }
      info.visibleButtons = seen;
    }
    if (action === 'models' && picker) {
      dispatchRealClick(picker);
      await sleep(500);
      const overlay = document.querySelector('.cdk-overlay-container');
      info.overlayHtmlSnippet = overlay ? overlay.innerHTML.slice(0, 2500) : '';
      info.overlayText = overlay ? normText(overlay.innerText).slice(0, 600) : '';
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
    }
    return info;
  }

  async function listModels() {
    const btn = findModelPickerButton();
    const current = getActiveModelLabel();
    if (!btn) {
      return { ok: false, activeModel: current, models: [], error: 'Model picker button not found on page.' };
    }
    try {
      const items = await openModelPickerMenu(btn);
      const names = items.map(function (it) { return it.label; });
      return { ok: true, activeModel: current, models: names };
    } finally {
      await closeVisibleMenus();
    }
  }

  async function switchModel(targetName) {
    const target = normText(targetName);
    const btn = findModelPickerButton();
    if (!btn) {
      return { ok: false, switched: false, activeModel: '', models: [], error: 'Model picker button not found.' };
    }
    const items = await openModelPickerMenu(btn);
    const names = items.map(function (it) { return it.label; });

    if (!items.length) {
      await closeVisibleMenus();
      return { ok: false, switched: false, activeModel: getActiveModelLabel(), models: [], error: 'No model options visible in picker.' };
    }

    const tl = target.toLowerCase();
    let best = items.find(function (it) { return it.label.toLowerCase() === tl; })
      || items.find(function (it) { return it.label.toLowerCase().indexOf(tl) !== -1; })
      || items.find(function (it) { return it.description.toLowerCase().indexOf(tl) !== -1; });

    if (!best) {
      await closeVisibleMenus();
      return {
        ok: false,
        switched: false,
        activeModel: getActiveModelLabel(),
        models: names,
        error: 'No model matching "' + target + '". Available: ' + names.join(', ')
      };
    }

    if (best.locked) {
      await closeVisibleMenus();
      return {
        ok: false,
        switched: false,
        activeModel: getActiveModelLabel(),
        models: names,
        error: 'Model "' + best.label + '" is locked on this Google account.'
      };
    }

    dispatchRealClick(best.el);
    await sleep(600);
    await closeVisibleMenus();
    const updated = getActiveModelLabel() || best.label;
    return { ok: true, switched: true, activeModel: updated, thinkingLevel: getActiveThinkingLevel(), models: names };
  }

  function findDedicatedThinkingButton() {
    const selectors = [
      'button[aria-label*="thinking" i]',
      'button[aria-label*="思考深度"]',
      'button[aria-label*="思考等级"]',
      'button[aria-label*="思考级别"]'
    ];
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const btn of list) {
        if (isVisible(btn)) return btn;
      }
    }
    return null;
  }

  const THINKING_ALIAS_MAP = {
    low: ['low', '低'],
    medium: ['medium', 'med', '中'],
    high: ['high', '高'],
    max: ['max', '最高'],
    minimal: ['minimal', 'min', '极简'],
    auto: ['auto', '自动']
  };

  function extractOptionHead(label) {
    return normText(String(label || '').split(/\s*[—–\-:：]\s*/)[0]).toLowerCase();
  }

  function normalizeThinkingLevelValue(val) {
    const raw = extractOptionHead(val);
    if (!raw) return '';
    for (const key of Object.keys(THINKING_ALIAS_MAP)) {
      if (THINKING_ALIAS_MAP[key].indexOf(raw) !== -1) return key;
    }
    return raw;
  }

  function modelMatchesPreferred(currentModel, preferredModel) {
    const cur = normText(currentModel).toLowerCase();
    const pref = normText(preferredModel).toLowerCase();
    if (!pref || pref === 'keep') return true;
    if (!cur) return false;
    if (cur === pref) return true;
    const escaped = pref.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (/^[a-z0-9._\-\s]+$/i.test(pref)) {
      return new RegExp('(^|[^a-z0-9])' + escaped + '($|[^a-z0-9])', 'i').test(cur);
    }
    return cur.indexOf(pref) !== -1;
  }

  function thinkingMatchesPreferred(currentThinking, preferredThinking) {
    const pref = normalizeThinkingLevelValue(preferredThinking);
    if (!pref || pref === 'keep') return true;
    const cur = normalizeThinkingLevelValue(currentThinking);
    if (!cur) return false;
    return cur === pref;
  }

  function matchesThinkingToken(text, alias) {
    if (!text || !alias) return false;
    if (/^[a-z0-9]+$/i.test(alias)) {
      const escaped = alias.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      return new RegExp('(^|[^a-z0-9])' + escaped + '($|[^a-z0-9])', 'i').test(text);
    }
    return text === alias;
  }

  async function switchThinkingLevel(targetLevel) {
    const target = normText(targetLevel);
    const dedicatedBtn = findDedicatedThinkingButton();
    const btn = dedicatedBtn || findModelPickerButton();
    if (!btn) {
      return { ok: false, switched: false, thinkingLevel: '', levels: [], error: 'Model picker button not found.' };
    }

    let items = await openModelPickerMenu(btn);
    // If a "Thinking level" submenu trigger exists inside the model menu, click it to reveal Low/Medium/High choices
    const tlTrigger = items.find(function (it) {
      return /thinking\s*level|思考深度|思考等级|思考级别/i.test(it.label + ' ' + it.description);
    });
    if (tlTrigger) {
      const before2 = new Set(document.querySelectorAll('button, [role="menuitem"], [role="menuitemradio"], [role="option"]'));
      dispatchRealClick(tlTrigger.el);
      await sleep(450);
      const subItems = collectVisibleMenuItems(before2);
      if (subItems.length) items = subItems;
    }

    // Strictly keep only real thinking-level options; NEVER fall back to returning model names!
    const levelItems = items.filter(function (it) {
      const text = it.label + ' ' + it.description;
      return /\b(minimal|low|medium|high|max|auto)\b|(极简|低|中|高|最高|自动)/i.test(text) &&
        !/thinking\s*level|思考深度|思考等级|思考级别/i.test(it.label) &&
        !/everyday\s*help|deeper\s*analysis|code\s*&\s*complex/i.test(text);
    });
    const names = levelItems.map(function (it) { return it.label; });

    if (!levelItems.length) {
      await closeVisibleMenus();
      return {
        ok: !target,
        switched: false,
        activeModel: getActiveModelLabel(),
        thinkingLevel: getActiveThinkingLevel(),
        levels: [],
        error: 'Current Gemini Web model does not expose a separate Thinking Level menu.'
      };
    }

    if (!target) {
      await closeVisibleMenus();
      return {
        ok: true,
        switched: false,
        activeModel: getActiveModelLabel(),
        thinkingLevel: getActiveThinkingLevel(),
        levels: names
      };
    }

    const tl = normalizeThinkingLevelValue(target) || target.toLowerCase();
    const aliases = THINKING_ALIAS_MAP[tl] || [tl];

    let best = levelItems.find(function (it) {
      const l = it.label.toLowerCase();
      return aliases.some(function (a) { return l === a; });
    }) || levelItems.find(function (it) {
      const head = extractOptionHead(it.label);
      return aliases.some(function (a) { return head === a; });
    }) || levelItems.find(function (it) {
      const head = extractOptionHead(it.label);
      return aliases.some(function (a) { return matchesThinkingToken(head, a); });
    }) || levelItems.find(function (it) {
      const l = it.label.toLowerCase();
      return aliases.some(function (a) {
        if (/^[a-z0-9]+$/i.test(a)) {
          return matchesThinkingToken(l, a);
        }
        return l.startsWith(a);
      });
    });

    if (!best) {
      await closeVisibleMenus();
      return {
        ok: false,
        switched: false,
        activeModel: getActiveModelLabel(),
        thinkingLevel: getActiveThinkingLevel(),
        levels: names,
        error: 'No thinking level matching "' + target + '". Available: ' + names.join(', ')
      };
    }

    dispatchRealClick(best.el);
    await sleep(550);
    await closeVisibleMenus();
    return {
      ok: true,
      switched: true,
      activeModel: getActiveModelLabel(),
      thinkingLevel: getActiveThinkingLevel() || best.label,
      levels: names
    };
  }

  /* --------------------------------------------------- Editor Injection */

  function clearEditor(editor) {
    editor.focus();
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(editor);
    sel.removeAllRanges();
    sel.addRange(range);
    document.execCommand('delete', false, null);
    if ((editor.innerText || '').trim()) {
      editor.innerHTML = '<p><br></p>';
      editor.classList.add('ql-blank');
    }
    editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'deleteContentBackward' }));
  }

  function appendParagraphsBatched(editor, lines, chunkSize) {
    if (editor.classList && typeof editor.classList.remove === 'function') {
      editor.classList.remove('ql-blank');
    }
    const existingEmpty = editor.children && editor.children.length === 1
      && editor.children[0].tagName === 'P'
      && !String(editor.children[0].textContent || '').trim();
    if (existingEmpty) editor.innerHTML = '';

    const chunks = [];
    if (chunkSize > 1 && lines.length > chunkSize) {
      for (let i = 0; i < lines.length; i += chunkSize) {
        chunks.push(lines.slice(i, i + chunkSize).join('\n'));
      }
    } else {
      for (let i = 0; i < lines.length; i++) chunks.push(lines[i]);
    }

    const useFrag = typeof document !== 'undefined' && typeof document.createDocumentFragment === 'function';
    const target = useFrag ? document.createDocumentFragment() : null;
    for (let i = 0; i < chunks.length; i++) {
      const p = document.createElement('p');
      if (chunks[i]) p.textContent = chunks[i];
      else p.innerHTML = '<br>';
      if (target) target.appendChild(p);
      else if (editor.appendChild) editor.appendChild(p);
    }
    if (target && editor.appendChild) {
      editor.appendChild(target);
    }
    editor.dispatchEvent(new Event('input', { bubbles: true }));
  }

  async function insertTextAtCursor(editor, text) {
    const str = String(text || '');
    if (!str) return;
    editor.focus();
    const beforeSnap = String(editor.innerText || editor.textContent || '');
    const hasChanged = function () {
      return String(editor.innerText || editor.textContent || '') !== beforeSnap;
    };

    // Place caret at end
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(editor);
    range.collapse(false);
    sel.removeAllRanges();
    sel.addRange(range);

    const lines = str.split('\n');
    const preferPaste = lines.length > 3 || str.length > 300;

    if (preferPaste) {
      // Long or multi-line prompts: NEVER run per-line execCommand loops (causes O(N^2) Quill reflow freezes).
      if (typeof DataTransfer === 'function' && typeof ClipboardEvent === 'function') {
        try {
          const dt = new DataTransfer();
          dt.setData('text/plain', str);
          editor.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }));
        } catch (e) { /* fall through */ }
      }
      if (!hasChanged()) {
        // Give Quill/Angular a short window to apply async paste before falling back.
        await sleep(45);
      }
      if (!hasChanged()) {
        // Single-shot whole-string insertText (no per-line loop).
        try {
          document.execCommand('insertText', false, str);
        } catch (e) { /* fall through */ }
      }
      if (!hasChanged()) {
        // Batched DocumentFragment fallback with 40-line grouped <p> nodes (single DOM append).
        appendParagraphsBatched(editor, lines, 40);
      }
      if (!hasChanged()) {
        editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: str }));
      }
      return;
    }

    // Short single-line text (e.g., "@Local" chip trigger): keep synchronous path with zero extra await sleep.
    for (let i = 0; i < lines.length; i++) {
      if (lines[i]) {
        document.execCommand('insertText', false, lines[i]);
      }
      if (i < lines.length - 1) {
        const brOk = document.execCommand('insertLineBreak', false, null);
        if (!brOk) {
          editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', shiftKey: true, bubbles: true }));
        }
      }
    }

    // Unfocused/background-tab fallback: Angular/Quill reliably handles ClipboardEvent('paste') with text/plain
    if (!hasChanged() && typeof DataTransfer === 'function' && typeof ClipboardEvent === 'function') {
      try {
        const dt = new DataTransfer();
        dt.setData('text/plain', str);
        editor.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }));
      } catch (e) { /* ignore */ }
    }

    // Last-resort batched DOM fallback if paste was also ignored
    if (!hasChanged()) {
      appendParagraphsBatched(editor, lines, 1);
    }

    if (!hasChanged()) {
      editor.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: str }));
    }
  }

  function findMentionPopoverOption(appName) {
    const targetLower = normText(appName).toLowerCase();
    const optionSelectors = [
      '.cdk-overlay-container [role="option"]',
      '.cdk-overlay-container [role="menuitem"]',
      '.cdk-overlay-container .mat-mdc-option',
      '.cdk-overlay-container button',
      '.cdk-overlay-container li',
      '[role="listbox"] [role="option"]',
      '[role="menu"] [role="menuitem"]',
      'extensions-mention-menu [role="option"]',
      'extensions-mention-menu button',
      'extensions-mention-menu li',
      '.mention-menu-item',
      '.tool-mention-item'
    ];
    for (const sel of optionSelectors) {
      const nodes = document.querySelectorAll(sel);
      for (const el of nodes) {
        if (!isVisible(el)) continue;
        const txt = normText(el.textContent).toLowerCase();
        if (txt && txt.indexOf(targetLower) !== -1 && txt.length < 180) {
          return el;
        }
      }
    }
    return null;
  }

  async function injectMcpChipPrefix(editor, prefixConfig, turnId) {
    const appName = (prefixConfig && prefixConfig.app_name) || 'Local Shell Mcp';
    const chipQuery = (prefixConfig && prefixConfig.chip_query) || appName.split(/\s+/)[0] || 'Local';
    const triggerChip = !prefixConfig || prefixConfig.trigger_chip !== false;
    const fallbackPlain = (prefixConfig && prefixConfig.fallback_plain_prefix) || ('@' + appName + ' ');

    if (!triggerChip) {
      await insertTextAtCursor(editor, fallbackPlain);
      return { chipTriggered: false, mode: 'plain' };
    }

    // Type "@Local" WITHOUT spaces so Gemini's mention popover stays open
    const queryStr = '@' + chipQuery;
    await insertTextAtCursor(editor, queryStr);

    const deadline = Date.now() + 700;
    let matchedOption = null;
    while (Date.now() < deadline) {
      matchedOption = findMentionPopoverOption(appName);
      if (matchedOption) break;
      await sleep(45);
    }

    if (matchedOption) {
      dispatchRealClick(matchedOption);
      await sleep(220);
      // Ensure a trailing space after the chip
      const currentTxt = editor.innerText || '';
      if (currentTxt && !/\s$/.test(currentTxt)) {
        await insertTextAtCursor(editor, ' ');
      }
      return { chipTriggered: true, mode: 'chip' };
    }

    // Fallback: if editor already contains "@LSM" (e.g. React/Lexical where clearEditor may be async),
    // avoid duplicating the prefix; just append a trailing space if needed.
    const existingAfterQuery = normText(editor.innerText || '');
    if (existingAfterQuery.toLowerCase() === queryStr.toLowerCase() && fallbackPlain.trim().toLowerCase() === queryStr.toLowerCase()) {
      await insertTextAtCursor(editor, ' ');
    } else {
      clearEditor(editor);
      if (normText(editor.innerText || '').toLowerCase() !== fallbackPlain.trim().toLowerCase()) {
        await insertTextAtCursor(editor, fallbackPlain);
      } else {
        await insertTextAtCursor(editor, ' ');
      }
    }
    sendBridgeEvent({
      type: 'TURN_STAGE',
      turnId: turnId,
      stage: 'chip_fallback',
      detail: 'Mention popover did not appear for "' + appName + '"; used plain prefix fallback.'
    });
    return { chipTriggered: false, mode: 'fallback' };
  }

  /* --------------------------------------------------- Image Injection */

  function base64ToFile(imgSpec, idx) {
    const mimeType = imgSpec.mimeType || 'image/png';
    const ext = mimeType.split('/')[1] || 'png';
    const filename = imgSpec.filename || ('upload_' + idx + '.' + ext);
    const binStr = atob(imgSpec.dataBase64 || '');
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) {
      bytes[i] = binStr.charCodeAt(i);
    }
    return new File([bytes], filename, { type: mimeType });
  }

  function getComposerArea(editor) {
    return (editor && editor.closest && editor.closest('input-area-v2, .input-area-container, form'))
      || document.querySelector('input-area-v2, .input-area-container')
      || document;
  }

  function countAttachmentPreviews(editor) {
    const area = getComposerArea(editor);
    const selector = [
      'uploader-file-preview',
      'uploader-file-preview-container',
      '.file-preview',
      '.image-preview',
      '.attachment-preview',
      '.attachment-chip',
      '[data-test-id="file-preview"]',
      '[data-test-id="file-chip"]',
      '[data-test-id*="attachment"]',
      'button[aria-label*="Remove file" i]',
      'button[aria-label*="移除"]',
      'button[aria-label*="删除附件"]',
      'img[src^="blob:"]',
      'img[src^="data:"]',
      'video[src^="blob:"]',
      'video[src^="data:"]',
      '.file-chip'
    ].join(', ');
    const raw = Array.from(area.querySelectorAll(selector)).filter(function (el) {
      return isVisible(el);
    });
    // Deduplicate nested matches (e.g. an <img>/<video> or remove button inside a .file-preview wrapper counts as 1)
    let count = 0;
    for (const el of raw) {
      let nested = false;
      for (const other of raw) {
        if (other !== el && other.contains(el)) {
          nested = true;
          break;
        }
      }
      if (!nested) count++;
    }
    return count;
  }

  function hasFilenameInComposer(editor, images) {
    if (!Array.isArray(images) || !images.length) return false;
    const area = getComposerArea(editor);
    const hay = String(area.textContent || '') + ' ' + Array.from(area.querySelectorAll('[title], [aria-label]'))
      .map(function (el) { return (el.getAttribute('title') || '') + ' ' + (el.getAttribute('aria-label') || ''); })
      .join(' ');
    for (const im of images) {
      const name = String((im && im.filename) || '').trim();
      if (name && hay.indexOf(name) !== -1) return true;
    }
    return false;
  }

  function hasUploadSpinner(editor) {
    const area = getComposerArea(editor);
    const spinners = area.querySelectorAll('mat-progress-spinner, mat-progress-bar, [role="progressbar"], .uploading');
    for (const sp of spinners) {
      if (isVisible(sp)) return true;
    }
    return false;
  }

  async function attachImages(editor, images, turnId, turnState) {
    if (!Array.isArray(images) || !images.length) return true;
    if (turnState && turnState.cancelled) return false;
    const hasVideo = images.some(function (im) {
      return String((im && im.mimeType) || '').toLowerCase().startsWith('video/');
    });
    sendBridgeEvent({
      type: 'TURN_STAGE',
      turnId: turnId,
      stage: 'uploading',
      detail: 'Attaching ' + images.length + (hasVideo ? ' media file(s)...' : ' image(s)...')
    });

    const beforeCount = countAttachmentPreviews(editor);
    const dt = new DataTransfer();
    for (let i = 0; i < images.length; i++) {
      dt.items.add(base64ToFile(images[i], i + 1));
    }

    function isAttachmentDetected() {
      return countAttachmentPreviews(editor) > beforeCount
        || hasUploadSpinner(editor)
        || hasFilenameInComposer(editor, images);
    }

    async function waitForAttachStart(timeoutMs) {
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        if (turnState && turnState.cancelled) return false;
        if (isAttachmentDetected()) return true;
        await sleep(150);
      }
      return !(turnState && turnState.cancelled) && isAttachmentDetected();
    }

    async function tryFileInput() {
      if (turnState && turnState.cancelled) return false;
      if (isAttachmentDetected()) return true;
      const area = getComposerArea(editor);
      let fileInputs = Array.from(area.querySelectorAll('input[type="file"]'));
      if (!fileInputs.length) {
        fileInputs = Array.from(document.querySelectorAll('input[type="file"]'));
      }
      for (const inp of fileInputs) {
        if (turnState && turnState.cancelled) return false;
        if (isAttachmentDetected()) return true;
        try {
          inp.files = dt.files;
          inp.dispatchEvent(new Event('change', { bubbles: true }));
          if (await waitForAttachStart(hasVideo ? 6000 : 2500)) {
            return true;
          }
        } catch (e) { /* try next */ }
      }
      return false;
    }

    async function tryPaste() {
      if (turnState && turnState.cancelled) return false;
      if (isAttachmentDetected()) return true;
      editor.focus();
      const pasteEvt = new ClipboardEvent('paste', {
        bubbles: true,
        cancelable: true,
        clipboardData: dt
      });
      editor.dispatchEvent(pasteEvt);
      return await waitForAttachStart(hasVideo ? 3000 : 2000);
    }

    async function tryDrop() {
      if (turnState && turnState.cancelled) return false;
      if (isAttachmentDetected()) return true;
      const dropTarget = getComposerArea(editor) || editor;
      try {
        const dropEvt = new DragEvent('drop', {
          bubbles: true,
          cancelable: true,
          dataTransfer: dt
        });
        dropTarget.dispatchEvent(dropEvt);
        return await waitForAttachStart(hasVideo ? 5000 : 2500);
      } catch (e) { /* ignore */ }
      return false;
    }

    let appeared = false;
    if (hasVideo) {
      // Videos (.mp4/.webm) are typically ignored by paste handlers; prefer file input, then drop, then paste.
      appeared = await tryFileInput();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryDrop();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryPaste();
    } else {
      appeared = await tryPaste();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryFileInput();
      if (!appeared && !(turnState && turnState.cancelled)) appeared = await tryDrop();
    }

    if (!appeared || (turnState && turnState.cancelled)) {
      return false;
    }

    // Wait for previews to settle and upload spinners to finish (videos need more time to upload/process)
    const targetCount = beforeCount + images.length;
    const uploadDeadline = Date.now() + (hasVideo ? 75000 : 25000);
    await sleep(hasVideo ? 1200 : 400);
    while (Date.now() < uploadDeadline) {
      if (turnState && turnState.cancelled) return false;
      const curCount = countAttachmentPreviews(editor);
      if (!hasUploadSpinner(editor) && (curCount >= targetCount || (hasVideo && hasFilenameInComposer(editor, images)))) {
        // Brief stability check in case spinner appears right after preview mounts
        await sleep(hasVideo ? 600 : 300);
        if (turnState && turnState.cancelled) return false;
        const settledCount = countAttachmentPreviews(editor);
        if (!hasUploadSpinner(editor) && (settledCount >= targetCount || (hasVideo && hasFilenameInComposer(editor, images)))) {
          return true;
        }
      }
      await sleep(250);
    }
    if (turnState && turnState.cancelled) return false;
    // Allow grouped multi-media preview only if at least one new preview (or filename) settled with no spinner
    return !hasUploadSpinner(editor) && (countAttachmentPreviews(editor) > beforeCount || hasFilenameInComposer(editor, images));
  }

  /* -------------------------------------------- HTML-to-Markdown Engine */

  function isIgnoredUiNode(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
    const tag = el.tagName.toLowerCase();
    if (tag === 'script' || tag === 'style' || tag === 'svg' || tag === 'mat-icon' || tag === 'button') return true;
    if (tag === 'remy-confirmation-card-v2' || tag === 'model-thoughts' || tag === 'thought-chip') return true;
    if (el.getAttribute('aria-hidden') === 'true') return true;
    if (el.getAttribute('role') === 'toolbar' || el.getAttribute('data-testid') === 'chat-response-action-bar') return true;
    const cls = String(el.className || '');
    if (/(copy-button|feedback|action-bar|response-footer|tts-button|visually-hidden|cdk-visually-hidden|sr-only|thoughts-header|code-block-decoration)/i.test(cls)) {
      return true;
    }
    return false;
  }

  function extractCodeBlockMarkdown(el) {
    let lang = '';
    const langEl = el.querySelector('.code-block-decoration span, .language-label, [data-test-id="code-language"]');
    if (langEl) {
      lang = normText(langEl.textContent).toLowerCase().replace(/[^a-z0-9_+-]/g, '');
    }
    const codeEl = el.querySelector('pre code, code, pre');
    if (!lang && codeEl && codeEl.className) {
      const m = String(codeEl.className).match(/language-([a-z0-9_+-]+)/i);
      if (m) lang = m[1].toLowerCase();
    }
    const raw = codeEl ? (codeEl.textContent || '') : (el.textContent || '');
    const body = raw.replace(/\r\n/g, '\n').replace(/\n+$/, '');
    return '\n```' + lang + '\n' + body + '\n```\n';
  }

  function extractTableMarkdown(tableEl) {
    const rows = Array.from(tableEl.querySelectorAll('tr'));
    if (!rows.length) return '';
    const matrix = rows.map(function (tr) {
      return Array.from(tr.querySelectorAll('th, td')).map(function (cell) {
        return domToMarkdown(cell).replace(/\n+/g, ' ').replace(/\|/g, '\\|').trim();
      });
    }).filter(function (r) { return r.length > 0; });
    if (!matrix.length) return '';
    const colCount = Math.max.apply(null, matrix.map(function (r) { return r.length; }));
    const padRow = function (r) {
      while (r.length < colCount) r.push('');
      return '| ' + r.join(' | ') + ' |';
    };
    const lines = [];
    lines.push(padRow(matrix[0]));
    lines.push('| ' + Array(colCount).fill('---').join(' | ') + ' |');
    for (let i = 1; i < matrix.length; i++) {
      lines.push(padRow(matrix[i]));
    }
    return '\n' + lines.join('\n') + '\n';
  }

  function domToMarkdown(node, listDepth) {
    if (!node) return '';
    const depth = listDepth || 0;

    if (node.nodeType === Node.TEXT_NODE) {
      return node.nodeValue || '';
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    if (isIgnoredUiNode(node)) return '';

    const tag = node.tagName.toLowerCase();

    if (tag === 'code-block') {
      return extractCodeBlockMarkdown(node);
    }
    if (tag === 'pre') {
      return extractCodeBlockMarkdown(node);
    }
    if (tag === 'code') {
      const txt = (node.textContent || '').replace(/`/g, '\\`');
      return '`' + txt + '`';
    }
    if (tag === 'br') return '\n';
    if (tag === 'hr') return '\n---\n';
    if (tag === 'table') return extractTableMarkdown(node);

    if (tag === 'a') {
      const href = node.getAttribute('href') || '';
      const label = normText(childrenToMarkdown(node, depth));
      if (href && /^https?:\/\//i.test(href)) {
        return '[' + (label || href) + '](' + href + ')';
      }
      return label;
    }

    if (/^h[1-6]$/.test(tag)) {
      const lvl = Number(tag.charAt(1));
      const inner = normText(childrenToMarkdown(node, depth));
      return inner ? ('\n' + '#'.repeat(lvl) + ' ' + inner + '\n\n') : '';
    }

    if (tag === 'strong' || tag === 'b') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? ('**' + inner + '**') : '';
    }
    if (tag === 'em' || tag === 'i') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? ('*' + inner + '*') : '';
    }

    if (tag === 'blockquote') {
      const inner = childrenToMarkdown(node, depth).trim();
      if (!inner) return '';
      return '\n' + inner.split('\n').map(function (l) { return '> ' + l; }).join('\n') + '\n\n';
    }

    if (tag === 'ul' || tag === 'ol') {
      const items = Array.from(node.children).filter(function (c) {
        return c.tagName && c.tagName.toLowerCase() === 'li';
      });
      const indent = '  '.repeat(depth);
      const lines = items.map(function (li, idx) {
        const bullet = tag === 'ol' ? ((idx + 1) + '. ') : '- ';
        const inner = childrenToMarkdown(li, depth + 1).trim();
        return indent + bullet + inner;
      });
      return '\n' + lines.join('\n') + '\n';
    }

    if (tag === 'p') {
      const inner = childrenToMarkdown(node, depth).trim();
      return inner ? (inner + '\n\n') : '';
    }

    // Default container recursion
    return childrenToMarkdown(node, depth);
  }

  function childrenToMarkdown(el, depth) {
    let out = '';
    for (let i = 0; i < el.childNodes.length; i++) {
      out += domToMarkdown(el.childNodes[i], depth);
    }
    return out;
  }

  function autoExpandThoughtsIfCollapsed(container, expandedSet) {
    if (!container) return;
    const toggleBtns = container.querySelectorAll(
      'model-thoughts button[aria-expanded="false"], thought-chip button[aria-expanded="false"], button.thoughts-header-button[aria-expanded="false"], [data-test-id*="thought"] button[aria-expanded="false"], [class*="thought"] button[aria-expanded="false"], [class*="trajectory"] button[aria-expanded="false"], [class*="reasoning"] button[aria-expanded="false"]'
    );
    for (const btn of toggleBtns) {
      if (expandedSet.has(btn) || !isVisible(btn)) continue;
      expandedSet.add(btn);
      dispatchRealClick(btn);
    }
  }

  function isInsideThoughtNode(el) {
    if (!el || !el.closest) return false;
    return !!el.closest(
      'model-thoughts, thought-chip, [data-test-id*="thought"], [class*="model-thoughts"], [class*="thoughts-content"], [class*="thought-body"], remy-confirmation-card-v2'
    );
  }

  function extractThinkingText(container) {
    if (!container) return '';
    const parts = [];
    const seen = new Set();
    const ignoreLabelRe = /^(show\s*thinking|hide\s*thinking|thinking|thinking\s*it\s*through\.{0,3}|thought\s*for\s*\d+|显示思考过程|隐藏思考过程|思考过程|已思考|gemini\s*said)$/i;

    const pushLine = function (raw) {
      const txt = normText(raw);
      if (!txt || txt.length < 3 || txt.length > 320 || ignoreLabelRe.test(txt)) return;
      if (seen.has(txt)) return;
      seen.add(txt);
      parts.push(txt);
    };

    // 1) Read expanded thoughts body inside model-thoughts / reasoning blocks
    const bodyNodes = container.querySelectorAll(
      'model-thoughts .thoughts-content, model-thoughts .markdown, model-thoughts .thought-body, model-thoughts p, [data-test-id="thoughts-content"], [class*="trajectory"] p, [class*="reasoning"] p, [class*="step-detail"]'
    );
    for (const el of bodyNodes) {
      if (el.closest('button') || el.closest('message-content')) continue;
      pushLine(el.textContent);
    }

    // 2) Read Task-mode trajectory & step list appearing BEFORE message-content
    // (e.g. "Explained the definition...", "Translating your query...", "Google Search", "Complete")
    const firstMsg = container.querySelector('message-content, .model-response-text, [data-model-response-turn-id]');
    const preAnswerNodes = container.querySelectorAll(
      'button, [role="button"], li, p, span, div'
    );
    for (const el of preAnswerNodes) {
      if (!isVisible(el)) continue;
      if (firstMsg && (el === firstMsg || firstMsg.contains(el) || el.contains(firstMsg))) continue;
      if (firstMsg && (el.compareDocumentPosition(firstMsg) & Node.DOCUMENT_POSITION_FOLLOWING) === 0) continue;
      if (el.closest('remy-confirmation-card-v2, .response-footer, source-footnote, sources-carousel, .action-bar, .feedback, [data-testid="chat-response-action-bar"], [role="toolbar"]')) continue;
      // Only read leaf-ish text nodes (no nested block children) so we capture each step as a clean separate line
      if (el.querySelector('div, p, li, ul, ol, section, article, button')) continue;
      const clone = el.cloneNode(true);
      clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
      pushLine(clone.textContent);
    }

    return parts.join('\n').trim();
  }

  function extractResponseMarkdown(container) {
    if (!container) return '';

    // Strictly extract ONLY from main answer containers (message-content / .model-response-text),
    // NEVER from Task-mode trajectory / thought blocks above the answer!
    const collectNonNested = function (nodes) {
      const list = Array.from(nodes).filter(function (el) {
        if (!el.isConnected || isInsideThoughtNode(el)) return false;
        // Background/occluded Chromium windows can report a zero-size bounding rect
        // even when answer text is present. Check CSS visibility instead of geometry.
        for (let cur = el; cur && cur !== container.parentElement; cur = cur.parentElement) {
          const style = window.getComputedStyle(cur);
          if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0' ||
              cur.hidden || cur.getAttribute('aria-hidden') === 'true') return false;
        }
        return true;
      });
      return list.filter(function (el) {
        return !list.some(function (other) { return other !== el && other.contains(el); });
      });
    };

    let roots = collectNonNested(container.querySelectorAll('message-content, .model-response-text, [data-model-response-turn-id]'));
    if (!roots.length && container.matches && container.matches('message-content, .model-response-text, [data-model-response-turn-id]')) {
      roots = collectNonNested([container]);
    }
    if (!roots.length) {
      return '';
    }

    let md = roots
      .map(function (r) { return domToMarkdown(r, 0).trim(); })
      .filter(Boolean)
      .join('\n\n');

    // Append any Google Search source/citation chips located outside .markdown inside the response container
    const linksInMd = new Set();
    const linkRe = /https?:\/\/[^\s)]+/g;
    let m;
    while ((m = linkRe.exec(md)) !== null) linksInMd.add(m[0]);

    const extraSources = [];
    const sourceLinks = container.querySelectorAll(
      'source-footnote a[href^="http"], sources-carousel a[href^="http"], .citation-chip a[href^="http"], [data-test-id*="source"] a[href^="http"]'
    );
    for (const a of sourceLinks) {
      const href = a.getAttribute('href');
      if (!href || linksInMd.has(href)) continue;
      linksInMd.add(href);
      const title = normText(a.textContent) || href;
      extraSources.push('- [' + title + '](' + href + ')');
    }
    if (extraSources.length) {
      md = md.trimEnd() + '\n\n**Sources:**\n' + extraSources.join('\n');
    }

    return md.replace(/\n{3,}/g, '\n\n').trim();
  }

  function countSourceChips(container) {
    if (!container) return 0;
    const seen = new Set();
    const sourceLinks = container.querySelectorAll(
      'source-footnote a[href^="http"], sources-carousel a[href^="http"], .citation-chip a[href^="http"], [data-test-id*="source"] a[href^="http"]'
    );
    for (const a of sourceLinks) {
      const href = a.getAttribute('href');
      if (href) seen.add(href);
    }
    return seen.size;
  }

  /* ----------------------------------------------- Image Output Capture */

  async function captureResponseImages(container, minPx) {
    if (!container) return [];
    // Wait briefly if generated images are still finishing decode
    const waitDeadline = Date.now() + 4000;
    while (Date.now() < waitDeadline) {
      const pending = Array.from(container.querySelectorAll('img')).some(function (im) {
        const s = im.currentSrc || im.src || '';
        return s && s.indexOf('favicon') === -1 && (!im.complete || im.naturalWidth === 0);
      });
      if (!pending) break;
      await sleep(250);
    }
    const threshold = Number(minPx) || 128;
    const imgs = Array.from(container.querySelectorAll('img'));
    const seenSrc = new Set();
    const captured = [];

    for (const img of imgs) {
      const src = img.currentSrc || img.src || '';
      if (!src || seenSrc.has(src)) continue;
      if (src.indexOf('favicon') !== -1 || src.indexOf('avatar') !== -1) continue;
      const w = img.naturalWidth || img.width || 0;
      const h = img.naturalHeight || img.height || 0;
      if (w < threshold || h < threshold) continue;
      seenSrc.add(src);

      try {
        if (src.startsWith('data:image/')) {
          const parts = src.split(',');
          const mimeMatch = parts[0].match(/data:([^;]+);base64/);
          captured.push({
            mimeType: mimeMatch ? mimeMatch[1] : 'image/png',
            dataBase64: parts[1] || '',
            alt: img.alt || 'Generated image'
          });
          continue;
        }
        // Ask Service Worker to fetch with credentials + host_permissions (avoids page CORS)
        const resp = await new Promise(function (resolve) {
          chrome.runtime.sendMessage({ type: 'BRIDGE_FETCH_IMAGE', url: src }, function (r) {
            if (chrome.runtime.lastError) resolve({ ok: false, error: chrome.runtime.lastError.message });
            else resolve(r || { ok: false });
          });
        });
        if (resp && resp.ok && resp.data && resp.data.dataBase64) {
          captured.push({
            mimeType: resp.data.mimeType || 'image/png',
            dataBase64: resp.data.dataBase64,
            alt: img.alt || 'Generated image'
          });
        }
      } catch (e) { /* skip broken image */ }
    }
    return captured;
  }

  /* --------------------------------------------------- New Chat Helper */

  function clickAllConversationsExpandIfCollapsed() {
    const candidates = document.querySelectorAll('button, [role="button"], a, div, span');
    for (const el of candidates) {
      if (!isVisible(el)) continue;
      const r = el.getBoundingClientRect();
      // Left sidebar region (x < 360px), compact header row like "All >"
      if (r.left > 340 || r.width < 20 || r.width > 260 || r.height < 16 || r.height > 56) continue;
      const clone = el.cloneNode(true);
      if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
      const txt = normText(clone.textContent).toLowerCase();
      if (txt === 'all' || txt === 'all chats' || txt === 'recent' || txt === '全部' || txt === '最近') {
        const target = el.closest('button, [role="button"], a') || el;
        dispatchRealClick(target);
        return true;
      }
    }
    return false;
  }

  async function listConversations() {
    const collect = function () {
      const items = [];
      const seen = new Set();
      const curPath = location.pathname.replace(/\/+$/, '');

      // 1) Standard <a href="/app/<id>"> links
      const links = document.querySelectorAll('a[href*="/app/"]');
      for (const a of links) {
        const href = a.getAttribute('href') || '';
        const m = href.match(/\/app\/([a-zA-Z0-9_-]{6,})/);
        if (!m) continue;
        const id = m[1];
        if (id === 'settings' || id === 'usage' || id === 'download') continue;
        if (seen.has(id)) continue;
        seen.add(id);
        const clone = a.cloneNode(true);
        clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
        const title = normText(clone.textContent) || id;
        const fullUrl = new URL('/app/' + id, location.origin).href;
        items.push({
          id: id,
          title: title.slice(0, 80),
          url: fullUrl,
          active: curPath.endsWith('/app/' + id)
        });
        if (items.length >= 25) break;
      }

      // 2) Fallback: new Gemini sidebar uses non-<a> conversation rows under "All" (div/button with conversation title)
      if (!items.length) {
        const rows = document.querySelectorAll(
          '[data-test-id="conversation"], .conversation, conversations-list [role="button"], conversations-list [role="listitem"], side-navigation-content [role="listitem"], .conversation-items-container [role="button"], .conversation-items-container a'
        );
        for (const row of rows) {
          if (!isVisible(row)) continue;
          const r = row.getBoundingClientRect();
          if (r.left > 360 || r.height < 18 || r.height > 80) continue;
          const clone = row.cloneNode(true);
          clone.querySelectorAll('mat-icon, svg, button').forEach(function (n) { n.remove(); });
          const title = normText(clone.textContent);
          if (!title || title.length < 2 || /^(all|new chat|library|images|scheduled|students|more|notebooks|new notebook)$/i.test(title)) {
            continue;
          }
          if (seen.has(title)) continue;
          seen.add(title);
          const a = row.matches('a[href*="/app/"]') ? row : row.querySelector('a[href*="/app/"]');
          const href = a ? (a.getAttribute('href') || '') : '';
          const m = href.match(/\/app\/([a-zA-Z0-9_-]{6,})/);
          const id = m ? m[1] : ('row_' + items.length);
          const fullUrl = m ? new URL('/app/' + m[1], location.origin).href : '';
          items.push({
            id: id,
            title: title.slice(0, 80),
            url: fullUrl,
            active: !!(m && curPath.endsWith('/app/' + m[1])) || /selected|active/i.test(String(row.className || ''))
          });
          if (items.length >= 25) break;
        }
      }
      return items;
    };

    let items = collect();
    if (!items.length) {
      // Try expanding collapsed "All >" section first
      if (clickAllConversationsExpandIfCollapsed()) {
        await sleep(600);
        items = collect();
      }
    }
    if (!items.length) {
      // Try opening collapsed main sidebar, then clicking "All >"
      const menuBtn = document.querySelector(
        '[data-test-id="side-nav-menu-button"], button[aria-label*="Main menu" i], button[aria-label*="主菜单"], button[aria-label*="展开菜单"], button[aria-label*="Toggle navigation" i]'
      );
      if (menuBtn && isVisible(menuBtn)) {
        dispatchRealClick(menuBtn);
        await sleep(500);
        items = collect();
        if (!items.length && clickAllConversationsExpandIfCollapsed()) {
          await sleep(600);
          items = collect();
        }
      }
    }
    return { ok: true, items: items, currentUrl: location.href };
  }

  async function openConversationByClick(titleToMatch) {
    const want = normText(titleToMatch).toLowerCase();
    if (!want) return { ok: false, error: 'Empty conversation title.' };
    const findRow = function () {
      const rows = document.querySelectorAll(
        'a[href*="/app/"], [data-test-id="conversation"], .conversation, conversations-list [role="button"], conversations-list [role="listitem"], side-navigation-content [role="listitem"]'
      );
      for (const row of rows) {
        if (!isVisible(row)) continue;
        const clone = row.cloneNode(true);
        clone.querySelectorAll('mat-icon, svg, button').forEach(function (n) { n.remove(); });
        const t = normText(clone.textContent).toLowerCase();
        if (t === want || t.indexOf(want) !== -1) return row;
      }
      return null;
    };
    let row = findRow();
    if (!row && clickAllConversationsExpandIfCollapsed()) {
      await sleep(550);
      row = findRow();
    }
    if (!row) return { ok: false, error: 'Conversation row not found in sidebar.' };
    dispatchRealClick(row);
    await sleep(1200);
    return { ok: true, url: location.href };
  }

  /* -------------------------------------- Conversation Rename & Delete */

  function extractConversationIdFromUrl(url) {
    const raw = String(url || (typeof location !== 'undefined' ? location.href : '') || '');
    const m = raw.match(/\/app\/([a-zA-Z0-9_-]{6,})(?:[/?#]|$)/);
    if (!m) return '';
    const id = m[1];
    if (id === 'settings' || id === 'usage' || id === 'download') return '';
    return id;
  }

  function extractRowTitle(row) {
    if (!row) return '';
    try {
      const clone = row.cloneNode(true);
      if (clone.querySelectorAll) {
        clone.querySelectorAll('mat-icon, svg, button').forEach(function (n) { n.remove(); });
      }
      return normText(clone.textContent);
    } catch (e) {
      return normText(row.textContent || row.innerText || '');
    }
  }

  function findConversationRowElement(convId) {
    const targetId = String(convId || '').trim();
    const curPath = (typeof location !== 'undefined' && location.pathname)
      ? location.pathname.replace(/\/+$/, '')
      : '';

    if (targetId) {
      const links = document.querySelectorAll('a[href*="/app/"]');
      for (const a of links) {
        const href = a.getAttribute('href') || '';
        const id = extractConversationIdFromUrl(href);
        if (id === targetId) {
          const wrapper = a.closest('[data-test-id="conversation"], .conversation, [role="listitem"], li');
          if (wrapper && wrapper.querySelectorAll && wrapper.querySelectorAll('a[href*="/app/"]').length <= 1) {
            return wrapper;
          }
          return a;
        }
      }
    }

    const rows = document.querySelectorAll(
      '[data-test-id="conversation"], .conversation, conversations-list [role="listitem"], side-navigation-content [role="listitem"], .conversation-items-container [role="button"]'
    );
    for (const row of rows) {
      if (!isVisible(row)) continue;
      const a = row.matches && row.matches('a[href*="/app/"]')
        ? row
        : (row.querySelector ? row.querySelector('a[href*="/app/"]') : null);
      const id = a ? extractConversationIdFromUrl(a.getAttribute('href') || '') : '';
      if (targetId && id && id === targetId) return row;
      if (!targetId && ((id && curPath.endsWith('/app/' + id)) || /selected|active/i.test(String(row.className || '')))) {
        return row;
      }
    }
    return null;
  }

  async function ensureSidebarConversationsVisible(convId) {
    if (findConversationRowElement(convId)) return true;
    if (clickAllConversationsExpandIfCollapsed()) {
      await sleep(500);
      if (findConversationRowElement(convId)) return true;
    }
    const menuBtn = document.querySelector(
      '[data-test-id="side-nav-menu-button"], button[aria-label*="Main menu" i], button[aria-label*="主菜单"], button[aria-label*="展开菜单"], button[aria-label*="Toggle navigation" i]'
    );
    if (menuBtn && isVisible(menuBtn)) {
      dispatchRealClick(menuBtn);
      await sleep(500);
      if (findConversationRowElement(convId)) return true;
      if (clickAllConversationsExpandIfCollapsed()) {
        await sleep(500);
        if (findConversationRowElement(convId)) return true;
      }
    }
    return !!findConversationRowElement(convId);
  }

  function findRowActionMenuButton(row) {
    if (!row) return null;
    const scopes = [row];
    const parent = row.parentElement;
    if (parent && parent.querySelectorAll) {
      const siblingLinks = parent.querySelectorAll('a[href*="/app/"]');
      if (siblingLinks.length <= 1) {
        scopes.push(parent);
      }
    }
    const selectors = [
      '[data-test-id="actions-menu-button"] button',
      'button[data-test-id="actions-menu-button"]',
      'button[aria-label*="More options" i]',
      'button[aria-label*="More actions" i]',
      'button[aria-label*="Conversation options" i]',
      'button[aria-label*="Options" i]',
      'button[aria-label*="更多"]',
      'button[aria-label*="选项"]',
      '[data-test-id="actions-menu-button"]'
    ];
    const unwrapButton = function (el) {
      if (!el) return null;
      if (String(el.tagName || '').toUpperCase() === 'BUTTON') return el;
      const inner = el.querySelector ? el.querySelector('button') : null;
      return inner || el;
    };
    const isActionable = function (btn, requireVisible) {
      if (!btn || !btn.isConnected || btn.disabled || btn.getAttribute('aria-disabled') === 'true') return false;
      if (requireVisible && !isCssVisible(btn)) return false;
      if (!requireVisible) {
        for (let cur = btn; cur && cur !== document.documentElement; cur = cur.parentElement) {
          const style = window.getComputedStyle(cur);
          if (style && style.display === 'none') return false;
          if (cur.hidden) return false;
        }
      }
      return true;
    };
    const search = function (requireVisible) {
      for (const scope of scopes) {
        for (const sel of selectors) {
          const list = scope.querySelectorAll ? scope.querySelectorAll(sel) : [];
          for (const raw of list) {
            const btn = unwrapButton(raw);
            if (isActionable(btn, requireVisible)) return btn;
          }
        }
        const allBtns = scope.querySelectorAll ? scope.querySelectorAll('button') : [];
        for (const btn of allBtns) {
          if (!isActionable(btn, requireVisible)) continue;
          const icon = btn.querySelector && btn.querySelector(
            'mat-icon[fonticon="more_vert"], mat-icon[data-mat-icon-name="more_vert"], mat-icon[fonticon="more_horiz"], mat-icon[data-mat-icon-name="more_horiz"]'
          );
          if (icon) return btn;
          const txt = normText(btn.textContent || '');
          if (txt === 'more_vert' || txt === 'more_horiz' || txt === '...' || txt === '⋯') {
            return btn;
          }
        }
      }
      return null;
    };
    return search(true) || search(false);
  }

  function findMenuItemByPattern(regex, testIdSelectors, root) {
    const scope = (root && typeof root.querySelectorAll === 'function') ? root : document;
    for (const sel of (testIdSelectors || [])) {
      const list = scope.querySelectorAll(sel);
      for (const el of list) {
        if (isCssVisible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true') {
          return el;
        }
      }
    }
    const items = scope.querySelectorAll(
      '[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item, .cdk-overlay-pane button, [role="menu"] button'
    );
    for (const el of items) {
      if (!isCssVisible(el) || el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
      const clone = el.cloneNode(true);
      if (clone.querySelectorAll) clone.querySelectorAll('mat-icon, svg').forEach(function (n) { n.remove(); });
      const label = normText(clone.textContent || el.getAttribute('aria-label') || '');
      if (label && regex.test(label)) return el;
    }
    return null;
  }

  function getVisibleOverlayMenus() {
    const panes = document.querySelectorAll('[role="menu"], .mat-mdc-menu-panel, .cdk-overlay-pane');
    const out = [];
    for (const p of panes) {
      if (isCssVisible(p)) out.push(p);
    }
    return out;
  }

  async function openConversationActionMenu(row) {
    if (!row) return null;
    const staleItems = document.querySelectorAll('[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item');
    let hasStale = false;
    for (const mi of staleItems) {
      if (isCssVisible(mi)) { hasStale = true; break; }
    }
    if (hasStale) {
      try {
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
      } catch (e) { /* ignore in synthetic DOM */ }
      await sleep(80);
    }
    const prePanes = new Set(getVisibleOverlayMenus());
    const preVisibleItems = new Set();
    for (const mi of document.querySelectorAll('[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item, [data-test-id="rename-button"], [data-test-id="delete-button"]')) {
      if (isCssVisible(mi)) preVisibleItems.add(mi);
    }
    try {
      row.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }));
      row.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    } catch (e) { /* ignore in synthetic DOM */ }
    await sleep(120);
    const btn = findRowActionMenuButton(row);
    if (!btn) return null;
    dispatchRealClick(btn);
    const deadline = Date.now() + 2000;
    while (Date.now() < deadline) {
      const curPanes = getVisibleOverlayMenus();
      for (const pane of curPanes) {
        if (!prePanes.has(pane)) {
          const inner = pane.querySelectorAll
            ? pane.querySelectorAll('[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item, [data-test-id="rename-button"], [data-test-id="delete-button"]')
            : [];
          for (const mi of inner) {
            if (isCssVisible(mi)) return { ok: true, root: pane };
          }
        }
      }
      const menuItems = document.querySelectorAll(
        '[role="menuitem"], .mat-mdc-menu-item, .mat-menu-item, [data-test-id="rename-button"], [data-test-id="delete-button"]'
      );
      for (const mi of menuItems) {
        if (isCssVisible(mi) && !preVisibleItems.has(mi)) {
          const ownerPane = mi.closest ? mi.closest('[role="menu"], .mat-mdc-menu-panel, .cdk-overlay-pane') : null;
          return { ok: true, root: ownerPane || document };
        }
      }
      await sleep(80);
    }
    return null;
  }

  function setNativeInputValue(input, value) {
    if (!input) return;
    try {
      const proto = typeof HTMLInputElement !== 'undefined' ? HTMLInputElement.prototype : null;
      const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
      if (desc && typeof desc.set === 'function') {
        desc.set.call(input, value);
      } else {
        input.value = value;
      }
    } catch (e) {
      input.value = value;
    }
    try { input.dispatchEvent(new Event('input', { bubbles: true, composed: true })); } catch (e) {}
    try { input.dispatchEvent(new Event('change', { bubbles: true, composed: true })); } catch (e) {}
  }

  function getVisibleDialogs() {
    const dialogs = document.querySelectorAll('[role="dialog"], [role="alertdialog"], mat-dialog-container, .mdc-dialog, .cdk-overlay-pane');
    const visibleDialogs = [];
    for (const dlg of dialogs) {
      if (isCssVisible(dlg)) visibleDialogs.push(dlg);
    }
    return visibleDialogs;
  }

  var lastTakeBreakDismissAt = 0;
  var dismissedTakeBreakDialogs = typeof WeakSet === 'function' ? new WeakSet() : null;

  function isTakeABreakDialogText(text) {
    if (!text) return false;
    const zhTitle = /(休息一下|稍微休息|休息片刻|休息一会儿|休息一會兒)/;
    const zhBody = /(AI\s*助理|AI\s*助手|而不是真人|並非真人|并非真人|聊了好一会儿|聊了好一會兒|聊了很久)/i;
    if (zhTitle.test(text) && zhBody.test(text)) return true;
    const enTitle = /\b(take|time\s+for)\s+a\s+break\b/i;
    const enBody = /(not\s+a\s+human|chatting\s+with\s+gemini|been\s+chatting|talking\s+to\s+an?\s+ai\b)/i;
    return enTitle.test(text) && enBody.test(text);
  }

  function hasVisibleTakeABreakDialog() {
    try {
      const visibleDialogs = getVisibleDialogs();
      for (const dlg of visibleDialogs) {
        const txt = normText((dlg && (dlg.innerText || dlg.textContent)) || '');
        if (isTakeABreakDialogText(txt)) return true;
      }
    } catch (_e) { /* ignore */ }
    return false;
  }

  function dismissTakeABreakDialog(opts) {
    try {
      const force = !!(opts && opts.force);
      const now = Date.now();
      if (!force && now - lastTakeBreakDismissAt < 3000) return false;
      const visibleDialogs = getVisibleDialogs();
      for (const dlg of visibleDialogs) {
        if (dismissedTakeBreakDialogs && dlg && typeof dlg === 'object' && dismissedTakeBreakDialogs.has(dlg)) {
          continue;
        }
        const txt = normText((dlg && (dlg.innerText || dlg.textContent)) || '');
        if (!isTakeABreakDialogText(txt)) continue;
        const btns = dlg.querySelectorAll ? dlg.querySelectorAll('button, [role="button"]') : [];
        for (const btn of btns) {
          if (dismissedTakeBreakDialogs && btn && typeof btn === 'object' && dismissedTakeBreakDialogs.has(btn)) {
            continue;
          }
          const ariaDisabled = String((btn.getAttribute && btn.getAttribute('aria-disabled')) || '').toLowerCase() === 'true';
          if (!isCssVisible(btn) || btn.disabled || ariaDisabled) continue;
          const label = normText(btn.innerText || '')
            || normText(btn.textContent || '')
            || normText((btn.getAttribute && btn.getAttribute('aria-label')) || '');
          if (/^(知道了|我知道了|好的|got\s+it|ok|okay|dismiss)$/i.test(label)) {
            lastTakeBreakDismissAt = now;
            if (dismissedTakeBreakDialogs) {
              if (dlg && typeof dlg === 'object') dismissedTakeBreakDialogs.add(dlg);
              if (btn && typeof btn === 'object') dismissedTakeBreakDialogs.add(btn);
            }
            try {
              if (typeof btn.click === 'function') btn.click();
            } catch (_e) { /* ignore */ }
            return true;
          }
        }
      }
    } catch (_e) { /* ignore */ }
    return false;
  }

  function findDialogConfirmButton(pattern, testIdSelectors, excludeDialogs, preferDialog) {
    const allVisible = getVisibleDialogs();
    const filtered = (excludeDialogs && excludeDialogs.size)
      ? allVisible.filter(function (dlg) { return !excludeDialogs.has(dlg); })
      : allVisible;
    const visibleDialogs = preferDialog
      ? [preferDialog].concat(filtered.filter(function (d) { return d !== preferDialog; }))
      : filtered;
    for (const dlg of visibleDialogs) {
      for (const sel of (testIdSelectors || [])) {
        const list = dlg.querySelectorAll ? dlg.querySelectorAll(sel) : [];
        for (const el of list) {
          if (isCssVisible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true') {
            return el;
          }
        }
      }
      const btns = dlg.querySelectorAll ? dlg.querySelectorAll('button') : [];
      for (const btn of btns) {
        if (!isCssVisible(btn) || btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
        const role = String((btn.getAttribute && btn.getAttribute('role')) || '').toLowerCase();
        if (role === 'menuitem' || (btn.matches && btn.matches('.mat-mdc-menu-item, .mat-menu-item'))) continue;
        const label = normText(btn.textContent || btn.getAttribute('aria-label') || '');
        if (!label || /^(cancel|取消|close|关闭)$/i.test(label)) continue;
        if (pattern.test(label)) return btn;
      }
    }
    if (visibleDialogs.length === 0) {
      for (const sel of (testIdSelectors || [])) {
        const list = document.querySelectorAll(sel);
        for (const el of list) {
          if (isCssVisible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true') {
            return el;
          }
        }
      }
    }
    return null;
  }

  async function renameConversation(opts) {
    const cfg = opts || {};
    const waitMs = Math.max(500, Math.min(10000, Number(cfg.waitMs) || 4500));
    const settleTitleMs = Math.max(0, Math.min(5000, Number(cfg.settleTitleMs) || 0));
    const verifyAfterMs = Math.max(0, Math.min(3000, Number(cfg.verifyAfterMs) || 0));
    const explicitTitle = normText(cfg.title || '');
    const prefix = normText(cfg.prefix || '').slice(0, 48);
    if (!explicitTitle && !prefix) {
      return { ok: false, error: 'Missing title or prefix.' };
    }

    let convId = String(cfg.conversationId || '').trim() || extractConversationIdFromUrl();
    const urlDeadline = Date.now() + Math.min(waitMs, 3500);
    while (!convId && Date.now() < urlDeadline) {
      await sleep(150);
      convId = extractConversationIdFromUrl();
    }
    if (!convId) {
      return { ok: false, error: 'Not in a saved conversation (/app/<id>).' };
    }

    const PLACEHOLDER_TITLE_RE = /^(new chat|new conversation|untitled|chat|conversation|新对话|新建对话|新会话|未命名|未命名对话)$/i;
    await ensureSidebarConversationsVisible(convId);
    let row = null;
    let currentTitle = '';
    const rowDeadline = Date.now() + waitMs;
    let settleDeadline = 0;
    while (Date.now() < rowDeadline) {
      row = findConversationRowElement(convId);
      if (row) {
        currentTitle = extractRowTitle(row);
        if (currentTitle && currentTitle !== convId) {
          if (settleTitleMs > 0 && PLACEHOLDER_TITLE_RE.test(currentTitle)) {
            if (!settleDeadline) settleDeadline = Math.min(rowDeadline, Date.now() + settleTitleMs);
            if (Date.now() >= settleDeadline) break;
          } else {
            break;
          }
        }
      }
      await sleep(200);
    }
    if (!row) {
      return { ok: false, conversationId: convId, error: 'Conversation row not found in sidebar.' };
    }

    let desiredTitle = '';
    if (explicitTitle) {
      desiredTitle = explicitTitle.slice(0, 120);
      if (currentTitle === desiredTitle) {
        return { ok: true, skipped: true, conversationId: convId, title: currentTitle };
      }
    } else {
      const bracketedPrefix = /[\]】]$/.test(prefix);
      if (
        currentTitle === prefix ||
        (bracketedPrefix
          ? currentTitle.startsWith(prefix)
          : (currentTitle.startsWith(prefix) && /^[\s:：\-—–_·]/.test(currentTitle.slice(prefix.length))))
      ) {
        return { ok: true, skipped: true, conversationId: convId, title: currentTitle };
      }
      const isPlaceholder = !currentTitle || PLACEHOLDER_TITLE_RE.test(currentTitle);
      if (isPlaceholder) {
        desiredTitle = prefix.slice(0, 120);
      } else {
        const barePrefix = prefix
          .replace(/^(?:\[|【)\s*/, '')
          .replace(/\s*(?:\]|】)$/, '')
          .replace(/^CLI[\-_·\s]+/i, '')
          .trim();
        if (
          barePrefix &&
          (currentTitle === barePrefix ||
            (currentTitle.startsWith(barePrefix) && /^[\s:：\-—–_·]/.test(currentTitle.slice(barePrefix.length))))
        ) {
          const tail = currentTitle.slice(barePrefix.length).replace(/^[\s:：\-—–_·]+/, '').trim();
          desiredTitle = (tail ? (prefix + ' ' + tail) : prefix).slice(0, 120);
        } else {
          desiredTitle = (prefix + ' ' + currentTitle).trim().slice(0, 120);
        }
      }
    }

    async function performDialogRename(targetRow, targetTitle) {
      const menuOpened = await openConversationActionMenu(targetRow);
      if (!menuOpened || !menuOpened.ok) {
        return { ok: false, conversationId: convId, error: 'Could not open conversation actions menu.' };
      }
      const renameItem = findMenuItemByPattern(/(^|\b)rename(\b|$)|重命名/i, [
        '[data-test-id="rename-button"]',
        'button[aria-label*="Rename" i]',
        'button[aria-label*="重命名"]'
      ], menuOpened.root);
      if (!renameItem) {
        return { ok: false, conversationId: convId, error: 'Rename menu item not found.' };
      }
      dispatchRealClick(renameItem);

      let input = null;
      const inputDeadline = Date.now() + 3500;
      const inputSelectors = [
        '[role="dialog"] input',
        'mat-dialog-container input',
        '.cdk-overlay-pane input',
        'input[aria-label*="Rename" i]',
        'input[aria-label*="重命名"]',
        'input.native-input',
        'input[type="text"]'
      ];
      while (Date.now() < inputDeadline && !input) {
        for (const sel of inputSelectors) {
          const list = document.querySelectorAll(sel);
          for (const el of list) {
            if (isCssVisible(el) && !el.disabled) {
              input = el;
              break;
            }
          }
          if (input) break;
        }
        if (!input) await sleep(80);
      }
      if (!input) {
        return { ok: false, conversationId: convId, error: 'Rename input field not found.' };
      }

      const ownerDialog = input.closest
        ? input.closest('[role="dialog"], [role="alertdialog"], mat-dialog-container, .mdc-dialog, .cdk-overlay-pane')
        : null;
      try { input.focus(); } catch (e) {}
      setNativeInputValue(input, targetTitle);
      await sleep(80);

      const confirmBtn = findDialogConfirmButton(/^(rename|save|ok|confirm|重命名|保存|确定)$/i, [
        '[data-test-id="rename-confirm-button"]',
        '[data-test-id="confirm-button"]'
      ], null, ownerDialog);
      if (confirmBtn) {
        dispatchRealClick(confirmBtn);
      } else {
        try {
          input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
          input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', bubbles: true }));
        } catch (e) {}
      }

      const closeDeadline = Date.now() + 2500;
      let dialogClosed = false;
      while (Date.now() < closeDeadline) {
        if (!input.isConnected || !isCssVisible(input)) {
          dialogClosed = true;
          break;
        }
        await sleep(80);
      }
      if (!dialogClosed) {
        try {
          input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
        } catch (e) {}
        return { ok: false, conversationId: convId, error: 'Rename dialog did not close after confirm.' };
      }

      return { ok: true };
    }

    const firstRes = await performDialogRename(row, desiredTitle);
    if (!firstRes.ok) {
      return firstRes;
    }

    let retried = false;
    if (verifyAfterMs > 0) {
      await sleep(verifyAfterMs);
      const checkRow = findConversationRowElement(convId);
      const observed = checkRow ? extractRowTitle(checkRow) : '';
      if (!checkRow) {
        return { ok: false, retried: false, conversationId: convId, error: 'Conversation row disappeared during rename verification.' };
      }
      if (observed && observed !== desiredTitle) {
        const retryRes = await performDialogRename(checkRow, desiredTitle);
        if (!retryRes.ok) {
          return { ok: false, retried: true, conversationId: convId, error: retryRes.error || 'Rename retry failed.' };
        }
        retried = true;
        await sleep(250);
        const postRow = findConversationRowElement(convId);
        const postObserved = postRow ? extractRowTitle(postRow) : '';
        if (postObserved && postObserved !== desiredTitle) {
          return {
            ok: false,
            retried: true,
            conversationId: convId,
            title: postObserved,
            error: 'Conversation title was overwritten again after retry.'
          };
        }
      }
    }

    return {
      ok: true,
      skipped: false,
      retried: retried,
      conversationId: convId,
      previousTitle: currentTitle,
      title: desiredTitle
    };
  }

  async function deleteConversation(opts) {
    const cfg = opts || {};
    const waitMs = Math.max(500, Math.min(10000, Number(cfg.waitMs) || 3500));
    const convId = String(cfg.conversationId || '').trim() || extractConversationIdFromUrl();
    if (!convId) {
      return { ok: false, error: 'Refusing to delete: no saved conversation ID (/app/<id>).' };
    }

    await ensureSidebarConversationsVisible(convId);
    let row = null;
    const rowDeadline = Date.now() + waitMs;
    while (Date.now() < rowDeadline && !row) {
      row = findConversationRowElement(convId);
      if (!row) await sleep(200);
    }
    if (!row) {
      return { ok: false, conversationId: convId, error: 'Conversation row not found in sidebar.' };
    }

    const rowHref = (row.getAttribute && row.getAttribute('href')) ||
      ((row.querySelector && row.querySelector('a[href*="/app/"]')) ? row.querySelector('a[href*="/app/"]').getAttribute('href') : '');
    if (!rowHref || extractConversationIdFromUrl(rowHref) !== convId) {
      return { ok: false, deleted: false, conversationId: convId, error: 'Sidebar row href missing or mismatch; aborting delete.' };
    }

    const menuOpened = await openConversationActionMenu(row);
    if (!menuOpened) {
      return { ok: false, deleted: false, conversationId: convId, error: 'Could not open conversation actions menu.' };
    }
    const deleteItem = findMenuItemByPattern(/(^|\b)delete(\b|$)|删除/i, [
      '[data-test-id="delete-button"]',
      'button[aria-label*="Delete" i]',
      'button[aria-label*="删除"]'
    ], menuOpened.root);
    if (!deleteItem) {
      return { ok: false, deleted: false, conversationId: convId, error: 'Delete menu item not found.' };
    }
    const preDialogs = new Set(getVisibleDialogs());
    dispatchRealClick(deleteItem);

    let confirmBtn = null;
    const dlgDeadline = Date.now() + 2500;
    while (Date.now() < dlgDeadline && !confirmBtn) {
      confirmBtn = findDialogConfirmButton(/^(delete|confirm|删除|确认删除|确定)$/i, [
        '[data-test-id="delete-confirm-button"]',
        '[data-test-id="confirm-button"]'
      ], preDialogs);
      if (!confirmBtn) await sleep(80);
    }
    if (!confirmBtn) {
      return { ok: false, deleted: false, conversationId: convId, error: 'Delete confirmation button not found.' };
    }
    dispatchRealClick(confirmBtn);

    let confirmedGone = false;
    const doneDeadline = Date.now() + 3000;
    while (Date.now() < doneDeadline) {
      const stillInConv = extractConversationIdFromUrl() === convId;
      const rowStillThere = !!findConversationRowElement(convId);
      if (!stillInConv && !rowStillThere) {
        confirmedGone = true;
        break;
      }
      await sleep(120);
    }
    if (!confirmedGone) {
      return {
        ok: false,
        deleted: false,
        conversationId: convId,
        error: 'Delete not confirmed: conversation still present after timeout.',
        url: typeof location !== 'undefined' ? location.href : ''
      };
    }

    return {
      ok: true,
      deleted: true,
      conversationId: convId,
      url: typeof location !== 'undefined' ? location.href : ''
    };
  }

  async function openNewChat(noHardReload) {
    const currentEditor = findEditor();
    if (/^\/app\/?$/.test(location.pathname) && currentEditor &&
        countExistingUserTurns() === 0 && !normText(currentEditor.innerText || '')) {
      return noHardReload ? true : { ok: true, url: location.href };
    }
    const selectors = [
      '[data-test-id="new-chat-button"]',
      'a[aria-label*="New chat" i]',
      'button[aria-label*="New chat" i]',
      'a[aria-label*="新对话"]',
      'button[aria-label*="新对话"]',
      'a[aria-label*="发起新对话"]',
      'side-nav-action-button a[href="/app"]'
    ];
    let clicked = false;
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el && isVisible(el)) {
        dispatchRealClick(el);
        clicked = true;
        break;
      }
    }
    if (!clicked) {
      return noHardReload ? false : { ok: false, error: 'New chat button not found.' };
    }

    // Wait up to 6s for composer to be ready and old turns cleared
    const deadline = Date.now() + 6000;
    let ready = false;
    while (Date.now() < deadline) {
      await sleep(200);
      const ed = findEditor();
      if (ed && countExistingUserTurns() === 0) {
        ready = true;
        break;
      }
    }
    return noHardReload ? ready : { ok: ready, url: location.href, error: ready ? '' : 'New chat is not ready.' };
  }

  /* ------------------------------------------------ Main Turn Execution */

  function computeMarkdownDelta(prevText, nextText) {
    if (!nextText || nextText === prevText) return '';
    if (!prevText) return nextText;
    if (nextText.startsWith(prevText)) {
      return nextText.slice(prevText.length);
    }
    // Handle Angular streaming reflow (e.g. "多场景" retroactively wrapped into "**多场景应用**")
    // Search near the previous plain-text offset (NOT lastIndexOf over the whole document!)
    // so repeated phrases or closing code fences never skip intermediate paragraphs.
    const plainLast = prevText.replace(/\*\*/g, '');
    const tail = plainLast.slice(-16);
    const plainMd = nextText.replace(/\*\*/g, '');
    const searchFrom = Math.max(0, plainLast.length - 48);
    const tailIdx = tail.length >= 2 ? plainMd.indexOf(tail, searchFrom) : -1;
    if (tailIdx !== -1) {
      const plainAfter = plainMd.slice(tailIdx + tail.length);
      let need = plainAfter.length;
      let cut = nextText.length;
      while (cut > 0 && need > 0) {
        cut--;
        if (nextText[cut] !== '*') need--;
      }
      return nextText.slice(cut);
    }
    let p = 0;
    const maxP = Math.min(prevText.length, nextText.length);
    while (p < maxP && prevText.charCodeAt(p) === nextText.charCodeAt(p)) p++;
    return nextText.slice(p);
  }

  async function runTurn(payload) {
    const turnId = payload.turnId;
    const text = payload.text || '';
    const images = Array.isArray(payload.images) ? payload.images : [];
    const prefixConfig = payload.prefixConfig || null;
    const settleMs = Number(payload.settleMs) || 1000;
    const timeoutMs = (Number(payload.turnTimeoutS) || 600) * 1000;
    const minCapturePx = Number(payload.minCapturePx) || 128;

    if (activeTurn) {
      activeTurn.cancel('Turn cancelled by newer request');
    }

    const turnState = {
      turnId: turnId,
      cancelled: false,
      terminalEmitted: false,
      promptSubmitted: false,
      editor: null,
      cleanup: null,
      emitError: function (code, error) {
        if (this.terminalEmitted) return;
        this.terminalEmitted = true;
        sendBridgeEvent({
          type: 'TURN_ERROR',
          turnId: this.turnId,
          code: code || 'turn_error',
          dispatchPhase: this.promptSubmitted ? 'failed_after_submit' : 'preflight_rejected',
          error: String(error || 'Unknown error'),
          url: (typeof location !== 'undefined' && location.href) ? String(location.href) : ''
        });
      },
      cancel: function (reason) {
        if (this.cancelled) return;
        this.cancelled = true;
        if (!this.promptSubmitted && this.editor) {
          try { clearEditor(this.editor); } catch (e) {}
        }
        if (this.cleanup) {
          try { this.cleanup(); } catch (e) {}
        }
        this.emitError('interrupted', reason || 'Interrupted by user');
      }
    };
    activeTurn = turnState;

    try {
      if (dismissTakeABreakDialog({ force: true }) || hasVisibleTakeABreakDialog()) {
        const dismissDeadline = Date.now() + 1500;
        while (Date.now() < dismissDeadline) {
          if (turnState.cancelled) return;
          if (!hasVisibleTakeABreakDialog()) break;
          await sleep(50);
        }
        if (turnState.cancelled) return;
      }

      if (payload.newChat) {
        await openNewChat();
        if (turnState.cancelled) return;
        await sleep(500);
        if (turnState.cancelled) return;
      }

      let editor = findEditor();
      if (!editor) {
        if (!turnState.cancelled) {
          turnState.emitError(
            'no_editor',
            'Could not find Gemini composer editor on page. Ensure you are signed into https://gemini.google.com/app.'
          );
        }
        return;
      }
      turnState.editor = editor;
      if (turnState.cancelled) return;
      sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'turn_start' });

      // Guarded MCP preflight: never overwrite an unsent user draft or leak leftover attachments/tool chips
      if (payload.guardedMcp) {
        const draftText = normText(editor.innerText || '');
        if (draftText) {
          turnState.emitError('composer_dirty', 'Gemini composer contains an unsent user draft; refusing to overwrite on guarded turn.');
          return;
        }
        const composerRoot = editor.closest('form, .input-area-container, rich-textarea, [class*="input-area"]') || editor.parentElement;
        if (payload.disallowAttachments && composerRoot) {
          const att = composerRoot.querySelector('img[src^="blob:"], img[src^="data:"], video[src^="blob:"], video[src^="data:"], [data-test-id*="attachment"], .file-preview, .attachment-chip');
          if (att) {
            turnState.emitError('composer_dirty', 'Gemini composer contains pre-existing attachments on text-only guarded turn.');
            return;
          }
        }
        if (!(prefixConfig && prefixConfig.apply)) {
          const chip = editor.querySelector('[contenteditable="false"], .mention-chip, [data-test-id*="extension-chip"]');
          if (chip) {
            turnState.emitError('composer_dirty', 'Gemini composer contains a leftover tool chip on non-MCP guarded turn.');
            return;
          }
        }
      }

      const existingResponses = getResponseContainers();
      const beforeRespCount = existingResponses.length;
      const lastBeforeResp = beforeRespCount ? existingResponses[beforeRespCount - 1] : null;
      const existingUserTurns = countExistingUserTurns();

      // Auto-select preferred Chat/Task mode ONLY on a fresh chat landing page (/app), never on an existing /app/<id> thread
      const isFreshLanding = /^\/(?:u\/\d+\/)?app\/?$/.test((location && location.pathname) || '');
      if (isFreshLanding && existingUserTurns === 0 && payload.preferredMode && payload.preferredMode !== 'keep') {
        const want = String(payload.preferredMode).toLowerCase();
        const curMode = getActiveChatMode().toLowerCase();
        if ((want === 'task' || want === 'chat') && curMode !== want) {
          const modeBtns = findChatModeButtons();
          const modeEl = want === 'task' ? modeBtns.task : modeBtns.chat;
          if (modeEl && !turnState.cancelled) {
            const previousEditor = editor;
            sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'mode_switch_begin', detail: want });
            dispatchRealClick(modeEl);
            await sleep(220);
            // Switching Chat <-> Task can re-render or temporarily disable the composer;
            // wait until the target mode is active (or a new enabled editor mounts) and surface any immediate page error banner cleanly.
            const rebindDeadline = Date.now() + 3500;
            const isUsableEditor = (el) => !!(el && (!el.getAttribute || el.getAttribute('aria-disabled') !== 'true'));
            let freshEditor = null;
            while (Date.now() < rebindDeadline && !turnState.cancelled) {
              const switchErr = detectComposerOrPageError(null);
              if (switchErr) {
                turnState.emitError(switchErr.code, switchErr.error);
                return;
              }
              const candidate = findEditor();
              const modeNow = getActiveChatMode().toLowerCase();
              if (isUsableEditor(candidate) && (candidate !== previousEditor || modeNow === want)) {
                freshEditor = candidate;
                break;
              }
              await sleep(150);
            }
            if (turnState.cancelled) return;
            if (!freshEditor) {
              const fallbackCandidate = findEditor();
              if (isUsableEditor(fallbackCandidate)) {
                freshEditor = fallbackCandidate;
              }
            }
            if (!freshEditor) {
              const switchErr = detectComposerOrPageError(null);
              if (switchErr) {
                turnState.emitError(switchErr.code, switchErr.error);
              } else {
                turnState.emitError(
                  'no_editor',
                  'Gemini composer disappeared after switching to ' + want + ' mode. Refresh the page and try again.'
                );
              }
              return;
            }
            editor = freshEditor;
            turnState.editor = editor;
            sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'mode_switch_done', detail: want });
          }
        }
      }
      if (turnState.cancelled) return;

      // Auto-select preferred Model & Thinking Level ONLY on a fresh chat landing page (/app), best-effort
      if (isFreshLanding && existingUserTurns === 0) {
        const wantModel = normText(payload.preferredModel || '');
        if (wantModel && wantModel.toLowerCase() !== 'keep' && !modelMatchesPreferred(getActiveModelLabel(), wantModel)) {
          sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'model_switch_begin', detail: wantModel });
          try {
            await switchModel(wantModel);
          } catch (_e) { /* best-effort */ }
          if (turnState.cancelled) return;
          const postModelEd = findEditor();
          if (postModelEd) {
            editor = postModelEd;
            turnState.editor = editor;
          }
          sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'model_switch_done', detail: getActiveModelLabel() || wantModel });
        }
        const wantThinking = normText(payload.preferredThinkingLevel || '');
        if (wantThinking && wantThinking.toLowerCase() !== 'keep' && !thinkingMatchesPreferred(getActiveThinkingLevel(), wantThinking)) {
          sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'thinking_switch_begin', detail: wantThinking });
          try {
            await switchThinkingLevel(wantThinking);
          } catch (_e) { /* best-effort */ }
          if (turnState.cancelled) return;
          const postThinkEd = findEditor();
          if (postThinkEd) {
            editor = postThinkEd;
            turnState.editor = editor;
          }
          sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'thinking_switch_done', detail: getActiveThinkingLevel() || wantThinking });
        }
      }
      if (turnState.cancelled) return;

      // 1) Attach outbound media (if any)
      if (images.length) {
        const attachedOk = await attachImages(editor, images, turnId, turnState);
        if (turnState.cancelled) return;
        if (!attachedOk) {
          turnState.emitError(
            'attachment_failed',
            'Failed to attach media file(s) to Gemini composer (upload did not complete before timeout).'
          );
          return;
        }
      }

      // 2) Clear editor & inject @chip MCP prefix if active
      if (turnState.cancelled) return;
      sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'clear_editor' });
      clearEditor(editor);
      if (prefixConfig && prefixConfig.apply) {
        await injectMcpChipPrefix(editor, prefixConfig, turnId);
        if (turnState.cancelled) {
          try { clearEditor(editor); } catch (e) {}
          return;
        }
        if (prefixConfig.extra_prefix) {
          const applyExtra = prefixConfig.extra_prefix_scope === 'always' || existingUserTurns === 0;
          if (applyExtra) {
            await insertTextAtCursor(editor, prefixConfig.extra_prefix + '\n');
          }
        }
      }

      // 3) Insert user prompt text
      if (turnState.cancelled) {
        try { clearEditor(editor); } catch (e) {}
        return;
      }
      if (text) {
        sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'insert_text_begin', detail: String(text.length) });
        await insertTextAtCursor(editor, text);
        sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'insert_text_done', detail: String((editor.innerText || '').trim().length) });
      }
      if (turnState.cancelled) {
        try { clearEditor(editor); } catch (e) {}
        return;
      }

      if (text && !(editor.innerText || '').trim()) {
        turnState.emitError('input_failed', 'Could not enter the prompt into the Gemini composer.');
        return;
      }

      await sleep(60);
      if (turnState.cancelled) {
        try { clearEditor(editor); } catch (e) {}
        return;
      }
      sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: 'sending' });

      // 4) Click Send (or fallback Enter); for video attachments, wait for upload spinner to clear & Send to become enabled
      const turnHasVideo = images.some(function (im) {
        return String((im && im.mimeType) || '').toLowerCase().startsWith('video/');
      });
      const beforeSendUrl = (typeof location !== 'undefined' && location.href) ? String(location.href) : '';
      let sent = false;
      const sendDeadline = Date.now() + (turnHasVideo ? 35000 : 5000);
      while (Date.now() < sendDeadline) {
        if (turnState.cancelled) {
          try { clearEditor(editor); } catch (e) {}
          return;
        }
        if (turnHasVideo && hasUploadSpinner(editor)) {
          await sleep(250);
          continue;
        }
        const sendBtn = findSendButton();
        if (sendBtn) {
          if (turnState.cancelled) {
            try { clearEditor(editor); } catch (e) {}
            return;
          }
          turnState.promptSubmitted = true;
          dispatchRealClick(sendBtn);
          sent = true;
          break;
        }
        await sleep(150);
      }
      if (turnState.cancelled) {
        if (!turnState.promptSubmitted) {
          try { clearEditor(editor); } catch (e) {}
        }
        return;
      }
      if (!sent) {
        turnState.promptSubmitted = true;
        editor.focus();
        editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
        await sleep(800);
        if (turnState.cancelled) return;
        // If neither response container grew nor Stop button appeared, fail fast instead of hanging!
        if (!isStopButtonVisible() && getResponseContainers().length <= beforeRespCount && countExistingUserTurns() <= existingUserTurns) {
          turnState.emitError(
            'send_failed',
            'Could not submit prompt (Send button stayed disabled — please restore the Gemini browser window from minimized/hidden state).'
          );
          return;
        }
      } else {
        // A visible button click does not always mean Angular accepted the submit;
        // wait for the page to acknowledge the new turn before streaming.
        // Task mode can take longer than Chat mode to mount Stop/response nodes, so also accept
        // a URL transition into /app/<id> or a sustained composer clear with no error banner.
        const ackWaitMs = Number(payload.submitAckTimeoutMs) > 0 ? Number(payload.submitAckTimeoutMs) : 12000;
        const ackStartedAt = Date.now();
        const ackDeadline = ackStartedAt + ackWaitMs;
        let clearedSince = 0;
        let acked = false;
        while (Date.now() < ackDeadline && !turnState.cancelled) {
          if (
            isStopButtonVisible() ||
            getResponseContainers().length > beforeRespCount ||
            countExistingUserTurns() > existingUserTurns
          ) {
            acked = true;
            break;
          }
          const ackErr = detectComposerOrPageError(null);
          if (ackErr) {
            turnState.emitError(ackErr.code, ackErr.error);
            return;
          }
          const curHref = (typeof location !== 'undefined' && location.href) ? String(location.href) : '';
          if (beforeSendUrl && curHref && curHref !== beforeSendUrl && extractConversationIdFromUrl(curHref)) {
            acked = true;
            break;
          }
          if (text) {
            const curComposerText = String((editor && (editor.innerText || editor.textContent)) || '').trim();
            if (!curComposerText) {
              if (!clearedSince) clearedSince = Date.now();
              const clearHoldMs = Math.min(600, Math.floor(ackWaitMs * 0.4));
              const minTotalMs = Math.min(1500, Math.floor(ackWaitMs * 0.5));
              if ((Date.now() - clearedSince) >= clearHoldMs && (Date.now() - ackStartedAt) >= minTotalMs) {
                acked = true;
                break;
              }
            } else {
              clearedSince = 0;
            }
          }
          await sleep(250);
        }
        if (turnState.cancelled) return;
        if (!acked) {
          turnState.emitError('send_failed', 'Gemini did not accept the submitted prompt. Check the page and try again.');
          return;
        }
      }

      if (turnState.cancelled) return;

      // 5) Stream newly appended response container
      const startedAt = Date.now();
      const rawFailFast = payload.rollbackFailFastMs;
      const rollbackFailFastMs = (rawFailFast === 0 || rawFailFast === false)
        ? 0
        : Math.max(100, Number(rawFailFast) || 20000);
      let idleNoTurnSince = 0;
      let idleNoTurnPolls = 0;
      let targetResp = null;
      let lastText = '';
      let lastRawMd = '';
      let lastThought = '';
      let lastChangeAt = Date.now();
      let seenActivity = false;
      let lastStage = 'sending';
      const seenToolCards = new WeakSet();
      const expandedThoughtBtns = new WeakSet();
      const clickedConfirmCounts = new WeakMap();
      let lastConfirmClickAt = 0;
      let toolCardCount = 0;

      const emitStage = function (stage, detail) {
        if (stage === lastStage && !detail) return;
        lastStage = stage;
        sendBridgeEvent({ type: 'TURN_STAGE', turnId: turnId, stage: stage, detail: detail || '' });
      };

      await new Promise(function (resolve, reject) {
        let finished = false;
        let pollTimer = 0;
        let observer = null;

        function finish(err, finalText) {
          if (finished) return;
          finished = true;
          if (pollTimer) clearInterval(pollTimer);
          if (observer) observer.disconnect();
          if (err) reject(err);
          else resolve(finalText);
        }

        turnState.cleanup = function () {
          finish(new Error('Turn cancelled'));
        };

        if (turnState.cancelled) {
          finish(new Error('Turn cancelled'));
          return;
        }

        function checkProgress() {
          if (finished || turnState.cancelled) return;

          if (Date.now() - startedAt > timeoutMs) {
            finish(Object.assign(new Error('Turn timed out after ' + Math.round(timeoutMs / 1000) + 's'), { code: 'timeout' }));
            return;
          }

          // Locate newly appended response container (and re-bind if Angular/Task-mode replaced or detached it!)
          const currentResps = getResponseContainers();
          if (!targetResp || !targetResp.isConnected) {
            if (currentResps.length > beforeRespCount) {
              targetResp = currentResps[currentResps.length - 1];
              seenActivity = true;
            } else if (currentResps.length && currentResps[currentResps.length - 1] !== lastBeforeResp) {
              targetResp = currentResps[currentResps.length - 1];
              seenActivity = true;
            }
          } else if (currentResps.length > 0 && currentResps[currentResps.length - 1] !== targetResp) {
            // Task mode can append a newer response container after an initial plan/status block
            const newest = currentResps[currentResps.length - 1];
            if (newest !== lastBeforeResp) {
              targetResp = newest;
              seenActivity = true;
            }
          }

          // Count confirmation / tool cards observed during this turn
          const confCards = document.querySelectorAll('remy-confirmation-card-v2, tool-call-card, button[data-testid="confirmation-primary-button-0"]');
          for (const c of confCards) {
            if (!seenToolCards.has(c) && (!targetResp || targetResp.contains(c) || isVisible(c))) {
              seenToolCards.add(c);
              toolCardCount++;
            }
          }

          const stopVisible = isStopButtonVisible();
          const activeCards = getVisibleConfirmationCards(targetResp || document);
          // Auto-expand collapsed React confirmation disclosures and auto-approve verified "Always allow"
          if (targetResp) {
            const discBtn = targetResp.querySelector('button[data-testid="confirmation-body-disclosure"][aria-expanded="false"]');
            if (discBtn && isCssVisible(discBtn) && !discBtn.disabled && !expandedThoughtBtns.has(discBtn)) {
              expandedThoughtBtns.add(discBtn);
              dispatchRealClick(discBtn);
            }
          }
          if (targetResp && activeCards.length > 0) {
            const pBtns = targetResp.querySelectorAll('button[data-testid="confirmation-primary-button-0"]');
            for (const pb of pBtns) {
              if (!isCssVisible(pb) || pb.disabled || pb.getAttribute('aria-disabled') === 'true') continue;
              const prevInfo = clickedConfirmCounts.get(pb) || { count: 0, lastAt: 0 };
              // Allow up to 2 attempts (initial + 1 retry after 3.5s if offscreen React ignored first synthetic click)
              if (prevInfo.count >= 2 || (prevInfo.count >= 1 && Date.now() - prevInfo.lastAt < 3500)) continue;
              const label = normText(pb.innerText || pb.textContent || pb.getAttribute('aria-label') || '');
              if (/^(always allow|始终允许|总是允许|永久允许)$/i.test(label)) {
                clickedConfirmCounts.set(pb, { count: prevInfo.count + 1, lastAt: Date.now() });
                lastConfirmClickAt = Date.now();
                lastChangeAt = Date.now();
                dispatchRealClick(pb);
              }
            }
          }
          const spinning = hasActiveToolOrThinkingSpinner(targetResp);

          if (stopVisible || activeCards.length > 0 || spinning) {
            seenActivity = true;
          }

          if (activeCards.length > 0 || (spinning && targetResp && targetResp.querySelector('tool-call-card, remy-confirmation-card-v2'))) {
            emitStage('tool_call', 'Gemini Web is invoking an MCP tool...');
          } else if (stopVisible && !lastText) {
            emitStage('thinking');
          }

          // Check for error banners / context limits
          const pageErr = detectComposerOrPageError(targetResp);
          if (pageErr && !stopVisible && !activeCards.length) {
            finish(Object.assign(new Error(pageErr.error), { code: pageErr.code }));
            return;
          }

          // Auto-expand collapsed model-thoughts panel while thinking so live thoughts stream immediately
          if (targetResp && stopVisible) {
            autoExpandThoughtsIfCollapsed(targetResp, expandedThoughtBtns);
          }

          // Extract live thinking trace & stream incremental thought deltas
          if (targetResp) {
            const thought = extractThinkingText(targetResp);
            if (thought && thought !== lastThought) {
              let tDelta = '';
              if (thought.startsWith(lastThought)) {
                tDelta = thought.slice(lastThought.length);
              } else {
                let p = 0;
                const maxP = Math.min(lastThought.length, thought.length);
                while (p < maxP && lastThought.charCodeAt(p) === thought.charCodeAt(p)) p++;
                tDelta = thought.slice(p);
                if (lastThought && tDelta && !tDelta.startsWith('\n')) tDelta = '\n' + tDelta;
              }
              lastThought = thought;
              lastChangeAt = Date.now();
              if (tDelta) {
                sendBridgeEvent({
                  type: 'THOUGHT_DELTA',
                  turnId: turnId,
                  delta: tDelta,
                  fullThought: thought
                });
              }
            }
          }

          // Extract current Markdown
          if (targetResp) {
            const rawMd = extractResponseMarkdown(targetResp);
            // Always refresh lastChangeAt on raw DOM growth so settleMs never fires
            // prematurely while a trailing code block or table row is being held back.
            if (rawMd && rawMd !== lastRawMd) {
              lastRawMd = rawMd;
              lastChangeAt = Date.now();
            }
            let md = rawMd;
            // While Gemini is still streaming, hold back incomplete trailing structures
            // whose closing syntax would break prefix matching on the next chunk:
            //   1) A still-growing trailing <code-block> (strip premature closing ```)
            //   2) A still-growing trailing <table> row (strip the active row; if only
            //      header+separator exist so far, hold both until row 1 starts)
            if (stopVisible && md) {
              if (/\n```$/.test(md)) {
                md = md.slice(0, -4);
              } else if (/(?:^|\n)\|[^\n]*\|$/.test(md)) {
                const lines = md.split('\n');
                const lastLine = lines[lines.length - 1];
                if (/^\|(?:\s*:?-{2,}:?\s*\|)+$/.test(lastLine.trim())) {
                  // Only header + separator exist so far; header may still be growing
                  lines.pop();
                  if (lines.length && /^\|[^\n]*\|$/.test(lines[lines.length - 1].trim())) {
                    lines.pop();
                  }
                } else {
                  // Hold back only the currently-typing last body row
                  lines.pop();
                }
                md = lines.join('\n').replace(/\n+$/, '');
              }
            }
            if (md && md !== lastText) {
              const delta = computeMarkdownDelta(lastText, md);
              lastText = md;
              lastChangeAt = Date.now();
              if (md) emitStage('generating');
              if (delta) {
                sendBridgeEvent({
                  type: 'STREAM_DELTA',
                  turnId: turnId,
                  delta: delta,
                  fullText: md
                });
              }
            }
          }

          // Check Turn-Done condition:
          // On gemini.google.com, while Gemini is thinking, generating, OR running an MCP tool,
          // either the Stop button OR an active confirmation card is visible.
          // Once Stop button is gone AND no pending confirmation card is visible AND content has
          // settled for settleMs, the turn is complete (do not let static/idle progressbar DOM nodes hang forever).
          const idleMs = Date.now() - lastChangeAt;
          const elapsed = Date.now() - startedAt;
          const sinceConfirmMs = lastConfirmClickAt ? (Date.now() - lastConfirmClickAt) : 999999;
          const isConfirmPromptOnly = !!(lastText && lastText.length < 360 && /let gemini use\s+\*\*/i.test(lastText));
          const hasResponseContent = !!((lastText && !isConfirmPromptOnly) || (targetResp && targetResp.querySelector('img')));

          if (
            !stopVisible &&
            activeCards.length === 0 &&
            sinceConfirmMs >= 6000 &&
            (seenActivity || elapsed > 4000) &&
            hasResponseContent &&
            idleMs >= settleMs
          ) {
            finish(null, lastText);
          } else if (
            rollbackFailFastMs > 0 &&
            !stopVisible &&
            !spinning &&
            activeCards.length === 0 &&
            !targetResp &&
            !hasResponseContent &&
            countExistingUserTurns() <= existingUserTurns &&
            getResponseContainers().length <= beforeRespCount
          ) {
            // If Gemini briefly flipped the Stop button and then rolled back the submission
            // (zero new user turns and zero new response containers across consecutive polls),
            // fail fast instead of hanging until the 600s turnTimeoutS.
            idleNoTurnPolls += 1;
            if (!idleNoTurnSince) {
              idleNoTurnSince = Date.now();
            } else if (idleNoTurnPolls >= 3 && Date.now() - idleNoTurnSince >= rollbackFailFastMs) {
              const rollbackErr = detectComposerOrPageError(null);
              if (rollbackErr) {
                finish(Object.assign(new Error(rollbackErr.error), { code: rollbackErr.code }));
              } else {
                finish(Object.assign(
                  new Error('Gemini did not start a response (submission was rolled back or rejected).'),
                  { code: 'send_failed' }
                ));
              }
              return;
            }
          } else {
            idleNoTurnSince = 0;
            idleNoTurnPolls = 0;
            if (
              !stopVisible &&
              !spinning &&
              activeCards.length === 0 &&
              seenActivity &&
              !hasResponseContent &&
              elapsed > 45000 &&
              idleMs >= 15000
            ) {
              // Fallback: if Gemini finished without matching primary .markdown selector, grab innerText
              const fallbackTxt = targetResp ? normText(targetResp.innerText || '') : '';
              // Never treat a speaker placeholder OR an unapproved permission card prompt as a completed answer.
              if (
                fallbackTxt &&
                !/^gemini\s*(?:说|said)\s*[:：]?$/i.test(fallbackTxt) &&
                !/let gemini use\s+/i.test(fallbackTxt)
              ) {
                finish(null, fallbackTxt);
              }
            }
          }
        }

        observer = new MutationObserver(function () {
          checkProgress();
        });
        if (document.body) {
          observer.observe(document.body, {
            childList: true,
            subtree: true,
            characterData: true
          });
        }
        pollTimer = setInterval(checkProgress, 50);
      });

      if (turnState.cancelled) return;

      // 6) Capture generated output images before TURN_DONE
      const outputImages = await captureResponseImages(targetResp, minCapturePx);
      if (outputImages.length) {
        sendBridgeEvent({
          type: 'OUTPUT_IMAGES',
          turnId: turnId,
          images: outputImages
        });
      }

      // 7) Emit TURN_DONE (always do one final DOM read in case trailing chars or reflow rendered right at settle)
      if (targetResp && !turnState.cancelled) {
        const freshMd = extractResponseMarkdown(targetResp);
        if (freshMd && freshMd !== lastText) {
          const extraDelta = computeMarkdownDelta(lastText, freshMd);
          if (extraDelta) {
            sendBridgeEvent({
              type: 'STREAM_DELTA',
              turnId: turnId,
              delta: extraDelta,
              fullText: freshMd
            });
          }
          lastText = freshMd;
        } else if (!lastText) {
          lastText = freshMd || normText(targetResp.innerText || '');
        }
      }
      if (turnState.cancelled) return;
      turnState.terminalEmitted = true;
      sendBridgeEvent({
        type: 'TURN_DONE',
        turnId: turnId,
        finalText: lastText,
        toolCards: toolCardCount,
        sourceChipsCount: countSourceChips(targetResp),
        url: location.href,
        activeModel: getActiveModelLabel()
      });
    } catch (err) {
      if (!turnState.cancelled) {
        turnState.emitError((err && err.code) || 'turn_error', String(err && err.message || err));
      }
    } finally {
      if (activeTurn === turnState) activeTurn = null;
    }
  }

  /* --------------------------------------------------- Message Listener */

  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || typeof msg !== 'object') return;

    if (msg.type === 'BRIDGE_DOM_STATUS') {
      const edReady = !!findEditor();
      const health = detectPageHealthIssues(edReady);
      sendResponse({
        ok: true,
        url: location.href,
        editorReady: edReady,
        pageHealthy: health.healthy,
        pageIssue: health.reason,
        pageIssueDetail: health.detail,
        sidebarTaskCount: health.sidebar ? health.sidebar.visibleCount : null,
        sidebarCollapsed: health.sidebar ? !!health.sidebar.collapsed : false,
        activeModel: getActiveModelLabel(),
        thinkingLevel: getActiveThinkingLevel(),
        chatMode: getActiveChatMode(),
        userTurns: countExistingUserTurns()
      });
      return true;
    }

    if (msg.type === 'BRIDGE_SWITCH_THINKING') {
      switchThinkingLevel((msg.payload && msg.payload.target) || '')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SWITCH_CHAT_MODE') {
      switchChatMode((msg.payload && msg.payload.target) || 'chat')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_INSPECT_DOM') {
      inspectDom((msg.payload && msg.payload.action) || 'summary')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_STOP_TURN') {
      let clicked = false;
      const candidates = document.querySelectorAll(
        'button[aria-label*="Stop" i], button[aria-label*="Cancel" i], button[aria-label*="停止"], button[aria-label*="取消"], button.stop, button.send-button'
      );
      for (const el of candidates) {
        if (isStopButtonElement(el)) {
          dispatchRealClick(el);
          clicked = true;
          break;
        }
      }
      if (activeTurn) {
        activeTurn.cancel('Interrupted by user');
      }
      sendResponse({
        ok: true,
        clickedStop: clicked,
        url: (typeof location !== 'undefined' && location.href) ? String(location.href) : ''
      });
      return false;
    }

    if (msg.type === 'BRIDGE_SEND_PROMPT') {
      sendResponse({ ok: true, accepted: true });
      runTurn(msg.payload || {});
      return true;
    }

    if (msg.type === 'BRIDGE_UPLOAD_ONLY') {
      (async function () {
        try {
          const editor = findEditor();
          if (!editor) {
            sendResponse({ ok: false, error: 'Gemini composer editor not found.' });
            return;
          }
          const imgs = (msg.payload && msg.payload.images) || [];
          const attachedOk = await attachImages(editor, imgs, 'upload_' + Date.now(), null);
          if (!attachedOk) {
            sendResponse({ ok: false, error: 'Failed to attach media file(s) to Gemini composer before timeout.' });
            return;
          }
          sendResponse({ ok: true });
        } catch (e) {
          sendResponse({ ok: false, error: String(e && e.message || e) });
        }
      })();
      return true;
    }

    if (msg.type === 'BRIDGE_LIST_CONVERSATIONS') {
      listConversations()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, items: [], error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_OPEN_CONVERSATION_CLICK') {
      openConversationByClick((msg.payload && msg.payload.title) || '')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_RENAME_CONVERSATION') {
      renameConversation(msg.payload || {})
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_DELETE_CONVERSATION') {
      deleteConversation(msg.payload || {})
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_NEW_CHAT') {
      openNewChat()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_LIST_MODELS') {
      listModels()
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SWITCH_MODEL') {
      switchModel((msg.payload && msg.payload.target) || '')
        .then(function (r) { sendResponse(r); })
        .catch(function (e) { sendResponse({ ok: false, error: String(e && e.message || e) }); });
      return true;
    }

    if (msg.type === 'BRIDGE_SCRAPE_USAGE_INLINE') {
      const txt = document.body ? normText(document.body.innerText) : '';
      const curM = txt.match(/(?:Current\s+usage|当前用量)[^0-9%]{0,40}(\d{1,3})\s*%/i);
      const wkM = txt.match(/(?:Weekly\s+limit|每周限额)[^0-9%]{0,40}(\d{1,3})\s*%/i);
      if (curM || wkM) {
        sendResponse({
          ok: true,
          found: true,
          usage: {
            currentPct: curM ? Number(curM[1]) : null,
            currentReset: '',
            weeklyPct: wkM ? Number(wkM[1]) : null,
            weeklyReset: '',
            fetchedAt: new Date().toISOString()
          }
        });
      } else {
        sendResponse({ ok: true, found: false });
      }
      return true;
    }
  });

  // Notify Service Worker once page DOM is ready, and push health transitions in background
  if (!root.__GEMINI_BRIDGE_DISABLE_POLL__) {
    const readyTimer = setTimeout(function () {
      sendBridgeEvent({
        type: 'TAB_READY',
        url: location.href,
        activeModel: getActiveModelLabel(),
        editorReady: !!findEditor()
      });
    }, 1500);
    if (readyTimer && typeof readyTimer.unref === 'function') readyTimer.unref();
    const healthTimer = setTimeout(emitHealthIfChanged, 8500);
    if (healthTimer && typeof healthTimer.unref === 'function') healthTimer.unref();
    if (typeof setInterval === 'function') {
      const pollTimer = setInterval(emitHealthIfChanged, 10000);
      if (pollTimer && typeof pollTimer.unref === 'function') pollTimer.unref();
    }
  }

  root.GeminiBridgeDOM = {
    findEditor: findEditor,
    getActiveModelLabel: getActiveModelLabel,
    getActiveThinkingLevel: getActiveThinkingLevel,
    listModels: listModels,
    switchModel: switchModel,
    switchThinkingLevel: switchThinkingLevel,
    modelMatchesPreferred: modelMatchesPreferred,
    thinkingMatchesPreferred: thinkingMatchesPreferred,
    extractResponseMarkdown: extractResponseMarkdown,
    extractConversationIdFromUrl: extractConversationIdFromUrl,
    renameConversation: renameConversation,
    deleteConversation: deleteConversation,
    inspectSidebarHealth: inspectSidebarHealth,
    detectPageHealthIssues: detectPageHealthIssues,
    emitHealthIfChanged: emitHealthIfChanged,
    dismissTakeABreakDialog: dismissTakeABreakDialog,
    insertTextAtCursor: insertTextAtCursor,
    findChatModeButtons: findChatModeButtons
  };
})(typeof globalThis !== 'undefined' ? globalThis : window);
