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
  renameMenuItem.click = () => { menuOpen = false; renameDialogOpen = true; renameInput.isConnected = true; clickedLog.push('menu_rename'); };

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
    renameInput.isConnected = false;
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

function testSidebarSilentDisconnectHealth() {
  function makeHealthEl(tag, opts = {}) {
    const el = makeElement(tag);
    el.attrs = Object.assign({}, opts.attrs || {});
    el.className = opts.className || '';
    el.textContent = opts.text || '';
    el.innerText = opts.text || '';
    el.children = opts.children || [];
    el.parentElement = opts.parentElement || null;
    if (opts.style) el.style = Object.assign({}, el.style, opts.style);
    if (opts.rect) el.getBoundingClientRect = () => opts.rect;
    el.matches = (sel) => {
      if (sel.includes('a[href*="/app/"]')) return el.tagName === 'A' && (el.getAttribute('href') || '').includes('/app/');
      return false;
    };
    el.closest = (sel) => {
      if (opts.closestMap && opts.closestMap[sel]) return opts.closestMap[sel];
      if (sel.includes('[role="listitem"]') && opts.rowContainer) return opts.rowContainer;
      if (sel.includes('button, [role="button"]') && (el.tagName === 'BUTTON' || el.getAttribute('role') === 'button')) return el;
      return null;
    };
    el.querySelector = (sel) => {
      if (opts.queryMap && opts.queryMap[sel]) return opts.queryMap[sel];
      return null;
    };
    el.querySelectorAll = (sel) => {
      if (opts.queryAllMap && opts.queryAllMap[sel]) return opts.queryAllMap[sel];
      return [];
    };
    el.cloneNode = () => ({
      textContent: el.textContent,
      innerText: el.innerText,
      querySelectorAll: () => [],
    });
    return el;
  }

  function runHealthCase({
    bootOffsetMs = 15000,
    readyState = 'complete',
    links = [],
    rows = [],
    actionBtns = [],
    authLinks = [],
    navRoots = [],
    secBtns = [],
    closeBtns = [],
    openBtns = [],
    navProbes = [],
    editorFound = true,
  }) {
    const context = {
      chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
      window: { getComputedStyle: (el) => el.style },
      location: { hostname: 'gemini.google.com', href: 'https://gemini.google.com/app' },
      navigator: { onLine: true },
      document: {
        readyState,
        documentElement: {},
        querySelectorAll(sel) {
          if (sel === 'a[href*="/app/"]') return links;
          if (sel.includes('accounts.google.com/ServiceLogin')) return authLinks;
          if (sel === 'nav, aside, bard-sidenav, [role="navigation"]') return navRoots;
          if (sel.includes('conversations-list [role="listitem"]')) return rows;
          if (sel.includes('button[aria-label*="的更多选项"]')) return actionBtns;
          if (sel.includes('side-navigation-content, conversations-list')) return navRoots;
          if (sel === 'button, [role="button"]') return secBtns;
          if (sel.includes('关闭边栏')) return closeBtns;
          if (sel.includes('side-nav-menu-button')) return openBtns;
          if (sel.includes('a[aria-label*="发起新对话"]')) return navProbes;
          return [];
        },
        querySelector() { return null; },
      },
      Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
      setTimeout() {},
      __GEMINI_BRIDGE_DISABLE_POLL__: true,
      __GEMINI_BRIDGE_BOOT_AT__: Date.now() - bootOffsetMs,
    };
    vm.runInNewContext(source, context);
    return context.GeminiBridgeDOM.detectPageHealthIssues(editorFound);
  }

  // 1) Normal signed-in state: composer + real conversation link
  const realConv = makeHealthEl('a', { attrs: { href: '/app/1a2b3c4d5e6f7890' }, text: 'My Chat' });
  const hNormal = runHealthCase({ links: [realConv] });
  assert.equal(hNormal.healthy, true, 'signed-in page with real conversation must be healthy');
  assert.equal(hNormal.sidebar.visibleCount, 1);

  // 2) Silent disconnect: composer + cached account + static nav links + notebook link, zero chats
  const staticApp = makeHealthEl('a', { attrs: { href: '/app' }, text: '发起新对话' });
  const staticLib = makeHealthEl('a', { attrs: { href: '/app/library' }, text: '库' });
  const staticSched = makeHealthEl('a', { attrs: { href: '/app/scheduled' }, text: '已安排' });
  const staticStud = makeHealthEl('a', { attrs: { href: '/app/students' }, text: '学生' });
  const nbMenuBtn = makeHealthEl('button', { attrs: { 'aria-label': '打开笔记本操作菜单' } });
  const nbRow = makeHealthEl('div', {
    queryMap: { 'button[aria-label*="笔记本"], button[aria-label*="notebook" i]': nbMenuBtn },
  });
  const nbLink = makeHealthEl('a', {
    attrs: { href: '/app/nb1234567890abcd' },
    text: '体系构建方案',
    rowContainer: nbRow,
  });
  const accountBadge = makeHealthEl('a', { attrs: { href: 'https://accounts.google.com/SignOutOptions' }, text: 'Google 账号：Test' });
  const hSilent = runHealthCase({ links: [staticApp, staticLib, staticSched, staticStud, nbLink, accountBadge] });
  assert.equal(hSilent.healthy, false, 'silent disconnect (no conversation items) must be unhealthy');
  assert.equal(hSilent.reason, 'signed_out');
  assert.equal(hSilent.sidebar.visibleCount, 0);

  // 3a) Initial load grace period (< 8s) with empty sidebar must NOT false-positive
  const hGrace = runHealthCase({ bootOffsetMs: 1500, links: [staticApp] });
  assert.equal(hGrace.healthy, true, 'initial load grace period must not false-positive');

  // 3b) Visible spinner inside sidebar must NOT false-positive
  const spinner = makeHealthEl('mat-progress-spinner');
  const navWithSpinner = makeHealthEl('bard-sidenav', {
    queryAllMap: {
      'mat-progress-spinner, mat-spinner, [role="progressbar"], .loading-spinner, [data-test-id*="loading"]': [spinner],
    },
  });
  const hLoading = runHealthCase({ navRoots: [navWithSpinner], links: [staticApp] });
  assert.equal(hLoading.healthy, true, 'visible sidebar spinner must not false-positive');

  // 3c) Explicit ServiceLogin button during grace period must STILL fail immediately
  const loginLink = makeHealthEl('a', {
    attrs: { href: 'https://accounts.google.com/ServiceLogin?continue=https://gemini.google.com' },
    text: 'Sign in',
    rect: { left: 1000, top: 10, width: 80, height: 32 },
  });
  const hExplicit = runHealthCase({ bootOffsetMs: 500, authLinks: [loginLink] });
  assert.equal(hExplicit.healthy, false, 'explicit ServiceLogin link must fail even during grace period');
  assert.equal(hExplicit.reason, 'signed_out');

  // 4a) Collapsed "全部" section must NOT false-positive
  const allBtnCollapsed = makeHealthEl('button', {
    text: '全部',
    attrs: { 'aria-label': '展开/收起“全部”', 'aria-expanded': 'false' },
  });
  const hAllCollapsed = runHealthCase({ secBtns: [allBtnCollapsed], links: [staticApp] });
  assert.equal(hAllCollapsed.healthy, true, 'collapsed All section must not false-positive');

  // 4b) Collapsed entire sidebar must NOT false-positive
  const menuBtnClosed = makeHealthEl('button', {
    attrs: { 'data-test-id': 'side-nav-menu-button', 'aria-expanded': 'false' },
  });
  const hSidebarCollapsed = runHealthCase({ openBtns: [menuBtnClosed], closeBtns: [], links: [staticApp] });
  assert.equal(hSidebarCollapsed.healthy, true, 'collapsed sidebar must not false-positive');

  // 5) Offscreen/hidden 0x0 geometry window: CSS-visible chat => healthy; no chat => signed_out
  const zeroRectConv = makeHealthEl('a', {
    attrs: { href: '/app/abcdef1234567890' },
    text: 'Hidden Window Chat',
    rect: { left: 0, top: 0, width: 0, height: 0 },
  });
  const hZeroOk = runHealthCase({ links: [zeroRectConv] });
  assert.equal(hZeroOk.healthy, true, '0x0 occluded window with CSS-visible chat must be healthy');
  assert.equal(hZeroOk.sidebar.visibleCount, 1);

  const zeroRectStatic = makeHealthEl('a', {
    attrs: { href: '/app/library' },
    text: '库',
    rect: { left: 0, top: 0, width: 0, height: 0 },
  });
  const hZeroOut = runHealthCase({ links: [zeroRectStatic] });
  assert.equal(hZeroOut.healthy, false, '0x0 occluded window with zero chats must report signed_out');
  assert.equal(hZeroOut.reason, 'signed_out');
}

async function testInsertTextAtCursorPastePreference() {
  let execCalls = 0;
  let pasteCalls = 0;
  let appendCalls = 0;
  let pastedText = '';
  let ignorePaste = false;
  let ignoreExec = false;

  const editor = makeElement('div');
  editor.className = 'ql-editor ql-blank';
  editor.innerText = '';
  editor.textContent = '';
  editor.children = [];
  editor.classList = { remove() {} };
  editor.appendChild = (node) => {
    appendCalls += 1;
    const added = node && node.items ? node.items : [node];
    for (const p of added) {
      editor.children.push(p);
      editor.innerText += (p.textContent || '');
      editor.textContent += (p.textContent || '');
    }
  };
  editor.dispatchEvent = (evt) => {
    if (evt && evt.type === 'paste') {
      pasteCalls += 1;
      if (!ignorePaste) {
        pastedText = evt.clipboardData && evt.clipboardData.getData ? evt.clipboardData.getData('text/plain') : '';
        editor.innerText = pastedText;
        editor.textContent = pastedText;
      }
    }
    return true;
  };

  class FakeDataTransfer {
    constructor() { this.map = {}; }
    setData(k, v) { this.map[k] = String(v); }
    getData(k) { return this.map[k] || ''; }
  }
  class FakeClipboardEvent {
    constructor(type, init) {
      this.type = type;
      this.clipboardData = init && init.clipboardData;
    }
  }

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
    window: {
      getComputedStyle: (el) => el.style,
      getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
    },
    document: {
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      createDocumentFragment: () => ({
        items: [],
        appendChild(child) { this.items.push(child); },
      }),
      execCommand(cmd, _ui, val) {
        execCalls += 1;
        if (!ignoreExec && cmd === 'insertText' && val) {
          editor.innerText += val;
          editor.textContent += val;
        }
        return !ignoreExec;
      },
      createElement: (tag) => makeElement(tag),
    },
    DataTransfer: FakeDataTransfer,
    ClipboardEvent: FakeClipboardEvent,
    KeyboardEvent: class { constructor(t, i) { this.type = t; this.init = i; } },
    InputEvent: class { constructor(t, i) { this.type = t; this.init = i; } },
    Event: class { constructor(t, i) { this.type = t; this.init = i; } },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout,
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);
  const insert = context.GeminiBridgeDOM.insertTextAtCursor;

  // Case 1: Long multi-line text with working paste -> 1 atomic paste, 0 execCommand calls
  const longText = ['line1', 'line2', 'line3', 'line4', 'x'.repeat(320)].join('\n');
  await insert(editor, longText);
  assert.equal(pasteCalls, 1, 'long multi-line prompt must trigger 1 atomic paste event');
  assert.equal(execCalls, 0, 'long multi-line prompt must avoid per-line execCommand loop');
  assert.equal(pastedText, longText);

  // Case 2: Synthetic paste ignored AND execCommand ignored -> at most 1 whole-string execCommand + 1 batched DOM append
  editor.innerText = '';
  editor.textContent = '';
  editor.children = [];
  pasteCalls = 0;
  execCalls = 0;
  appendCalls = 0;
  ignorePaste = true;
  ignoreExec = true;
  const manyLines = Array.from({ length: 120 }, (_, i) => `row ${i}`).join('\n');
  await insert(editor, manyLines);
  assert.equal(pasteCalls, 1, 'ignored paste must not trigger duplicate paste');
  assert.equal(execCalls, 1, 'fallback must call execCommand once with whole string, never per line');
  assert.equal(appendCalls, 1, 'batched DocumentFragment fallback must append to editor exactly once');
  assert.equal(editor.children.length, 3, '120 lines grouped by 40 must produce 3 <p> nodes');

  // Case 3: Short single-line text (e.g., @Local chip trigger) must still prefer synchronous execCommand
  ignorePaste = false;
  ignoreExec = false;
  editor.innerText = '';
  editor.textContent = '';
  editor.children = [];
  pasteCalls = 0;
  execCalls = 0;
  appendCalls = 0;
  await insert(editor, '@Local');
  assert.equal(execCalls, 1, 'short single-line trigger must still use execCommand');
  assert.equal(pasteCalls, 0, 'short single-line trigger must not fire paste when execCommand succeeds');
  assert.equal(appendCalls, 0);
}

function testChatModeIgnoresSidebarLabels() {
  const sidebarLink = makeElement('a');
  sidebarLink.attrs['href'] = '/app/1a2b3c4d5e6f7890';
  sidebarLink.textContent = '【任务】 示例项目';
  sidebarLink.getBoundingClientRect = () => ({ left: 8, top: 168, width: 272, height: 32 });
  sidebarLink.closest = () => null;
  sidebarLink.cloneNode = () => ({ textContent: sidebarLink.textContent, querySelectorAll: () => [] });

  const innerTaskSpan = makeElement('span');
  innerTaskSpan.textContent = '任务';
  innerTaskSpan.getBoundingClientRect = () => ({ left: 20, top: 172, width: 32, height: 20 });
  innerTaskSpan.closest = (sel) => {
    if (sel.includes('button, a')) return sidebarLink;
    if (sel.includes('bard-sidenav')) return {};
    return null;
  };
  innerTaskSpan.cloneNode = () => ({ textContent: innerTaskSpan.textContent, querySelectorAll: () => [] });

  const innerChatSpan = makeElement('span');
  innerChatSpan.textContent = '对话';
  innerChatSpan.getBoundingClientRect = () => ({ left: 20, top: 210, width: 32, height: 20 });
  innerChatSpan.closest = (sel) => {
    if (sel.includes('button, a')) return sidebarLink;
    return null;
  };
  innerChatSpan.cloneNode = () => ({ textContent: innerChatSpan.textContent, querySelectorAll: () => [] });

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      querySelectorAll: (sel) => (sel.includes('mat-button-toggle') ? [innerTaskSpan, innerChatSpan] : []),
    },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout() {},
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);
  const btns = context.GeminiBridgeDOM.findChatModeButtons();
  assert.equal(btns.chat, null, 'sidebar conversation link label must not match Chat mode pill');
  assert.equal(btns.task, null, 'sidebar conversation link label must not match Task mode pill');
}

async function testTaskSubmitAckAcceptsClearedComposer() {
  const events = [];
  let listener = null;
  const responses = [];

  const editor = makeElement('div');
  editor.className = 'ql-editor';
  editor.attrs['contenteditable'] = 'true';
  editor.innerText = '';
  editor.textContent = '';

  const sendBtn = makeElement('button');
  sendBtn.attrs['aria-label'] = '发送';
  sendBtn.click = () => {
    // Simulate Task mode: composer clears immediately, while response mounts lazily after submitAckTimeoutMs window
    editor.innerText = '';
    editor.textContent = '';
    setTimeout(() => {
      const resp = makeElement('model-response');
      const md = makeElement('div');
      md.className = 'markdown';
      md.textContent = 'Task callback accepted';
      md.innerText = 'Task callback accepted';
      md.childNodes = [{ nodeType: 3, nodeValue: 'Task callback accepted', textContent: 'Task callback accepted' }];
      resp.children = [md];
      resp.childNodes = [md];
      resp.textContent = 'Task callback accepted';
      resp.innerText = 'Task callback accepted';
      resp.querySelector = (s) => (s && (s.includes('markdown') || s.includes('message-content')) ? md : null);
      resp.querySelectorAll = (s) => (s && (s.includes('markdown') || s.includes('message-content')) ? [md] : []);
      responses.push(resp);
    }, 900);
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
    location: { href: 'https://gemini.google.com/app/task123456', pathname: '/app/task123456', hostname: 'gemini.google.com' },
    document: {
      body: makeElement('body'),
      createRange: () => ({ selectNodeContents() {}, collapse() {} }),
      execCommand(cmd, _ui, val) {
        if (cmd === 'delete') { editor.innerText = ''; editor.textContent = ''; return true; }
        if (cmd === 'insertText' && val) { editor.innerText += val; editor.textContent += val; return true; }
        return true;
      },
      querySelectorAll(sel) {
        if (!sel) return [];
        if (sel.includes('ql-editor')) return [editor];
        if (sel.includes('send-button') && !sel.includes('stop-icon')) return [sendBtn];
        if (sel.includes('model-response')) return responses;
        return [];
      },
      querySelector(sel) {
        if (sel && sel.includes('ql-editor')) return editor;
        return null;
      },
    },
    MutationObserver: class {
      observe() {}
      disconnect() {}
    },
    KeyboardEvent: class { constructor(t, i) { this.type = t; this.init = i; } },
    MouseEvent: class { constructor(t, i) { this.type = t; this.init = i; } },
    PointerEvent: class { constructor(t, i) { this.type = t; this.init = i; } },
    InputEvent: class { constructor(t, i) { this.type = t; this.init = i; } },
    Event: class { constructor(t, i) { this.type = t; this.init = i; } },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);

  listener(
    {
      type: 'BRIDGE_SEND_PROMPT',
      payload: {
        turnId: 'turn_task_ack_1',
        text: 'callback ping',
        preferredMode: 'keep',
        settleMs: 120,
        turnTimeoutS: 30,
        submitAckTimeoutMs: 1200,
      },
    },
    {},
    () => {},
  );
  const doneEv = await waitForEvent(events, (e) => e.type === 'TURN_DONE' && e.turnId === 'turn_task_ack_1', 6000);
  const errEv = events.find((e) => e.type === 'TURN_ERROR' && e.turnId === 'turn_task_ack_1');
  assert.equal(errEv, undefined, 'cleared composer in Task mode must not trigger premature send_failed');
  assert.ok(doneEv, 'Task mode turn with delayed response must complete cleanly');
  assert.equal(doneEv.finalText, 'Task callback accepted');
}

function testDismissTakeABreakDialog() {
  let activeDialogs = [];
  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage() { return Promise.resolve(); } } },
    window: { getComputedStyle: (el) => el.style },
    location: { href: 'https://gemini.google.com/app', pathname: '/app', hostname: 'gemini.google.com' },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel && sel.includes('mat-dialog-container')) return activeDialogs;
        return [];
      },
      querySelector() { return null; },
    },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout() {},
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);
  const dismiss = context.GeminiBridgeDOM.dismissTakeABreakDialog;
  assert.equal(typeof dismiss, 'function', 'dismissTakeABreakDialog must be exported');

  function makeDialog(text, buttonLabels) {
    const dlg = makeElement('mat-dialog-container');
    dlg.innerText = text;
    dlg.textContent = text;
    const clicks = {};
    const buttons = buttonLabels.map((lbl) => {
      const btn = makeElement('button');
      btn.innerText = lbl;
      btn.textContent = lbl;
      clicks[lbl] = 0;
      btn.click = () => { clicks[lbl] += 1; };
      return btn;
    });
    dlg.querySelectorAll = (sel) => (sel && sel.includes('button') ? buttons : []);
    return { dlg, clicks };
  }

  // 1) Chinese "休息一下" dialog should be dismissed
  const zh = makeDialog(
    '休息一下\n你已经与 Gemini 聊了好一会儿。与你对话的是 AI 助理，而不是真人。如果有点累了，不如稍微休息一下吧。\n知道了',
    ['知道了'],
  );
  activeDialogs = [zh.dlg];
  assert.equal(dismiss(), true, 'Chinese take-a-break dialog must be dismissed');
  assert.equal(zh.clicks['知道了'], 1, 'Got-it button must be clicked once');

  // 2) Debounce within 3s and same dialog instance dedup should prevent double-clicking
  assert.equal(dismiss(), false, 'immediate retry without force must be debounced');
  assert.equal(dismiss({ force: true }), false, 'same dialog instance must not be clicked twice even with force');
  assert.equal(zh.clicks['知道了'], 1, 'debounced/deduped call must not click again');

  // 3) English "Take a break" dialog with force=true should be dismissed
  const en = makeDialog(
    "Take a break\nYou've been chatting with Gemini for a while. Remember you're talking to an AI assistant, not a human.\nGot it",
    ['Got it'],
  );
  activeDialogs = [en.dlg];
  assert.equal(dismiss({ force: true }), true, 'English take-a-break dialog must be dismissed');
  assert.equal(en.clicks['Got it'], 1, 'English Got it button must be clicked');

  // 4) Unrelated confirmation dialogs (e.g. Delete chat) must NEVER be clicked
  const delDlg = makeDialog('删除对话？删除后将无法恢复。\n取消\n删除', ['取消', '删除', '知道了']);
  activeDialogs = [delDlg.dlg];
  assert.equal(dismiss({ force: true }), false, 'delete confirmation dialog must never be dismissed');
  assert.equal(delDlg.clicks['删除'], 0);
  assert.equal(delDlg.clicks['知道了'], 0);

  // 5) Partial match without AI-assistant reminder context must NOT be clicked
  const partialDlg = makeDialog('休息一下，系统维护中\n知道了', ['知道了']);
  activeDialogs = [partialDlg.dlg];
  assert.equal(dismiss({ force: true }), false, 'dialog missing AI-assistant context must not be dismissed');
  assert.equal(partialDlg.clicks['知道了'], 0);

  // 6) Multi-dialog coexistence + aria-label fallback + disabled/aria-disabled/hidden skip
  const ariaDlg = makeElement('div');
  ariaDlg.innerText = 'Time for a break\nYou have been chatting with Gemini for a while. Not a human.\n';
  ariaDlg.textContent = ariaDlg.innerText;
  let skippedClicks = 0;
  let ariaClicks = 0;
  const disabledBtn = makeElement('button');
  disabledBtn.innerText = 'Got it';
  disabledBtn.disabled = true;
  disabledBtn.click = () => { skippedClicks += 1; };
  const ariaDisabledBtn = makeElement('button');
  ariaDisabledBtn.innerText = 'Got it';
  ariaDisabledBtn.getAttribute = (k) => (k === 'aria-disabled' ? 'True' : '');
  ariaDisabledBtn.click = () => { skippedClicks += 1; };
  const hiddenBtn = makeElement('button');
  hiddenBtn.innerText = 'Got it';
  hiddenBtn.style = { display: 'none', visibility: 'hidden', opacity: '0' };
  hiddenBtn.click = () => { skippedClicks += 1; };
  const iconBtn = makeElement('button');
  iconBtn.innerText = '   ';
  iconBtn.textContent = '   ';
  iconBtn.getAttribute = (k) => (k === 'aria-label' ? 'Got it' : '');
  iconBtn.click = () => { ariaClicks += 1; };
  ariaDlg.querySelectorAll = (sel) => (sel && sel.includes('button') ? [disabledBtn, ariaDisabledBtn, hiddenBtn, iconBtn] : []);
  activeDialogs = [delDlg.dlg, ariaDlg];
  assert.equal(dismiss({ force: true }), true, 'must dismiss take-a-break dialog via aria-label fallback when coexisting with other dialogs');
  assert.equal(skippedClicks, 0, 'disabled/aria-disabled/hidden buttons must be skipped');
  assert.equal(ariaClicks, 1, 'aria-label fallback button must be clicked once');
  assert.equal(delDlg.clicks['删除'], 0, 'coexisting delete dialog must remain untouched');
}

function testEmitHealthDismissTakeABreak() {
  let activeDialogs = [];
  let scheduled = [];
  let emitted = [];
  let throwOnTimeout = false;

  const editorEl = makeElement('div');
  const convLink = makeElement('a');
  convLink.getAttribute = (k) => (k === 'href' ? '/app/1234567890abcdef' : '');
  convLink.innerText = 'Existing Chat';
  convLink.textContent = 'Existing Chat';

  const context = {
    chrome: {
      runtime: {
        onMessage: { addListener() {} },
        sendMessage(msg) {
          emitted.push(msg);
          return Promise.resolve();
        },
      },
    },
    window: { getComputedStyle: (el) => el.style },
    location: { href: 'https://gemini.google.com/app', pathname: '/app', hostname: 'gemini.google.com' },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel && sel.includes('mat-dialog-container')) return activeDialogs;
        if (sel && sel.includes('a[href*="/app/"]')) return [convLink];
        if (sel && (sel.includes('ql-editor') || sel.includes('contenteditable'))) {
          return activeDialogs.length === 0 ? [editorEl] : [];
        }
        return [];
      },
      querySelector() { return null; },
    },
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    setTimeout(fn, ms) {
      if (throwOnTimeout) throw new Error('timer blocked');
      scheduled.push({ fn, ms });
      return scheduled.length;
    },
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);
  const emitHealth = context.GeminiBridgeDOM.emitHealthIfChanged;
  assert.equal(typeof emitHealth, 'function', 'emitHealthIfChanged must be exported');

  // Case 1: dialog present and closes on click -> suppresses unhealthy emit and schedules 1 recheck
  let clicks = 0;
  const dlg1 = makeElement('mat-dialog-container');
  dlg1.innerText = '休息一下\n你已经与 Gemini 聊了好一会儿。与你对话的是 AI 助理，而不是真人。\n知道了';
  dlg1.textContent = dlg1.innerText;
  const btn1 = makeElement('button');
  btn1.innerText = '知道了';
  btn1.textContent = '知道了';
  btn1.click = () => { clicks += 1; activeDialogs = []; };
  dlg1.querySelectorAll = (sel) => (sel && sel.includes('button') ? [btn1] : []);
  activeDialogs = [dlg1];

  emitHealth();
  assert.equal(clicks, 1, 'emitHealthIfChanged must click Got-it');
  assert.equal(emitted.length, 0, 'must not emit unhealthy while dismissing dialog');
  assert.equal(scheduled.length, 1, 'must schedule exactly one 500ms recheck');
  assert.equal(scheduled[0].ms, 500);

  // Trigger 500ms recheck -> dialog gone -> emits healthy
  scheduled[0].fn();
  assert.equal(emitted.length, 1, 'recheck must emit health status');
  assert.equal(emitted[0].type, 'BRIDGE_EVENT');
  assert.equal(emitted[0].event.type, 'HEALTH_CHANGED');
  assert.equal(emitted[0].event.editorReady, true, 'editor must be ready after dialog closes');
  assert.equal(emitted[0].event.pageHealthy, true, 'page must report healthy after dialog closes');
  assert.equal(scheduled.length, 1, 'must not schedule extra rechecks once dismissed');

  // Case 2: ineffective click (dialog stays) -> recheck does NOT create infinite 500ms loop
  scheduled = [];
  emitted = [];
  const stickyDlg = makeElement('mat-dialog-container');
  stickyDlg.innerText = '休息一下\n你已经与 Gemini 聊了好一会儿。与你对话的是 AI 助理，而不是真人。\n知道了';
  stickyDlg.textContent = stickyDlg.innerText;
  const stickyBtn = makeElement('button');
  stickyBtn.innerText = '知道了';
  stickyBtn.textContent = '知道了';
  stickyBtn.click = () => {};
  stickyDlg.querySelectorAll = (sel) => (sel && sel.includes('button') ? [stickyBtn] : []);
  activeDialogs = [stickyDlg];

  // First call is within 3s debounce from Case 1, so it proceeds straight to health check without scheduling
  emitHealth();
  assert.equal(scheduled.length, 0, 'debounced call must not chain 500ms timers');
  assert.equal(emitted.length, 1, 'debounced sticky dialog must fall through to health reporting');
  assert.equal(emitted[0].event.editorReady, false, 'blocked editor must report editorReady=false');

  // Case 3: setTimeout throwing must not leak uncaught error
  throwOnTimeout = true;
  assert.doesNotThrow(() => emitHealth(), 'setTimeout error must be swallowed');
}

async function testThinkingLevelChineseMatchAndPreferredMatchers() {
  const clicked = [];
  let menuOpen = false;
  let subMenuOpen = false;
  let activeModelText = 'Neon';

  const makeMenuItem = (label) => {
    const el = makeElement('button');
    el.attrs['role'] = 'menuitem';
    el.innerText = label;
    el.textContent = label;
    el.childNodes = [{ nodeType: 3, nodeValue: label }];
    el.cloneNode = () => ({
      querySelectorAll: () => [],
      innerText: label,
      textContent: label,
      childNodes: [{ nodeType: 3, nodeValue: label }],
    });
    el.click = () => {
      clicked.push(label);
      if (label === '思考等级') {
        subMenuOpen = true;
      } else {
        const head = label.split(/\s*—\s*/)[0];
        activeModelText = 'Neon ' + head;
        menuOpen = false;
        subMenuOpen = false;
      }
    };
    return el;
  };

  const pickerBtn = makeElement('button');
  pickerBtn.attrs['data-test-id'] = 'bard-mode-menu-button';
  Object.defineProperty(pickerBtn, 'innerText', { get: () => activeModelText });
  Object.defineProperty(pickerBtn, 'textContent', { get: () => activeModelText });
  pickerBtn.click = () => { menuOpen = true; subMenuOpen = false; };

  const topItems = [
    makeMenuItem('日常帮助 — 4 Hydrogen'),
    makeMenuItem('更深入的分析 — Neon'),
    makeMenuItem('思考等级'),
  ];
  const subItems = [
    makeMenuItem('自动 — 根据需求调整回答'),
    makeMenuItem('低 — 快速、高效'),
    makeMenuItem('中 — 深度适中'),
    makeMenuItem('高 — 超级详尽'),
  ];

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      body: makeElement('body'),
      querySelector(sel) {
        if (sel.includes('bard-mode-menu-button')) return pickerBtn;
        return null;
      },
      querySelectorAll(sel) {
        if (sel.includes('bard-mode-menu-button')) return [pickerBtn];
        if (sel.includes('menuitem') || sel.includes('button')) {
          if (subMenuOpen) return subItems;
          if (menuOpen) return topItems;
        }
        return [];
      },
      dispatchEvent() { return true; },
    },
    location: { href: 'https://gemini.google.com/app', pathname: '/app' },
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
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);
  const dom = context.GeminiBridgeDOM;

  // Regression: Chinese "低 — 快速、高效" contains "高" in description; "high" MUST pick "高 — 超级详尽"
  const res = await dom.switchThinkingLevel('high');
  assert.equal(res.ok, true);
  assert.equal(res.switched, true);
  assert.ok(clicked.includes('高 — 超级详尽'), 'high must click 高 — 超级详尽, got: ' + JSON.stringify(clicked));
  assert.ok(!clicked.includes('低 — 快速、高效'), 'high must never mis-click 低 — 快速、高效');
  assert.equal(dom.getActiveThinkingLevel(), '高');

  // Preferred matchers
  assert.equal(dom.modelMatchesPreferred('Neon', 'neon'), true);
  assert.equal(dom.modelMatchesPreferred('Hydrogen', 'Neon'), false);
  assert.equal(dom.thinkingMatchesPreferred('', 'high'), false);
  assert.equal(dom.thinkingMatchesPreferred('高', 'high'), true);
  assert.equal(dom.thinkingMatchesPreferred('低', 'high'), false);
}

async function testRenameConversationDedupAndVerifyRetry() {
  let menuOpen = false;
  let renameDialogOpen = false;
  let currentTitle = '代码审查';
  let confirmCount = 0;
  let injectedOverwrite = false;

  const rowLink = makeElement('a');
  rowLink.attrs['href'] = '/app/renlock123';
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
  moreBtn.click = () => { menuOpen = true; };
  moreBtn.dispatchEvent = () => true;

  rowContainer.querySelectorAll = (sel) => {
    if (sel.includes('a[href*="/app/"]')) return [rowLink];
    if (sel.includes('button')) return [moreBtn];
    return [];
  };

  const renameMenuItem = makeElement('button');
  renameMenuItem.attrs['role'] = 'menuitem';
  renameMenuItem.innerText = '重命名';
  renameMenuItem.textContent = '重命名';
  renameMenuItem.click = () => {
    menuOpen = false;
    renameDialogOpen = true;
    renameInput.isConnected = true;
    renameInput.style.display = '';
  };

  const renameDialog = makeElement('div');
  renameDialog.attrs['role'] = 'dialog';
  const renameInput = makeElement('input');
  renameInput.type = 'text';
  renameInput.value = currentTitle;
  renameInput.select = () => {};
  const renameConfirmBtn = makeElement('button');
  renameConfirmBtn.innerText = '保存';
  renameConfirmBtn.textContent = '保存';
  renameConfirmBtn.click = () => {
    confirmCount += 1;
    currentTitle = renameInput.value;
    renameDialogOpen = false;
    renameInput.isConnected = false;
    // Simulate Gemini async native auto-title RPC overwriting the title once after our first rename
    if (confirmCount === 2 && !injectedOverwrite) {
      injectedOverwrite = true;
      setTimeout(() => { currentTitle = '代码审查'; }, 10);
    }
  };
  renameDialog.querySelectorAll = (sel) => {
    if (sel.includes('input')) return [renameInput];
    if (sel.includes('button')) return [renameConfirmBtn];
    return [];
  };

  const context = {
    chrome: { runtime: { onMessage: { addListener() {} }, sendMessage: () => Promise.resolve() } },
    window: { getComputedStyle: (el) => el.style },
    document: {
      body: makeElement('body'),
      querySelectorAll(sel) {
        if (sel.includes('a[href*="/app/"]')) return [rowLink];
        if (sel.includes('[role="menuitem"]') || sel.includes('mat-menu-item')) {
          return menuOpen ? [renameMenuItem] : [];
        }
        if (sel.includes('input')) return renameDialogOpen ? [renameInput] : [];
        if (sel.includes('[role="dialog"]') || sel.includes('mat-dialog-container')) {
          return renameDialogOpen ? [renameDialog] : [];
        }
        return [];
      },
      querySelector() { return null; },
    },
    location: { href: 'https://gemini.google.com/app/renlock123', pathname: '/app/renlock123' },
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
    __GEMINI_BRIDGE_DISABLE_POLL__: true,
  };
  vm.runInNewContext(source, context);
  const dom = context.GeminiBridgeDOM;

  // 1) Prefix dedup: native stripped '代码审查' must become '【代码审查】', NOT '【代码审查】 代码审查'
  const rDedup = await dom.renameConversation({ conversationId: 'renlock123', prefix: '【代码审查】' });
  assert.equal(rDedup.ok, true);
  assert.equal(rDedup.title, '【代码审查】');
  assert.equal(currentTitle, '【代码审查】');

  // 2) Full explicit title + verifyAfterMs retry when async native RPC overwrites title
  const targetFull = '【代码审查】验证侧栏完整保留括号与主题词';
  const rRetry = await dom.renameConversation({
    conversationId: 'renlock123',
    title: targetFull,
    verifyAfterMs: 60,
  });
  assert.equal(injectedOverwrite, true, 'precondition: async overwrite branch must have triggered');
  assert.equal(rRetry.ok, true);
  assert.equal(rRetry.retried, true, 'rename must retry after detecting async title overwrite');
  assert.equal(currentTitle, targetFull);

  // 3) Prefix dedup with trailing topic: '代码审查 架构评审' -> '【代码审查】 架构评审'
  currentTitle = '代码审查 架构评审';
  const rDedupTail = await dom.renameConversation({ conversationId: 'renlock123', prefix: '【代码审查】' });
  assert.equal(rDedupTail.ok, true);
  assert.equal(rDedupTail.title, '【代码审查】 架构评审');
  assert.equal(currentTitle, '【代码审查】 架构评审');

  // 4) Placeholder title falls back to bare prefix instead of '【代码审查】 New chat'
  currentTitle = 'New chat';
  const rPlaceholder = await dom.renameConversation({ conversationId: 'renlock123', prefix: '【代码审查】' });
  assert.equal(rPlaceholder.ok, true);
  assert.equal(rPlaceholder.title, '【代码审查】');
  assert.equal(currentTitle, '【代码审查】');

  // 5) Tight bracketed title (no separator after '】') must skip idempotently under same prefix
  currentTitle = '【代码审查】验证侧栏完整保留括号与主题词';
  const rTightSkip = await dom.renameConversation({ conversationId: 'renlock123', prefix: '【代码审查】' });
  assert.equal(rTightSkip.ok, true);
  assert.equal(rTightSkip.skipped, true, 'tight bracketed prefix must skip without double prefix');
  assert.equal(rTightSkip.title, '【代码审查】验证侧栏完整保留括号与主题词');

  // 6) Stuck confirm dialog must return ok:false instead of silent ok:true
  currentTitle = '旧标题';
  renameConfirmBtn.click = () => { /* intentionally keep dialog open */ };
  const rStuck = await dom.renameConversation({ conversationId: 'renlock123', title: '【代码审查】卡住测试' });
  assert.equal(rStuck.ok, false, 'dialog that stays open after confirm must fail');

  // 7) New Gemini sidebar wraps actions-menu-button inside <gem-icon-button> under opacity:0 hover container
  renameConfirmBtn.click = () => {
    currentTitle = renameInput.value;
    renameDialogOpen = false;
    renameInput.isConnected = false;
  };
  const hoverWrap = makeElement('div');
  hoverWrap.style.opacity = '0';
  const gemIconWrapper = makeElement('gem-icon-button');
  gemIconWrapper.attrs['data-test-id'] = 'actions-menu-button';
  gemIconWrapper.parentElement = hoverWrap;
  let outerClicked = false;
  let innerClicked = false;
  gemIconWrapper.click = () => { outerClicked = true; };
  const innerMenuBtn = makeElement('button');
  innerMenuBtn.attrs['aria-label'] = '“旧标题”的更多选项';
  innerMenuBtn.parentElement = gemIconWrapper;
  innerMenuBtn.click = () => { innerClicked = true; menuOpen = true; };
  innerMenuBtn.dispatchEvent = () => true;
  gemIconWrapper.querySelector = (sel) => (sel === 'button' ? innerMenuBtn : null);
  gemIconWrapper.querySelectorAll = (sel) => (sel.includes('button') ? [innerMenuBtn] : []);
  rowContainer.querySelectorAll = (sel) => {
    if (sel.includes('a[href*="/app/"]')) return [rowLink];
    if (sel === '[data-test-id="actions-menu-button"] button') return [innerMenuBtn];
    if (sel.includes('actions-menu-button')) return [gemIconWrapper];
    if (sel.includes('button')) return [innerMenuBtn];
    return [];
  };
  currentTitle = '旧标题';
  const rUnwrap = await dom.renameConversation({
    conversationId: 'renlock123',
    title: '【代码审查】解包按钮测试',
  });
  assert.equal(outerClicked, false, 'must not click outer <gem-icon-button> wrapper');
  assert.equal(innerClicked, true, 'must unwrap and click inner <button> despite opacity:0 hover container');
  assert.equal(rUnwrap.ok, true);
  assert.equal(currentTitle, '【代码审查】解包按钮测试');
}

(async () => {
  await testEarlyCancelBeforeSend();
  await testLateReflowBeforeTurnDone();
  await testConversationLifecycleDom();
  await testModeSwitchAndRollbackFailFast();
  testSidebarSilentDisconnectHealth();
  await testInsertTextAtCursorPastePreference();
  testChatModeIgnoresSidebarLabels();
  await testTaskSubmitAckAcceptsClearedComposer();
  testDismissTakeABreakDialog();
  testEmitHealthDismissTakeABreak();
  await testThinkingLevelChineseMatchAndPreferredMatchers();
  await testRenameConversationDedupAndVerifyRetry();
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
