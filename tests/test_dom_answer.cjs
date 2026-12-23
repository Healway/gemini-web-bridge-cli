// Exercise the actual extension DOM engine:
//   1. Zero-size occluded & CSS-hidden answer extraction
//   2. Early BRIDGE_STOP_TURN cancellation before Send / stream cleanup (Issue #6)
//   3. Late non-prefix Markdown reflow before TURN_DONE (Issue #6)
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'extension', 'src', 'content', 'bridge-dom.js'), 'utf8');

function makeElement(tag) {
  const el = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    isConnected: true,
    hidden: false,
    disabled: false,
    className: '',
    innerText: '',
    textContent: '',
    parentElement: null,
    childNodes: [],
    style: { display: 'block', visibility: 'visible', opacity: '1' },
    attrs: {},
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 30 }; },
    closest() { return null; },
    contains(other) { return other === this; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    cloneNode() { return { querySelectorAll: () => [], innerText: this.innerText, textContent: this.textContent }; },
    focus() {},
    click() {},
    dispatchEvent() { return true; },
  };
  return el;
}

// 1) Zero-size answer & hidden/thought filtering
(function testZeroSizeAnswer() {
  const context = {
    chrome: { runtime: { onMessage: { addListener() {} } } },
    window: { getComputedStyle: (el) => el.style },
    document: {},
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout() {},
  };
  vm.runInNewContext(source, context);

  const answer = 'Hello from an occluded Chromium window.';
  const container = makeElement('model-response');
  const root = makeElement('message-content');
  root.getBoundingClientRect = () => ({ width: 0, height: 0 });
  root.parentElement = container;
  root.childNodes = [{ nodeType: 3, nodeValue: answer }];
  container.querySelectorAll = (sel) => (sel.includes('message-content') ? [root] : []);
  const extract = context.GeminiBridgeDOM.extractResponseMarkdown;

  assert.equal(extract(container), answer, 'zero geometry must not hide a CSS-visible answer');
  root.style.display = 'none';
  assert.equal(extract(container), '', 'CSS-hidden answer must be ignored');
  root.style.display = 'block';
  container.style.visibility = 'hidden';
  assert.equal(extract(container), '', 'answer hidden by an ancestor must be ignored');
  container.style.visibility = 'visible';
  root.closest = () => ({ tagName: 'MODEL-THOUGHTS' });
  assert.equal(extract(container), '', 'thinking content must be ignored');

  // React/Neon DOM: data-model-response-turn-id with action bar ignored
  const reactResp = makeElement('section');
  reactResp.setAttribute('data-test-id', 'model-response');
  const reactTurn = makeElement('div');
  reactTurn.setAttribute('data-model-response-turn-id', 'r_123');
  reactTurn.parentElement = reactResp;
  const reactP = makeElement('p');
  reactP.parentElement = reactTurn;
  reactP.childNodes = [{ nodeType: 3, nodeValue: 'Neon answer 42' }];
  const toolbar = makeElement('div');
  toolbar.setAttribute('role', 'toolbar');
  toolbar.setAttribute('data-testid', 'chat-response-action-bar');
  toolbar.parentElement = reactTurn;
  toolbar.childNodes = [{ nodeType: 3, nodeValue: 'thumb_up copy' }];
  reactTurn.childNodes = [reactP, toolbar];
  reactResp.querySelectorAll = (sel) => (sel.includes('data-model-response-turn-id') ? [reactTurn] : []);
  assert.equal(extract(reactResp), 'Neon answer 42', 'React/Neon response should extract cleanly without toolbar');
})();

// 2) Early BRIDGE_STOP_TURN before Send click / Promise cleanup (Issue #6)
async function testEarlyCancelBeforeSend() {
  const events = [];
  let listener = null;
  let sendClicked = false;
  let observerStarted = false;
  let observerDisconnected = false;

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  editor.innerText = '';
  editor.textContent = '';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = 'Send message';
  sendBtn.click = () => { sendClicked = true; };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT') events.push(msg.event);
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText') { editor.innerText += val; editor.textContent += val; return true; }
        return false;
      },
      querySelectorAll(sel) {
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('Send')) return [sendBtn];
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() {
      this.observe = () => { observerStarted = true; };
      this.disconnect = () => { observerDisconnected = true; };
    },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Date,
    Promise,
  };
  vm.runInNewContext(source, context);
  assert.ok(listener, 'onMessage listener should be registered');

  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_cancel_1', text: 'PROMPT_A' } }, {}, () => {});
  await new Promise((r) => setTimeout(r, 15));
  listener({ type: 'BRIDGE_STOP_TURN' }, {}, () => {});
  await new Promise((r) => setTimeout(r, 150));

  assert.equal(sendClicked, false, 'cancelled turn must NEVER click Send');
  assert.equal(editor.innerText, '', 'cancelled prompt must be cleared from composer');
  assert.equal(observerStarted, false, 'cancelled turn must not leak a MutationObserver');
  assert.equal(observerDisconnected, false);
  const termEvents = events.filter((e) => e.type === 'TURN_ERROR' || e.type === 'TURN_DONE');
  assert.equal(termEvents.length, 1, 'exactly one terminal event must be emitted');
  assert.equal(termEvents[0].type, 'TURN_ERROR');
  assert.equal(termEvents[0].code, 'interrupted');
}

// 3) Late non-prefix reflow between finish() and TURN_DONE (Issue #6)
async function testLateReflowBeforeTurnDone() {
  const events = [];
  let listener = null;
  let stage = 'initial';

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = 'Send message';

  const respContainer = makeElement('model-response');
  const msgContent = makeElement('message-content');
  msgContent.parentElement = respContainer;
  msgContent.childNodes = [{ nodeType: 3, nodeValue: 'abc' }];
  respContainer.querySelectorAll = (sel) => {
    if (sel.includes('message-content')) return [msgContent];
    if (sel === 'img') {
      // Simulate DOM reflow occurring during captureResponseImages()
      if (stage === 'sent') {
        stage = 'reflowed';
        const strong = makeElement('strong');
        strong.childNodes = [{ nodeType: 3, nodeValue: 'e' }];
        msgContent.childNodes = [{ nodeType: 3, nodeValue: 'abd' }, strong];
      }
      return [];
    }
    return [];
  };

  let responses = [];
  sendBtn.click = () => {
    stage = 'sent';
    responses = [respContainer];
  };

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT') events.push(msg.event);
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText') { editor.innerText += val; editor.textContent += val; return true; }
        return false;
      },
      querySelectorAll(sel) {
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('Send')) return [sendBtn];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    MutationObserver: function MutationObserver() {
      this.observe = () => {};
      this.disconnect = () => {};
    },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Date,
    Promise,
  };
  vm.runInNewContext(source, context);

  listener({ type: 'BRIDGE_SEND_PROMPT', payload: { turnId: 'turn_reflow_1', text: 'hi', settleMs: 60 } }, {}, () => {});
  const deadline = Date.now() + 4000;
  while (Date.now() < deadline && !events.some((e) => e.type === 'TURN_DONE')) {
    await new Promise((r) => setTimeout(r, 30));
  }

  const deltas = events.filter((e) => e.type === 'STREAM_DELTA').map((e) => e.delta);
  const done = events.find((e) => e.type === 'TURN_DONE');
  assert.ok(done, 'TURN_DONE must be emitted');
  assert.equal(done.finalText, 'abd**e**');
  assert.ok(deltas.length >= 2, 'late non-prefix reflow must emit an extra STREAM_DELTA');
  assert.ok(deltas.join('').includes('d**e**'), 'reflow tail must be streamed: ' + JSON.stringify(deltas));
}

// 4) Conversation lifecycle helpers: extractConversationIdFromUrl, renameConversation, deleteConversation
async function testConversationLifecycleDom() {
  let menuOpen = false;
  let renameDialogOpen = false;
  let deleteDialogOpen = false;
  let currentTitle = 'Quarterly Architecture Review';
  let rowExists = true;
  const clickedLog = [];

  const rowLink = makeElement('a');
  rowLink.attrs['href'] = '/app/abc1234567';
  const titleSpan = makeElement('span');
  Object.defineProperty(titleSpan, 'innerText', { get: () => currentTitle, set: (v) => { currentTitle = v; } });
  Object.defineProperty(titleSpan, 'textContent', { get: () => currentTitle, set: (v) => { currentTitle = v; } });
  Object.defineProperty(rowLink, 'innerText', { get: () => currentTitle });
  Object.defineProperty(rowLink, 'textContent', { get: () => currentTitle });
  rowLink.querySelectorAll = () => [];
  rowLink.querySelector = () => null;

  const rowContainer = makeElement('div');
  rowContainer.attrs['role'] = 'listitem';
  rowLink.parentElement = rowContainer;

  const moreBtn = makeElement('button');
  moreBtn.attrs['aria-label'] = 'More options';
  moreBtn.parentElement = rowContainer;
  moreBtn.click = () => { menuOpen = true; clickedLog.push('more'); };
  moreBtn.dispatchEvent = () => true;

  rowContainer.querySelectorAll = (sel) => {
    if (sel.includes('a[href*="/app/"]')) return rowExists ? [rowLink] : [];
    if (sel.includes('button')) return [moreBtn];
    return [];
  };

  const renameMenuItem = makeElement('button');
  renameMenuItem.attrs['role'] = 'menuitem';
  renameMenuItem.innerText = 'Rename';
  renameMenuItem.textContent = 'Rename';
  renameMenuItem.click = () => { menuOpen = false; renameDialogOpen = true; clickedLog.push('menu_rename'); };

  const deleteMenuItem = makeElement('button');
  deleteMenuItem.attrs['role'] = 'menuitem';
  deleteMenuItem.innerText = 'Delete';
  deleteMenuItem.textContent = 'Delete';
  deleteMenuItem.click = () => { menuOpen = false; deleteDialogOpen = true; clickedLog.push('menu_delete'); };

  const renameDialog = makeElement('div');
  renameDialog.attrs['role'] = 'dialog';
  const renameInput = makeElement('input');
  renameInput.type = 'text';
  renameInput.value = currentTitle;
  renameInput.select = () => {};
  const renameConfirmBtn = makeElement('button');
  renameConfirmBtn.innerText = 'Rename';
  renameConfirmBtn.textContent = 'Rename';
  renameConfirmBtn.click = () => {
    currentTitle = renameInput.value;
    renameDialogOpen = false;
    clickedLog.push('confirm_rename');
  };
  renameDialog.querySelectorAll = (sel) => {
    if (sel.includes('input')) return [renameInput];
    if (sel.includes('button')) return [renameConfirmBtn];
    return [];
  };

  const deleteDialog = makeElement('div');
  deleteDialog.attrs['role'] = 'dialog';
  const deleteConfirmBtn = makeElement('button');
  deleteConfirmBtn.innerText = 'Delete';
  deleteConfirmBtn.textContent = 'Delete';
  deleteConfirmBtn.click = () => {
    deleteDialogOpen = false;
    rowExists = false;
    clickedLog.push('confirm_delete');
  };
  deleteDialog.querySelectorAll = (sel) => {
    if (sel.includes('button')) return [deleteConfirmBtn];
    return [];
  };

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel.includes('a[href*="/app/"]')) return rowExists ? [rowLink] : [];
        if (sel.includes('[role="menuitem"]') || sel.includes('mat-menu-item')) {
          return menuOpen ? [renameMenuItem, deleteMenuItem] : [];
        }
        if (sel.includes('input')) return renameDialogOpen ? [renameInput] : [];
        if (sel.includes('[role="dialog"]') || sel.includes('mat-dialog-container')) {
          if (renameDialogOpen) return [renameDialog];
          if (deleteDialogOpen) return [deleteDialog];
          return [];
        }
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/abc1234567', pathname: '/app/abc1234567' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    setTimeout,
    clearTimeout,
    Date,
    Promise,
  };
  vm.runInNewContext(source, context);
  const dom = context.GeminiBridgeDOM;

  // extractConversationIdFromUrl
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app/abc1234567'), 'abc1234567');
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app/abc1234567?hl=zh'), 'abc1234567');
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app/settings'), '');
  assert.equal(dom.extractConversationIdFromUrl('https://gemini.google.com/app'), '');

  // renameConversation happy path
  const r1 = await dom.renameConversation({ conversationId: 'abc1234567', prefix: '[CLI-DSH]' });
  assert.equal(r1.ok, true, 'rename should succeed: ' + JSON.stringify(r1));
  assert.equal(r1.skipped, false);
  assert.equal(r1.title, '[CLI-DSH] Quarterly Architecture Review');
  assert.equal(currentTitle, '[CLI-DSH] Quarterly Architecture Review');

  // renameConversation idempotent skip
  const r2 = await dom.renameConversation({ conversationId: 'abc1234567', prefix: '[CLI-DSH]' });
  assert.equal(r2.ok, true);
  assert.equal(r2.skipped, true, 'already prefixed title must be skipped idempotently');

  // deleteConversation safety guard: empty convId on root /app must refuse
  context.location.href = 'https://gemini.google.com/app';
  context.location.pathname = '/app';
  const dRefuse = await dom.deleteConversation({});
  assert.equal(dRefuse.ok, false, 'deleteConversation must refuse without a valid conversationId');

  // deleteConversation happy path
  const d1 = await dom.deleteConversation({ conversationId: 'abc1234567' });
  assert.equal(d1.ok, true, 'delete should succeed: ' + JSON.stringify(d1));
  assert.equal(d1.deleted, true);
  assert.equal(d1.conversationId, 'abc1234567');
  assert.equal(rowExists, false);

  // deleteConversation post-condition guard: if confirm click does NOT remove row, must fail (not silent ok:true)
  rowExists = true;
  deleteConfirmBtn.click = () => {
    deleteDialogOpen = false;
    clickedLog.push('confirm_delete_stuck');
  };
  const dStuck = await dom.deleteConversation({ conversationId: 'abc1234567' });
  assert.equal(dStuck.ok, false, 'delete must fail if conversation row remains after timeout');
  assert.equal(dStuck.deleted, false);
}

async function waitForEvent(events, pred, timeoutMs = 2500) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const hit = events.find(pred);
    if (hit) return hit;
    await new Promise((r) => setTimeout(r, 40));
  }
  return events.find(pred) || null;
}

function createTurnHarness({ switchDelayMs = 0, pageErrorText = '', slowReplyMs = 0, slowReplyText = '' } = {}) {
  const events = [];
  let listener = null;
  let switchedToTask = false;
  let modeActive = 'chat';
  let stopVisible = false;
  const responses = [];

  const chatEditor = makeElement('div');
  chatEditor.className = 'ql-editor';
  chatEditor.attrs['contenteditable'] = 'true';

  const taskEditor = makeElement('div');
  taskEditor.className = 'ql-editor';
  taskEditor.attrs['contenteditable'] = 'true';

  const chatBtn = makeElement('button');
  chatBtn.textContent = 'Chat';
  chatBtn.attrs['aria-pressed'] = 'true';
  chatBtn.getBoundingClientRect = () => ({ left: 100, top: 200, width: 60, height: 36 });

  const taskBtn = makeElement('button');
  taskBtn.textContent = 'Task';
  taskBtn.attrs['aria-pressed'] = 'false';
  taskBtn.getBoundingClientRect = () => ({ left: 170, top: 200, width: 60, height: 36 });
  taskBtn.click = () => {
    const completeSwitch = () => {
      switchedToTask = true;
      modeActive = 'task';
      chatBtn.attrs['aria-pressed'] = 'false';
      taskBtn.attrs['aria-pressed'] = 'true';
      chatEditor.isConnected = false;
    };
    if (switchDelayMs > 0) {
      setTimeout(completeSwitch, switchDelayMs);
    } else {
      completeSwitch();
    }
  };

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';
  sendBtn.click = () => {
    stopVisible = true;
    setTimeout(() => { stopVisible = false; }, 300);
    if (slowReplyMs > 0) {
      setTimeout(() => {
        const resp = makeElement('model-response');
        const md = makeElement('div');
        md.className = 'markdown';
        const reply = slowReplyText || 'delayed ok';
        md.textContent = reply;
        md.innerText = reply;
        md.childNodes = [{ nodeType: 3, nodeValue: reply, textContent: reply }];
        resp.children = [md];
        resp.childNodes = [md];
        resp.textContent = reply;
        resp.innerText = reply;
        resp.querySelector = (s) => (s && (s.includes('markdown') || s.includes('message-content')) ? md : null);
        resp.querySelectorAll = (s) => (s && (s.includes('markdown') || s.includes('message-content')) ? [md] : []);
        responses.push(resp);
      }, slowReplyMs);
    }
  };

  const stopBtn = makeElement('button');
  stopBtn.attrs['aria-label'] = '停止生成';

  const snackbar = makeElement('div');
  snackbar.className = 'mat-mdc-snack-bar-label';

  let activeEditor = chatEditor;
  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener(fn) { listener = fn; } },
        sendMessage(msg) {
          if (msg && msg.type === 'BRIDGE_EVENT') events.push(msg.event);
          return Promise.resolve();
        },
      },
    },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') {
          activeEditor.innerText = '';
          activeEditor.textContent = '';
        } else if (cmd === 'insertText') {
          activeEditor.innerText += String(val || '');
          activeEditor.textContent += String(val || '');
        }
        return true;
      },
      querySelectorAll(sel) {
        if (sel.includes('contenteditable="true"')) {
          activeEditor = switchedToTask ? taskEditor : chatEditor;
          return [activeEditor];
        }
        if (sel.includes('mat-button-toggle')) return [chatBtn, taskBtn];
        if (sel.includes('aria-label*="发送"') || sel.includes('button.send-button')) {
          return stopVisible ? [stopBtn] : [sendBtn];
        }
        if (sel.includes('aria-label*="Stop"') || sel.includes('aria-label*="停止"')) {
          return stopVisible ? [stopBtn] : [];
        }
        if (sel.includes('model-response') && !sel.includes('mat-mdc-snack-bar')) {
          return responses;
        }
        if (sel.includes('mat-mdc-snack-bar-label') && pageErrorText) {
          snackbar.textContent = pageErrorText;
          snackbar.innerText = pageErrorText;
          return [snackbar];
        }
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    MutationObserver: class { observe() {} disconnect() {} },
    PointerEvent: function PointerEvent(t) { this.type = t; },
    MouseEvent: function MouseEvent(t) { this.type = t; },
    KeyboardEvent: function KeyboardEvent(t) { this.type = t; },
    InputEvent: function InputEvent(t) { this.type = t; },
    Event: function Event(t) { this.type = t; },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Date,
    Promise,
  };
  vm.runInNewContext(source, context);
  return { events, listener, chatEditor, taskEditor, getSwitched: () => switchedToTask, getMode: () => modeActive };
}

// 4) Task-mode switch re-binds editor (even with async DOM swap) & rolled-back submission fails fast
async function testModeSwitchAndRollbackFailFast() {
  // Case A: Chat -> Task async DOM swap (350ms > 220ms initial sleep) re-binds Task editor & fails fast on rollback
  const hA = createTurnHarness({ switchDelayMs: 350 });
  hA.listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: {
        turnId: 'turn_rollback_1',
        text: 'hello task mode',
        preferredMode: 'task',
        settleMs: 100,
        turnTimeoutS: 60,
        rollbackFailFastMs: 250,
      },
    },
    {},
    () => {},
  );
  const errEv = await waitForEvent(hA.events, (e) => e.type === 'TURN_ERROR' && e.turnId === 'turn_rollback_1', 2500);
  assert.equal(hA.getSwitched(), true, 'should click Task mode button and wait for async swap');
  assert.equal(hA.taskEditor.innerText, 'hello task mode', 'prompt must be written into re-bound Task editor, not stale Chat editor');
  assert.equal(hA.chatEditor.innerText, '', 'stale Chat editor must not receive prompt text');
  assert.ok(errEv, 'rolled-back submission must emit TURN_ERROR instead of hanging until turnTimeoutS');
  assert.equal(errEv.code, 'send_failed');

  // Case B: Isolated context — Chinese "出了点问题" banner triggers upstream_error
  const hB = createTurnHarness({ pageErrorText: '出了点问题。请刷新并重试。' });
  hB.listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: {
        turnId: 'turn_zh_err_2',
        text: 'hello zh error',
        preferredMode: 'keep',
        settleMs: 100,
        turnTimeoutS: 60,
        rollbackFailFastMs: 250,
      },
    },
    {},
    () => {},
  );
  const zhErr = await waitForEvent(hB.events, (e) => e.type === 'TURN_ERROR' && e.turnId === 'turn_zh_err_2', 2500);
  assert.ok(zhErr, 'Chinese error banner must emit TURN_ERROR');
  assert.equal(zhErr.code, 'upstream_error');
  assert.ok(zhErr.error.includes('出了点问题'));

  // Case C: rollbackFailFastMs: 0 explicitly disables fail-fast so slow replies succeed
  const hC = createTurnHarness({ slowReplyMs: 450, slowReplyText: 'slow answer ok' });
  hC.listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: {
        turnId: 'turn_slow_ok_3',
        text: 'hello slow',
        preferredMode: 'keep',
        settleMs: 100,
        turnTimeoutS: 60,
        rollbackFailFastMs: 0,
      },
    },
    {},
    () => {},
  );
  const doneEv = await waitForEvent(hC.events, (e) => e.type === 'TURN_DONE' && e.turnId === 'turn_slow_ok_3', 5000);
  assert.ok(doneEv, 'disabled rollbackFailFastMs must allow slow response to complete');
  assert.equal(doneEv.finalText, 'slow answer ok');
}

(async () => {
  await testEarlyCancelBeforeSend();
  await testLateReflowBeforeTurnDone();
  await testConversationLifecycleDom();
  await testModeSwitchAndRollbackFailFast();
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
