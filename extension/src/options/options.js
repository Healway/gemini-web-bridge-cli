/*
 * Always Allow Auto-Confirm — Options page logic
 * Config model is the UI: all controls read/write state.draft directly and persist on save.
 */
(function () {
  'use strict';

  const Config = globalThis.AAConfig;
  const Core = globalThis.AACore;
  const I18n = globalThis.GWBI18n;
  const t = function (key, vars) { return I18n.t(key, vars); };

  const state = {
    draft: null,
    dirty: false,
    selectedTabId: null,
    selfTabId: null,
    activePane: 'rules',
    openRuleIds: new Set()
  };

  const $ = function (id) { return document.getElementById(id); };

  /* ------------------------------------------------------------ DOM 助手 */

  function make(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }

  function field(labelText, control, hint) {
    const row = make('div', 'field');
    const label = make('label', null, labelText);
    const box = make('div');
    box.appendChild(control);
    if (hint) box.appendChild(make('span', 'hint', hint));
    row.appendChild(label);
    row.appendChild(box);
    return row;
  }

  function textInput(getter, setter, placeholder) {
    const input = document.createElement('input');
    input.type = 'text';
    input.value = getter() == null ? '' : getter();
    input.placeholder = placeholder || '';
    input.addEventListener('input', function () {
      setter(input.value);
      markDirty();
    });
    return input;
  }

  function numberInput(getter, setter, min, max) {
    const input = document.createElement('input');
    input.type = 'number';
    input.value = getter() == null ? '' : getter();
    if (min != null) input.min = String(min);
    if (max != null) input.max = String(max);
    input.addEventListener('input', function () {
      const v = Number(input.value);
      setter(isNaN(v) ? 0 : v);
      markDirty();
    });
    return input;
  }

  function listInput(getter, setter, rows) {
    const ta = document.createElement('textarea');
    ta.rows = rows || 3;
    ta.value = (getter() || []).join('\n');
    ta.addEventListener('input', function () {
      setter(ta.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean));
      markDirty();
    });
    return ta;
  }

  function switchControl(getter, setter, small) {
    const wrap = make('label', small ? 'switch sm' : 'switch');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !!getter();
    cb.addEventListener('change', function () {
      setter(cb.checked);
      markDirty();
    });
    wrap.appendChild(cb);
    wrap.appendChild(make('span', 'slider'));
    return { wrap: wrap, input: cb };
  }

  function settingToggleRow(title, desc, getter, setter) {
    const row = make('div', 'setting-row');
    const copy = make('div', 'setting-copy');
    copy.appendChild(make('span', 'setting-title', title));
    if (desc) copy.appendChild(make('span', 'setting-desc', desc));
    const sw = switchControl(getter, setter, false);
    row.appendChild(copy);
    row.appendChild(sw.wrap);
    return row;
  }

  function selectInput(options, getter, setter) {
    const sel = document.createElement('select');
    options.forEach(function (opt) {
      const o = document.createElement('option');
      o.value = opt[0];
      o.textContent = opt[1];
      sel.appendChild(o);
    });
    sel.value = getter();
    sel.addEventListener('change', function () {
      setter(sel.value);
      markDirty();
    });
    return sel;
  }

  /* --------------------------------------------------------------- 导航 / 状态 */

  function switchPane(paneId) {
    state.activePane = paneId;
    document.querySelectorAll('#sideNav .nav-item').forEach(function (btn) {
      btn.classList.toggle('active', btn.dataset.pane === paneId);
    });
    document.querySelectorAll('.pane').forEach(function (pane) {
      pane.classList.toggle('active', pane.id === 'pane-' + paneId);
    });
  }

  function markDirty() {
    state.dirty = true;
    const d = $('dirty');
    d.textContent = t('options.dirtyUnsaved');
    d.classList.add('on');
  }

  function markClean() {
    state.dirty = false;
    const d = $('dirty');
    d.textContent = t('options.dirtySynced');
    d.classList.remove('on');
  }

  let toastTimer = 0;
  function toast(text, ms) {
    const el = $('toast');
    el.textContent = text;
    el.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, ms || 2600);
  }

  function notifyBackground(payload) {
    try {
      const p = chrome.runtime.sendMessage(payload);
      if (p && typeof p.catch === 'function') p.catch(function () {});
    } catch (e) { /* 后台未唤醒时忽略 */ }
  }

  function showLog(obj, openDiagPane) {
    const wrap = $('consoleWrap');
    const el = $('log');
    if (wrap) wrap.hidden = false;
    el.textContent = typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2);
    if (openDiagPane) switchPane('diagnostics');
  }

  /* --------------------------------------------------------- 目标标签页 */

  async function listTargetTabs() {
    const tabs = await chrome.tabs.query({});
    return (tabs || [])
      .filter(function (tab) {
        return tab && tab.id && tab.id !== state.selfTabId && tab.url && Config.isHttpUrl(tab.url);
      })
      .sort(function (a, b) {
        const at = a.lastAccessed || 0;
        const bt = b.lastAccessed || 0;
        if (at !== bt) return bt - at;
        return (b.active ? 1 : 0) - (a.active ? 1 : 0);
      });
  }

  function formatTabOption(tab) {
    const title = (tab.title || t('options.tabDefaultTitle')).trim().slice(0, 32);
    const shortUrl = String(tab.url || '').replace(/^https?:\/\//i, '').slice(0, 42);
    return title + ' — ' + shortUrl;
  }

  async function refreshTargetTabs() {
    const sel = $('targetTab');
    if (!sel) return [];
    const tabs = await listTargetTabs();
    const prev = state.selectedTabId;

    sel.innerHTML = '';
    const autoOpt = document.createElement('option');
    autoOpt.value = '';
    autoOpt.textContent = tabs.length
      ? t('options.tabAutoSelect', { count: tabs.length })
      : t('options.tabNoneFound');
    sel.appendChild(autoOpt);

    let prevStillExists = false;
    tabs.forEach(function (tab) {
      const o = document.createElement('option');
      o.value = String(tab.id);
      o.textContent = formatTabOption(tab);
      sel.appendChild(o);
      if (prev && tab.id === prev) prevStillExists = true;
    });

    if (prevStillExists) {
      sel.value = String(prev);
    } else {
      state.selectedTabId = null;
      sel.value = '';
    }
    return tabs;
  }

  async function getTargetTab(rule) {
    const tabs = await listTargetTabs();
    if (!tabs.length) return null;

    if (state.selectedTabId) {
      const chosen = tabs.find(function (t) { return t.id === state.selectedTabId; });
      if (chosen) return chosen;
    }

    if (rule && rule.urlPatterns && rule.urlPatterns.length && Core) {
      const matched = tabs.find(function (t) { return Core.matchesUrl(t.url, rule.urlPatterns); });
      if (matched) return matched;
    }

    return tabs[0];
  }

  /* --------------------------------------------------------- 全局快捷开关 */

  function renderGlobal() {
    const box = $('globalBox');
    box.innerHTML = '';
    const d = state.draft;

    const items = [
      [t('options.quickEnable'), function () { return d.enabled; }, function (v) { d.enabled = v; }],
      [t('options.quickDryRun'), function () { return d.dryRun; }, function (v) { d.dryRun = v; }],
      [t('options.quickDebug'), function () { return d.debug; }, function (v) { d.debug = v; }]
    ];

    items.forEach(function (item) {
      const row = make('label', 'quick-row');
      row.appendChild(make('span', null, item[0]));
      const sw = switchControl(item[1], item[2], true);
      row.appendChild(sw.wrap);
      box.appendChild(row);
    });
  }

  /* --------------------------------------------------------- 时序与限流 */

  const TIMING_GROUPS = [
    {
      titleKey: 'options.timingGroupScan',
      specs: [
        ['initialDelayMs', 'options.timing.initialDelayMs.label', 'options.unitMs', 0, 60000, 'options.timing.initialDelayMs.hint'],
        ['mutationDebounceMs', 'options.timing.mutationDebounceMs.label', 'options.unitMs', 0, 5000, 'options.timing.mutationDebounceMs.hint'],
        ['minScanIntervalMs', 'options.timing.minScanIntervalMs.label', 'options.unitMs', 0, 5000, 'options.timing.minScanIntervalMs.hint'],
        ['fastPollWindowMs', 'options.timing.fastPollWindowMs.label', 'options.unitMs', 0, 300000, 'options.timing.fastPollWindowMs.hint'],
        ['fastPollMs', 'options.timing.fastPollMs.label', 'options.unitMs', 50, 10000, 'options.timing.fastPollMs.hint'],
        ['idlePollMs', 'options.timing.idlePollMs.label', 'options.unitMs', 200, 30000, 'options.timing.idlePollMs.hint']
      ]
    },
    {
      titleKey: 'options.timingGroupVerify',
      specs: [
        ['verifyAfterClickMs', 'options.timing.verifyAfterClickMs.label', 'options.unitMs', 100, 10000, 'options.timing.verifyAfterClickMs.hint'],
        ['retryBackoffMs', 'options.timing.retryBackoffMs.label', 'options.unitMs', 0, 10000, 'options.timing.retryBackoffMs.hint'],
        ['maxAttempts', 'options.timing.maxAttempts.label', 'options.unitCount', 1, 5, 'options.timing.maxAttempts.hint']
      ]
    },
    {
      titleKey: 'options.timingGroupRate',
      specs: [
        ['maxClicksPerCard', 'options.timing.maxClicksPerCard.label', 'options.unitCount', 1, 100, 'options.timing.maxClicksPerCard.hint'],
        ['cardWindowMs', 'options.timing.cardWindowMs.label', 'options.unitMs', 1000, 600000, 'options.timing.cardWindowMs.hint'],
        ['minIntervalMs', 'options.timing.minIntervalMs.label', 'options.unitMs', 0, 60000, 'options.timing.minIntervalMs.hint'],
        ['maxClicksPerMinute', 'options.timing.maxClicksPerMinute.label', 'options.unitCount', 1, 300, 'options.timing.maxClicksPerMinute.hint']
      ]
    }
  ];

  function renderTiming() {
    const box = $('timingBox');
    box.innerHTML = '';
    const timing = state.draft.timing;

    TIMING_GROUPS.forEach(function (group) {
      const panel = make('div', 'panel');
      panel.appendChild(make('div', 'panel-title-bar', t(group.titleKey)));
      const body = make('div', 'panel-body');
      const grid = make('div', 'timing-grid');

      group.specs.forEach(function (spec) {
        const key = spec[0];
        const item = make('div', 'timing-item');
        item.appendChild(make('label', null, t(spec[1])));

        const numWrap = make('div', 'num-wrap');
        numWrap.appendChild(numberInput(function () { return timing[key]; }, function (v) { timing[key] = v; }, spec[3], spec[4]));
        numWrap.appendChild(make('span', 'num-unit', t(spec[2])));
        item.appendChild(numWrap);
        item.appendChild(make('span', 'hint', t(spec[5])));
        grid.appendChild(item);
      });

      body.appendChild(grid);
      panel.appendChild(body);
      box.appendChild(panel);
    });
  }

  /* ------------------------------------------------------------ 安全策略 */

  function renderSafety() {
    const box = $('safetyBox');
    box.innerHTML = '';
    const s = state.draft.safety;

    const togglesPanel = make('div', 'panel');
    togglesPanel.appendChild(make('div', 'panel-title-bar', t('options.safetyGroupBehavior')));
    const list = make('div', 'setting-list');
    list.appendChild(settingToggleRow(t('options.safety.requireContainer.title'), t('options.safety.requireContainer.desc'),
      function () { return s.requireContainer; }, function (v) { s.requireContainer = v; }));
    list.appendChild(settingToggleRow(t('options.safety.autoExpand.title'), t('options.safety.autoExpand.desc'),
      function () { return s.autoExpand !== false; }, function (v) { s.autoExpand = v; }));
    list.appendChild(settingToggleRow(t('options.safety.skipIfUserHovering.title'), t('options.safety.skipIfUserHovering.desc'),
      function () { return s.skipIfUserHovering; }, function (v) { s.skipIfUserHovering = v; }));
    list.appendChild(settingToggleRow(t('options.safety.backgroundClick.title'), t('options.safety.backgroundClick.desc'),
      function () { return !s.onlyWhenVisible; }, function (v) { s.onlyWhenVisible = !v; }));
    list.appendChild(settingToggleRow(t('options.safety.keepPageAwake.title'), t('options.safety.keepPageAwake.desc'),
      function () { return s.keepPageAwake !== false; }, function (v) { s.keepPageAwake = v; }));
    list.appendChild(settingToggleRow(t('options.safety.debugHighlight.title'), t('options.safety.debugHighlight.desc'),
      function () { return s.debugHighlight !== false; }, function (v) { s.debugHighlight = v; }));
    togglesPanel.appendChild(list);
    box.appendChild(togglesPanel);

    const rulesPanel = make('div', 'panel');
    rulesPanel.appendChild(make('div', 'panel-title-bar', t('options.safetyGroupStructure')));
    const body = make('div', 'panel-body');

    const hoverWrap = make('div', 'num-wrap');
    hoverWrap.appendChild(numberInput(function () { return s.hoverWindowMs; }, function (v) { s.hoverWindowMs = v; }, 0, 10000));
    hoverWrap.appendChild(make('span', 'num-unit', t('options.unitMs')));
    body.appendChild(field(t('options.safety.hoverWindowMs.label'), hoverWrap, t('options.safety.hoverWindowMs.hint')));

    const minBtnWrap = make('div', 'num-wrap');
    minBtnWrap.appendChild(numberInput(function () { return s.minCardButtons; }, function (v) { s.minCardButtons = v; }, 1, 10));
    minBtnWrap.appendChild(make('span', 'num-unit', t('options.unitButtons')));
    body.appendChild(field(t('options.safety.minCardButtons.label'), minBtnWrap, t('options.safety.minCardButtons.hint')));

    body.appendChild(field(t('options.safety.denyKeywords.label'), listInput(function () { return s.denyKeywords; }, function (v) { s.denyKeywords = v; }, 5),
      t('options.safety.denyKeywords.hint')));
    body.appendChild(field(t('options.safety.cardTextIncludes.label'), listInput(function () { return s.cardTextIncludes; }, function (v) { s.cardTextIncludes = v; }, 4),
      t('options.safety.cardTextIncludes.hint')));
    body.appendChild(field(t('options.safety.cardTextIncludesMode.label'), selectInput(
      [['any', t('options.safety.modeAny')], ['all', t('options.safety.modeAll')]],
      function () { return s.cardTextIncludesMode || 'any'; },
      function (v) { s.cardTextIncludesMode = v; }
    )));

    rulesPanel.appendChild(body);
    box.appendChild(rulesPanel);
  }

  /* --------------------------------------------------------------- 规则 */

  function renderRules() {
    const box = $('rulesBox');
    box.innerHTML = '';
    state.draft.rules.forEach(function (rule, idx) {
      box.appendChild(ruleCard(rule, idx));
    });
  }

  function ruleCard(rule, idx) {
    const details = make('details', 'rule');
    if (state.openRuleIds.has(rule.id)) details.open = true;
    details.addEventListener('toggle', function () {
      if (details.open) state.openRuleIds.add(rule.id);
      else state.openRuleIds.delete(rule.id);
    });

    const summary = make('summary');
    const sw = switchControl(
      function () { return rule.enabled !== false; },
      function (checked) {
        rule.enabled = checked;
        badge.className = 'badge ' + (checked ? 'on' : 'off');
        badge.textContent = t(checked ? 'options.rule.enabled' : 'options.rule.disabled');
      },
      true
    );
    sw.wrap.addEventListener('click', function (e) { e.stopPropagation(); });

    const nameSpan = make('span', 'rname', rule.name || t('options.rule.unnamed'));
    const badge = make('span', 'badge ' + (rule.enabled !== false ? 'on' : 'off'), t(rule.enabled !== false ? 'options.rule.enabled' : 'options.rule.disabled'));
    const meta = make('span', 'meta', (rule.urlPatterns || []).join(' · ') || t('options.rule.noUrl'));

    summary.appendChild(sw.wrap);
    summary.appendChild(nameSpan);
    summary.appendChild(badge);
    summary.appendChild(meta);
    details.appendChild(summary);

    const body = make('div', 'rule-body');

    body.appendChild(field(t('options.rule.nameLabel'), textInput(function () { return rule.name; }, function (v) {
      rule.name = v;
      nameSpan.textContent = v || t('options.rule.unnamed');
    }, t('options.rule.namePlaceholder'))));

    body.appendChild(field(t('options.rule.urlLabel'), listInput(function () { return rule.urlPatterns; }, function (v) {
      rule.urlPatterns = v;
      meta.textContent = v.join(' · ') || t('options.rule.noUrl');
    }, 3), t('options.rule.urlHint')));

    body.appendChild(field(t('options.rule.containerLabel'), listInput(function () { return rule.containerSelectors; }, function (v) {
      rule.containerSelectors = v;
    }, 2), t('options.rule.containerHint')));

    const stTitle = make('div', 'field');
    stTitle.appendChild(make('label', null, t('options.rule.strategiesLabel')));
    const stWrap = make('div');
    const stBox = make('div', 'strategies');
    stWrap.appendChild(stBox);
    stWrap.appendChild(make('span', 'hint', t('options.rule.strategiesHint')));
    stTitle.appendChild(stWrap);
    body.appendChild(stTitle);

    renderStrategies(stBox, rule);

    const foot = make('div', 'rule-foot');

    const addSt = make('button', 'btn subtle mini', t('options.rule.addStrategy'));
    addSt.type = 'button';
    addSt.addEventListener('click', function () {
      rule.strategies.push({
        id: Config.uid('s'),
        type: 'text',
        matchMode: 'exact',
        value: '',
        scope: '',
        enabled: true
      });
      renderStrategies(stBox, rule);
      markDirty();
    });

    const testBtn = make('button', 'btn subtle mini', t('options.rule.testRule'));
    testBtn.type = 'button';
    testBtn.addEventListener('click', function () { testRule(rule); });

    const pickBtn = make('button', 'btn subtle mini', t('options.rule.pickButton'));
    pickBtn.type = 'button';
    pickBtn.addEventListener('click', function () { pickForRule(rule); });

    const permBtn = make('button', 'btn subtle mini', t('options.rule.authorizeSite'));
    permBtn.type = 'button';
    permBtn.addEventListener('click', function () { requestPermission(rule); });

    const delBtn = make('button', 'btn subtle mini danger', t('options.rule.deleteRule'));
    delBtn.type = 'button';
    delBtn.addEventListener('click', function () {
      if (!confirm(t('options.rule.confirmDelete', { name: rule.name || t('options.rule.unnamedShort') }))) return;
      state.draft.rules.splice(idx, 1);
      renderRules();
      markDirty();
    });

    foot.appendChild(addSt);
    foot.appendChild(testBtn);
    foot.appendChild(pickBtn);
    foot.appendChild(permBtn);
    foot.appendChild(make('span', 'spacer'));
    foot.appendChild(delBtn);

    body.appendChild(foot);
    details.appendChild(body);
    return details;
  }

  function getStrategyTypes() {
    return [
      ['card-last', t('options.strategy.typeCardLast')],
      ['text', t('options.strategy.typeText')],
      ['css', t('options.strategy.typeCss')],
      ['aria', t('options.strategy.typeAria')]
    ];
  }

  function getMatchModes() {
    return [
      ['exact', t('options.strategy.modeExact')],
      ['contains', t('options.strategy.modeContains')],
      ['regex', t('options.strategy.modeRegex')]
    ];
  }

  function renderStrategies(container, rule) {
    container.innerHTML = '';

    const head = make('div', 'strategy-head');
    [
      t('options.strategy.colType'),
      t('options.strategy.colMode'),
      t('options.strategy.colValue'),
      t('options.strategy.colScope'),
      t('options.strategy.colEnabled'),
      ''
    ].forEach(function (label) {
      head.appendChild(make('span', null, label));
    });
    container.appendChild(head);

    rule.strategies.forEach(function (st, i) {
      const row = make('div', 'strategy');

      const typeSel = selectInput(getStrategyTypes(),
        function () { return st.type || 'text'; },
        function (v) {
          st.type = v;
          syncStrategyInputs();
        });
      row.appendChild(typeSel);

      const modeSel = selectInput(getMatchModes(),
        function () { return st.matchMode || 'exact'; },
        function (v) { st.matchMode = v; });
      row.appendChild(modeSel);

      const valueInput = document.createElement('input');
      valueInput.type = 'text';
      valueInput.value = st.value || '';
      valueInput.addEventListener('input', function () { st.value = valueInput.value; markDirty(); });
      row.appendChild(valueInput);

      const scopeInput = document.createElement('input');
      scopeInput.type = 'text';
      scopeInput.value = st.scope || '';
      scopeInput.placeholder = t('options.strategy.scopePlaceholder');
      scopeInput.addEventListener('input', function () { st.scope = scopeInput.value; markDirty(); });
      row.appendChild(scopeInput);

      function syncStrategyInputs() {
        const isCardLast = (st.type || 'text') === 'card-last';
        const isCss = (st.type || 'text') === 'css';
        modeSel.disabled = isCardLast || isCss;
        modeSel.title = isCardLast ? t('options.strategy.cardLastModeTitle') : (isCss ? t('options.strategy.cssModeTitle') : '');
        valueInput.disabled = isCardLast;
        valueInput.title = isCardLast ? t('options.strategy.cardLastValueTitle') : '';
        valueInput.placeholder = isCardLast
          ? t('options.strategy.cardLastValuePlaceholder')
          : (isCss ? '.button-group button.primary' : 'Always allow');
        scopeInput.disabled = isCardLast;
        scopeInput.title = isCardLast ? t('options.strategy.cardLastScopeTitle') : '';
      }
      syncStrategyInputs();

      const on = document.createElement('input');
      on.type = 'checkbox';
      on.checked = st.enabled !== false;
      on.title = t('options.strategy.enableTitle');
      on.addEventListener('change', function () { st.enabled = on.checked; markDirty(); });
      row.appendChild(on);

      const ops = make('div', 'ops');
      const up = make('button', 'icon-btn', '↑');
      up.type = 'button';
      up.title = t('options.strategy.moveUpTitle');
      up.addEventListener('click', function () {
        if (i === 0) return;
        rule.strategies.splice(i - 1, 0, rule.strategies.splice(i, 1)[0]);
        renderStrategies(container, rule);
        markDirty();
      });
      const down = make('button', 'icon-btn', '↓');
      down.type = 'button';
      down.title = t('options.strategy.moveDownTitle');
      down.addEventListener('click', function () {
        if (i === rule.strategies.length - 1) return;
        rule.strategies.splice(i + 1, 0, rule.strategies.splice(i, 1)[0]);
        renderStrategies(container, rule);
        markDirty();
      });
      const del = make('button', 'icon-btn danger', '✕');
      del.type = 'button';
      del.title = t('options.strategy.deleteTitle');
      del.addEventListener('click', function () {
        rule.strategies.splice(i, 1);
        renderStrategies(container, rule);
        markDirty();
      });
      ops.appendChild(up);
      ops.appendChild(down);
      ops.appendChild(del);
      row.appendChild(ops);

      container.appendChild(row);
    });
  }

  /* --------------------------------------------------------- 页面内测试 */

  async function ensureCoreInjected(tabId) {
    await chrome.scripting.executeScript({
      target: { tabId: tabId },
      files: ['src/content/core.js']
    });
  }

  async function testRule(rule, presetTab) {
    const tab = presetTab || (await getTargetTab(rule));
    if (!tab) {
      toast(t('options.toast.noAuthorizedTab'));
      return;
    }
    try {
      await ensureCoreInjected(tab.id);
      const [out] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: function (rule, safety) {
          const C = globalThis.AACore;
          if (!C) return { error: 'core-not-loaded' };
          const res = C.findTarget(document, rule, safety);
          return {
            url: location.href,
            found: !!res.target,
            target: res.target ? {
              text: res.text,
              strategy: res.strategy && (res.strategy.id || res.strategy.type),
              path: C.describe(res.target),
              alternatives: res.alternatives || 0
            } : null,
            containers: res.containers,
            tried: res.tried,
            rejected: res.rejected.slice(0, 10).map(function (r) {
              return { path: r.path, reason: r.reason, strategy: r.strategy };
            })
          };
        },
        args: [JSON.parse(JSON.stringify(rule)), JSON.parse(JSON.stringify(state.draft.safety))]
      });
      showLog({ tab: tab.title || tab.url, rule: rule.name, result: out && out.result }, true);
      if (out && out.result && out.result.found) {
        toast(t('options.toast.hit', { text: out.result.target.text || t('options.toast.hitButtonFallback') }));
      } else {
        toast(t('options.toast.noHitSwitched'));
      }
    } catch (e) {
      showLog(t('options.log.testFailed', { err: e && e.message ? e.message : e }), true);
    }
  }

  /* ------------------------------------------------------------- 元素拾取 */

  function pickElementInPage(timeoutMs, tipText) {
    return new Promise(function (resolve) {
      const OLD = document.getElementById('__aa_picker__');
      if (OLD) OLD.remove();

      const layer = document.createElement('div');
      layer.id = '__aa_picker__';
      layer.style.cssText = 'position:fixed;inset:0;z-index:2147483646;pointer-events:none;';

      const hl = document.createElement('div');
      hl.style.cssText = 'position:fixed;border:2px solid #0f62fe;background:rgba(15,98,254,.12);border-radius:4px;pointer-events:none;z-index:2147483647;transition:all .05s;';

      const tip = document.createElement('div');
      tip.style.cssText = 'position:fixed;left:50%;top:16px;transform:translateX(-50%);padding:8px 14px;background:#111827;color:#f9fafb;border-radius:7px;font:500 12.5px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.28);z-index:2147483647;pointer-events:none;';
      tip.textContent = tipText || 'Click the button to auto-click · Esc to cancel';

      layer.appendChild(hl);
      document.documentElement.appendChild(layer);
      document.documentElement.appendChild(tip);

      let done = false;

      function snapTarget(rawEl) {
        if (!rawEl) return null;
        return (rawEl.closest && rawEl.closest('button, [role="button"], a')) || rawEl;
      }

      function cssPath(el) {
        if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) {
          return '#' + CSS.escape(el.id);
        }
        const parts = [];
        let node = el;
        let depth = 0;
        while (node && node.nodeType === 1 && depth < 6) {
          if (node.id && document.querySelectorAll('#' + CSS.escape(node.id)).length === 1) {
            parts.unshift('#' + CSS.escape(node.id));
            break;
          }
          let part = node.tagName.toLowerCase();
          const cls = Array.prototype.slice.call(node.classList || [])
            .filter(function (c) {
              return c && c.indexOf('_ngcontent') === -1 && c.indexOf('_nghost') === -1 &&
                c.indexOf('ng-') !== 0 && c.length < 32;
            })
            .slice(0, 2);
          if (cls.length) part += '.' + cls.map(function (c) { return CSS.escape(c); }).join('.');
          const parent = node.parentElement;
          if (parent) {
            const same = Array.prototype.slice.call(parent.children).filter(function (c) {
              return c.tagName === node.tagName;
            });
            if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(node) + 1) + ')';
          }
          parts.unshift(part);
          node = parent;
          depth++;
        }
        return parts.join(' > ');
      }

      function cleanup() {
        done = true;
        document.removeEventListener('mousemove', onMove, true);
        document.removeEventListener('click', onClick, true);
        document.removeEventListener('keydown', onKey, true);
        document.removeEventListener('pointerdown', block, true);
        document.removeEventListener('mousedown', block, true);
        if (layer.parentNode) layer.parentNode.removeChild(layer);
        if (tip.parentNode) tip.parentNode.removeChild(tip);
      }

      function block(e) {
        e.preventDefault();
        e.stopPropagation();
      }

      function onMove(e) {
        const el = document.elementFromPoint(e.clientX, e.clientY);
        if (!el || el === layer || el === tip) return;
        const target = snapTarget(el);
        const r = target.getBoundingClientRect();
        hl.style.left = r.left + 'px';
        hl.style.top = r.top + 'px';
        hl.style.width = r.width + 'px';
        hl.style.height = r.height + 'px';
      }

      function onClick(e) {
        e.preventDefault();
        e.stopPropagation();
        if (done) return;
        const rawEl = document.elementFromPoint(e.clientX, e.clientY);
        const target = snapTarget(rawEl);
        if (!target) { cleanup(); resolve(null); return; }
        const card = (target.closest && target.closest('remy-confirmation-card-v2, [role="dialog"], [class*="confirmation"]')) || null;
        const result = {
          selector: cssPath(target),
          tag: target.tagName.toLowerCase(),
          text: (target.innerText || target.textContent || '').trim().slice(0, 60),
          aria: target.getAttribute ? (target.getAttribute('aria-label') || '') : '',
          cardText: card ? (card.innerText || '').trim().slice(0, 200) : ''
        };
        cleanup();
        resolve(result);
      }

      function onKey(e) {
        if (e.key === 'Escape') {
          cleanup();
          resolve(null);
        }
      }

      document.addEventListener('mousemove', onMove, true);
      document.addEventListener('click', onClick, true);
      document.addEventListener('keydown', onKey, true);
      document.addEventListener('pointerdown', block, true);
      document.addEventListener('mousedown', block, true);

      setTimeout(function () {
        if (done) return;
        cleanup();
        resolve(null);
      }, timeoutMs || 20000);
    });
  }

  async function pickForRule(rule) {
    const tab = await getTargetTab(rule);
    if (!tab) {
      toast(t('options.toast.noAuthorizedTab'));
      return;
    }

    let selfTab = null;
    try {
      selfTab = await chrome.tabs.getCurrent();
    } catch (e) { /* ignore */ }

    try {
      if (tab.windowId != null) {
        try { await chrome.windows.update(tab.windowId, { focused: true }); } catch (e) { /* ignore */ }
      }
      await chrome.tabs.update(tab.id, { active: true });

      const [out] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: pickElementInPage,
        args: [20000, t('options.picker.tip')],
        awaitPromise: true
      });
      const picked = out && out.result;

      if (selfTab && selfTab.id) {
        try {
          if (selfTab.windowId != null) await chrome.windows.update(selfTab.windowId, { focused: true });
          await chrome.tabs.update(selfTab.id, { active: true });
        } catch (e) { /* ignore */ }
      }

      if (!picked) {
        toast(t('options.toast.pickCancelled'));
        return;
      }

      const text = (picked.text || '').replace(/\s+/g, ' ').trim();
      if (text && text.length <= 30) {
        rule.strategies.push({
          id: Config.uid('s'),
          type: 'text',
          matchMode: 'exact',
          value: text,
          scope: '',
          enabled: true
        });
      }
      if (picked.aria && picked.aria.length <= 40 && picked.aria.toLowerCase() !== text.toLowerCase()) {
        rule.strategies.push({
          id: Config.uid('s'),
          type: 'aria',
          matchMode: 'exact',
          value: picked.aria,
          scope: '',
          enabled: true
        });
      }
      rule.strategies.push({
        id: Config.uid('s'),
        type: 'css',
        matchMode: 'exact',
        value: picked.selector,
        scope: '',
        enabled: true
      });
      renderRules();
      markDirty();
      showLog({ tab: tab.title || tab.url, picked: picked }, false);
      toast(t('options.toast.pickAdded'));
    } catch (e) {
      showLog(t('options.log.pickFailed', { err: e && e.message ? e.message : e }), true);
    }
  }

  /* --------------------------------------------------------------- 权限 */

  async function requestPermission(rule) {
    const origins = Array.from(new Set(
      (rule.urlPatterns || []).map(function (p) { return Config.toMatchPattern(p); }).filter(Boolean)
    ));
    if (!origins.length) {
      toast(t('options.toast.noPermUrls'));
      return;
    }
    try {
      const granted = await chrome.permissions.request({ origins: origins });
      if (granted) {
        notifyBackground({ type: 'AA_RECONCILE', config: state.draft });
        await refreshTargetTabs();
        toast(t('options.toast.permGranted', { origins: origins.join(' , ') }));
      } else {
        toast(t('options.toast.permDenied'));
      }
    } catch (e) {
      toast(t('options.toast.permFailed', { err: e && e.message ? e.message : e }));
    }
  }

  /* --------------------------------------------------------- 导入 / 导出 */

  function exportConfig() {
    const blob = new Blob([JSON.stringify(state.draft, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'always-allow-config.json';
    a.click();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function importConfig(file) {
    const reader = new FileReader();
    reader.onload = function () {
      try {
        const parsed = JSON.parse(String(reader.result));
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          toast(t('options.toast.importInvalid'));
          return;
        }
        state.draft = Config.sanitizeConfig(parsed);
        state.openRuleIds.clear();
        if (state.draft.rules[0]) state.openRuleIds.add(state.draft.rules[0].id);
        renderAll();
        markDirty();
        toast(t('options.toast.importSuccess'));
      } catch (e) {
        toast(t('options.toast.importParseError'));
      }
    };
    reader.readAsText(file);
  }

  /* ----------------------------------------------------------------- 保存 */

  async function save() {
    try {
      await Config.save(state.draft);
      notifyBackground({ type: 'AA_RECONCILE', config: state.draft });
      markClean();

      let hasPendingOrigin = false;
      for (const r of (state.draft.rules || [])) {
        if (!r || r.enabled === false) continue;
        for (const p of (r.urlPatterns || [])) {
          const mp = Config.toMatchPattern(p);
          if (!mp) continue;
          try {
            const ok = await chrome.permissions.contains({ origins: [mp] });
            if (!ok) { hasPendingOrigin = true; break; }
          } catch (e) { /* ignore */ }
        }
        if (hasPendingOrigin) break;
      }

      if (hasPendingOrigin) {
        toast(t('options.toast.savePendingOrigin'), 3600);
      } else {
        toast(t('options.toast.saveSuccess'));
      }
    } catch (e) {
      toast(t('options.toast.saveFailed', { err: e && e.message ? e.message : e }));
    }
  }

  /* ----------------------------------------------------------------- 渲染 */

  function renderAll() {
    renderGlobal();
    renderRules();
    renderTiming();
    renderSafety();
  }

  async function boot() {
    const lang = await I18n.loadLanguage();
    const langSel = $('langSelect');
    if (langSel) {
      langSel.value = lang;
      langSel.addEventListener('change', async function () {
        await I18n.saveLanguage(langSel.value);
        I18n.applyI18n();
        renderAll();
        await refreshTargetTabs();
        if (state.dirty) markDirty();
        else markClean();
      });
    }
    I18n.applyI18n();

    try {
      const selfTab = await chrome.tabs.getCurrent();
      state.selfTabId = selfTab && selfTab.id ? selfTab.id : null;
    } catch (e) { /* ignore */ }

    state.draft = await Config.load();
    if (state.draft.rules && state.draft.rules[0]) {
      state.openRuleIds.add(state.draft.rules[0].id);
    }
    renderAll();
    markClean();
    await refreshTargetTabs();

    document.querySelectorAll('#sideNav .nav-item').forEach(function (btn) {
      btn.addEventListener('click', function () {
        switchPane(btn.dataset.pane);
      });
    });

    $('targetTab').addEventListener('change', function () {
      const v = $('targetTab').value;
      state.selectedTabId = v ? Number(v) : null;
    });
    $('refreshTabs').addEventListener('click', function () {
      refreshTargetTabs().then(function (tabs) {
        toast(t('options.toast.tabsRefreshed', { count: tabs.length }));
      });
    });
    $('openTargetTop').addEventListener('click', function () {
      chrome.tabs.create({ url: 'https://gemini.google.com/app' });
    });

    window.addEventListener('focus', function () {
      refreshTargetTabs();
    });

    $('save').addEventListener('click', save);
    $('reset').addEventListener('click', function () {
      if (!confirm(t('options.confirm.reset'))) return;
      state.draft = Config.clone(Config.DEFAULTS);
      state.openRuleIds.clear();
      if (state.draft.rules[0]) state.openRuleIds.add(state.draft.rules[0].id);
      renderAll();
      markDirty();
      toast(t('options.toast.resetSuccess'));
    });
    $('addRule').addEventListener('click', function () {
      const newId = Config.uid('rule');
      state.draft.rules.push({
        id: newId,
        name: t('options.rule.newSiteName'),
        enabled: true,
        urlPatterns: ['https://example.com/*'],
        requireContainer: true,
        containerSelectors: ['[role="dialog"]'],
        strategies: [{
          id: Config.uid('s'),
          type: 'text',
          matchMode: 'exact',
          value: 'Always allow',
          scope: '',
          enabled: true
        }]
      });
      state.openRuleIds.add(newId);
      renderRules();
      markDirty();
    });

    $('testBtn').addEventListener('click', async function () {
      const tab = await getTargetTab(null);
      if (!tab) {
        toast(t('options.toast.noAuthorizedTab'));
        return;
      }
      let picked = null;
      try {
        await ensureCoreInjected(tab.id);
        const [out] = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: function (rules) {
            const C = globalThis.AACore;
            const url = location.href;
            if (!C) return { url: url, id: null, note: 'core not injected' };
            const hit = rules.filter(function (r) {
              return r.enabled !== false && C.matchesUrl(url, r.urlPatterns);
            })[0];
            return {
              url: url,
              id: hit ? hit.id : null,
              rules: rules.map(function (r) { return { name: r.name, patterns: r.urlPatterns }; })
            };
          },
          args: [JSON.parse(JSON.stringify(state.draft.rules))]
        });
        picked = out && out.result;
      } catch (e) {
        showLog(t('options.log.testFailedGemini', { err: e && e.message ? e.message : e }), true);
        return;
      }

      const rule = picked && state.draft.rules.filter(function (r) { return r.id === picked.id; })[0];
      if (!rule) {
        showLog({ conclusion: t('options.log.noRuleUrlMatch'), url: picked && picked.url, rules: picked && picked.rules }, true);
        toast(t('options.toast.noRuleMatch'));
        return;
      }
      testRule(rule, tab);
    });

    $('copyLog').addEventListener('click', function () {
      const text = $('log').textContent || '';
      if (!text) return;
      navigator.clipboard.writeText(text).then(function () {
        toast(t('options.toast.copiedLog'));
      }).catch(function () {
        toast(t('options.toast.copyFailed'));
      });
    });

    $('openTarget').addEventListener('click', function () {
      chrome.tabs.create({ url: 'https://gemini.google.com/app' });
    });
    $('exportBtn').addEventListener('click', exportConfig);
    $('importFile').addEventListener('change', function (e) {
      const f = e.target.files && e.target.files[0];
      if (f) importConfig(f);
      e.target.value = '';
    });

    document.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        save();
      }
    });

    window.addEventListener('beforeunload', function (e) {
      if (!state.dirty) return;
      e.preventDefault();
      e.returnValue = '';
    });
  }

  boot();
})();
