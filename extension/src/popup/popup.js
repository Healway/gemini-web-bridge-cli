/*
 * Always Allow Auto-Confirm — Popup logic
 */
(function () {
  'use strict';

  const Config = globalThis.AAConfig;
  const I18n = globalThis.GWBI18n;
  const t = function (key, vars) { return I18n.t(key, vars); };

  const $ = function (id) { return document.getElementById(id); };
  const el = {
    dot: $('dot'),
    enabled: $('enabled'),
    langSelect: $('langSelect'),
    pageState: $('pageState'),
    ruleName: $('ruleName'),
    pageClicks: $('pageClicks'),
    dryRun: $('dryRun'),
    debug: $('debug'),
    scanNow: $('scanNow'),
    openOptions: $('openOptions'),
    statsLine: $('statsLine'),
    hint: $('hint')
  };

  let currentTab = null;
  let config = null;
  let hintTimer = 0;

  function flashHint(text, ms) {
    if (hintTimer) clearTimeout(hintTimer);
    if (text) {
      el.hint.textContent = text;
      el.hint.classList.add('active');
      hintTimer = setTimeout(function () {
        el.hint.textContent = el.hint.dataset.default || '';
        el.hint.classList.remove('active');
      }, ms || 2600);
    } else {
      el.hint.textContent = el.hint.dataset.default || '';
      el.hint.classList.remove('active');
    }
  }

  function isAllowedTab(tab) {
    return !!(tab && tab.id && tab.url && Config.isHttpUrl(tab.url));
  }

  function paintStatus(status, injected, inScope) {
    const enabled = !!(config && config.enabled);
    const active = enabled && !!status && status.active;
    const isDry = active && !!(config && config.dryRun);

    el.dot.classList.toggle('on', active && !isDry);
    el.dot.classList.toggle('dry', isDry);
    el.scanNow.disabled = !inScope;

    if (!enabled) {
      el.pageState.textContent = t('popup.stateDisabled');
      el.ruleName.textContent = t('popup.ruleDisabledHint');
      return;
    }
    if (!inScope) {
      el.pageState.textContent = t('popup.stateUnauthorized');
      el.ruleName.textContent = t('popup.ruleUnauthorizedHint');
      el.pageClicks.textContent = '0';
      return;
    }
    if (!injected) {
      el.pageState.textContent = t('popup.stateNotInjected');
      el.ruleName.textContent = t('popup.ruleNotInjectedHint');
      return;
    }
    if (status && status.matched) {
      el.pageState.textContent = isDry
        ? t('popup.stateDryRunMonitoring')
        : (status.active ? t('popup.stateMonitoring') : t('popup.statePaused'));
      el.ruleName.textContent = status.ruleName || status.ruleId || '—';
      el.pageClicks.textContent = String((status.stats && status.stats.clicks) || 0);
    } else {
      el.pageState.textContent = t('popup.stateNoMatch');
      el.ruleName.textContent = t('popup.ruleNoMatchHint');
    }
  }

  async function ensureInjected(tab) {
    if (!isAllowedTab(tab)) return null;
    try {
      return await chrome.tabs.sendMessage(tab.id, { type: 'AA_PING' });
    } catch (e) {
      try {
        await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          files: [
            'src/shared/config.js',
            'src/content/core.js',
            'src/content/engine.js',
            'src/content/boot.js'
          ]
        });
        await new Promise(function (r) { setTimeout(r, 120); });
        return await chrome.tabs.sendMessage(tab.id, { type: 'AA_PING' });
      } catch (err) {
        return null;
      }
    }
  }

  async function refresh() {
    config = await Config.load();
    el.enabled.checked = !!config.enabled;
    el.dryRun.checked = !!config.dryRun;
    el.debug.checked = !!config.debug;

    const stats = await Config.loadStats();
    const todayClicks = stats.day === Config.localDayKey() ? (stats.todayClicks || 0) : 0;
    el.statsLine.textContent = t('popup.statsLine', {
      today: todayClicks,
      total: stats.totalClicks || 0
    });

    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    currentTab = tabs && tabs[0] ? tabs[0] : null;
    if (!isAllowedTab(currentTab)) {
      paintStatus(null, false, false);
      return;
    }

    const status = await ensureInjected(currentTab);
    paintStatus(status && status.status, !!status, true);
    if (status && status.status && status.status.lastEvent) {
      const ev = status.status.lastEvent;
      if (ev.kind === 'click') {
        flashHint(t('popup.hintClicked', { text: (ev.detail && ev.detail.text) ? ev.detail.text : '' }), 3000);
      }
    }
  }

  async function patch(patchObj) {
    const cfg = await Config.load();
    Object.assign(cfg, patchObj);
    await Config.save(cfg);
    config = cfg;
    if (!cfg.enabled) {
      paintStatus(null, false, isAllowedTab(currentTab));
    }
    setTimeout(refresh, 80);
  }

  if (el.langSelect) {
    el.langSelect.addEventListener('change', async function () {
      await I18n.saveLanguage(el.langSelect.value);
      I18n.applyI18n();
      refresh();
    });
  }

  el.enabled.addEventListener('change', function () {
    patch({ enabled: el.enabled.checked });
  });

  el.dryRun.addEventListener('change', function () {
    patch({ dryRun: el.dryRun.checked }).then(function () {
      flashHint(t(el.dryRun.checked ? 'popup.hintDryRunOn' : 'popup.hintDryRunOff'));
    });
  });

  el.debug.addEventListener('change', function () {
    patch({ debug: el.debug.checked });
  });

  el.scanNow.addEventListener('click', async function () {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    currentTab = tabs && tabs[0] ? tabs[0] : currentTab;
    if (!isAllowedTab(currentTab)) {
      flashHint(t('popup.hintUnauthorized'));
      return;
    }
    try {
      const ready = await ensureInjected(currentTab);
      if (!ready) {
        flashHint(t('popup.hintCannotScan'));
        return;
      }
      const res = await chrome.tabs.sendMessage(currentTab.id, { type: 'AA_SCAN_NOW' });
      const clicks = (res && res.status && res.status.stats.clicks) || 0;
      flashHint(t('popup.hintScanned', { clicks: clicks }));
      setTimeout(refresh, 300);
    } catch (e) {
      flashHint(t('popup.hintCannotScan'));
    }
  });

  el.openOptions.addEventListener('click', function () {
    chrome.runtime.openOptionsPage();
    window.close();
  });

  (async function init() {
    const lang = await I18n.loadLanguage();
    if (el.langSelect) el.langSelect.value = lang;
    I18n.applyI18n();
    refresh();
  })();
})();
