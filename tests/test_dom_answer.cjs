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

(async () => {
  await testEarlyCancelBeforeSend();
  await testLateReflowBeforeTurnDone();
  await testConversationLifecycleDom();
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
