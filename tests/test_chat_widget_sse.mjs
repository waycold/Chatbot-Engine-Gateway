import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WIDGET_PATH = path.resolve(__dirname, '../frontend/chat-widget.js');
const WIDGET_SOURCE = fs.readFileSync(WIDGET_PATH, 'utf8');

function loadChatWidgetClass(mockFetch) {
  let registeredClass = null;

  class MockHTMLElement {}

  const windowObj = {
    location: { origin: 'http://localhost:8000' },
  };

  const documentObj = {
    currentScript: null,
    addEventListener() {},
    querySelector() {
      return null;
    },
    createElement() {
      const bubble = { innerHTML: '' };
      return {
        className: '',
        id: '',
        innerHTML: '',
        querySelector(selector) {
          if (selector === '.msg-bubble') return bubble;
          return null;
        },
        _bubble: bubble,
      };
    },
  };

  const customElementsObj = {
    get() {
      return undefined;
    },
    define(name, cls) {
      if (name === 'ai-chat-widget') {
        registeredClass = cls;
      }
    },
  };

  const storage = new Map();
  const sessionStorageObj = {
    getItem(key) {
      return storage.has(key) ? storage.get(key) : null;
    },
    setItem(key, value) {
      storage.set(key, String(value));
    },
    removeItem(key) {
      storage.delete(key);
    },
  };

  const context = {
    window: windowObj,
    document: documentObj,
    HTMLElement: MockHTMLElement,
    customElements: customElementsObj,
    sessionStorage: sessionStorageObj,
    AbortController,
    TextDecoder,
    fetch: mockFetch,
    console,
    Date,
    Math,
    JSON,
    setTimeout,
    clearTimeout,
  };

  vm.runInNewContext(WIDGET_SOURCE, context, { filename: 'frontend/chat-widget.js' });

  if (!registeredClass) {
    throw new Error('Failed to capture AiChatWidgetElement from frontend/chat-widget.js');
  }

  return registeredClass;
}

function createWidgetInstance(WidgetClass, userText = 'Hello?') {
  const input = { value: userText, style: { height: '' } };
  const sendBtn = { disabled: false };
  const typingIndicator = { style: { display: '' } };
  const abortBtn = { style: { display: '' } };
  const appendedRows = [];
  const windowBody = {
    appendChild(row) {
      appendedRows.push(row);
    },
  };

  const widget = Object.create(WidgetClass.prototype);
  widget.activeAgent = 'ecommerce';
  widget.sessionId = 's1';
  widget.apiUrl = 'http://localhost:8000';
  widget.messages = [];
  widget.isStreaming = false;
  widget.abortController = null;
  widget._appendMessageToDOM = () => {};
  widget._saveSessionMessages = () => {};
  widget._scrollToBottom = () => {};
  widget.shadowRoot = {
    querySelector(selector) {
      switch (selector) {
        case '#widget-input':
          return input;
        case '#btn-send':
          return sendBtn;
        case '#window-body':
          return windowBody;
        case '#typing-indicator':
          return typingIndicator;
        case '#btn-abort':
          return abortBtn;
        default:
          return null;
      }
    },
  };

  return { widget, appendedRows, sendBtn, typingIndicator, abortBtn };
}

function createSseResponse(chunks) {
  const encoder = new TextEncoder();
  let reads = 0;

  const body = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });

  const origGetReader = body.getReader.bind(body);
  body.getReader = () => {
    const reader = origGetReader();
    const origRead = reader.read.bind(reader);
    reader.read = async () => {
      reads += 1;
      return origRead();
    };
    return reader;
  };

  return {
    response: {
      ok: true,
      status: 200,
      headers: {
        get(name) {
          return name.toLowerCase() === 'content-type' ? 'text/event-stream; charset=utf-8' : null;
        },
      },
      body,
    },
    getReadCount: () => reads,
  };
}

test('ignores tool_start/tool_end SSE frames and renders only streamed tokens', async () => {
  const payload = [
    'event: tool_start',
    'data: {"tool":"semantic_catalog_search","label":"Searching catalog...","agent_id":"ecommerce","session_id":"s1"}',
    '',
    'event: tool_end',
    'data: {"tool":"semantic_catalog_search","ok":true,"agent_id":"ecommerce","session_id":"s1"}',
    '',
    'data: {"token":"Hello ","agent_id":"ecommerce","session_id":"s1","done":false}',
    '',
    'data: {"token":"world","agent_id":"ecommerce","session_id":"s1","done":false}',
    '',
    'data: {"token":"","agent_id":"ecommerce","session_id":"s1","done":true,"metadata":{}}',
    '',
    'data: [DONE]',
    '',
  ].join('\n');

  const { response } = createSseResponse([payload]);
  const WidgetClass = loadChatWidgetClass(async () => response);
  const { widget, appendedRows, sendBtn, typingIndicator, abortBtn } = createWidgetInstance(WidgetClass);

  await widget._handleSend();

  const assistantMsg = widget.messages[widget.messages.length - 1];
  const bubbleHtml = appendedRows[0]._bubble.innerHTML;

  assert.equal(assistantMsg.content, 'Hello world');
  assert.match(bubbleHtml, /Hello world/);
  assert.doesNotMatch(bubbleHtml, /event:/i);
  assert.doesNotMatch(bubbleHtml, /tool_start/);
  assert.doesNotMatch(bubbleHtml, /tool_end/);
  assert.doesNotMatch(bubbleHtml, /semantic_catalog_search/);
  assert.doesNotMatch(bubbleHtml, /cursor-caret/);
  assert.equal(sendBtn.disabled, false);
  assert.equal(typingIndicator.style.display, 'none');
  assert.equal(abortBtn.style.display, 'none');
});

test('handles mid-stream SSE error event cleanly instead of leaking frame', async () => {
  const payload = [
    'event: error',
    'data: {"error":"Rate limit exceeded","status_code":429,"done":true}',
    '',
  ].join('\n');

  const { response } = createSseResponse([payload]);
  const WidgetClass = loadChatWidgetClass(async () => response);
  const { widget, appendedRows } = createWidgetInstance(WidgetClass);

  await widget._handleSend();

  const assistantMsg = widget.messages[widget.messages.length - 1];
  const bubbleHtml = appendedRows[0]._bubble.innerHTML;

  assert.match(assistantMsg.content, /Rate limit exceeded/);
  assert.match(assistantMsg.content, /Connection error/i);
  assert.match(bubbleHtml, /Rate limit exceeded/);
  assert.doesNotMatch(bubbleHtml, /event:\s*error/i);
});

test('handles CRLF, chunk boundary splits, id/retry/comments, and stops outer loop on [DONE]', async () => {
  const chunks = [
    ': keep-alive comment\r\n',
    'id: 42\r\nretry: 3000\r\n',
    'event: tool_',
    'start\r\ndata: {"tool":"lookup","label":"Looking up"}\r\n\r\n',
    'event: tool_end\r\ndata: {"tool":"lookup","ok":true}\r\n\r\n',
    'data: {"tok',
    'en":"Split "}\r\n\r\n',
    'data: {"token":"message"}\r\n\r\n',
    'data: [DONE]\r\n\r\n',
    'data: {"token":"SHOULD_NOT_APPEAR"}\r\n\r\n',
  ];

  const { response } = createSseResponse(chunks);
  const WidgetClass = loadChatWidgetClass(async () => response);
  const { widget, appendedRows } = createWidgetInstance(WidgetClass);

  await widget._handleSend();

  const assistantMsg = widget.messages[widget.messages.length - 1];
  const bubbleHtml = appendedRows[0]._bubble.innerHTML;

  assert.equal(assistantMsg.content, 'Split message');
  assert.match(bubbleHtml, /Split message/);
  assert.doesNotMatch(bubbleHtml, /id:\s*42/);
  assert.doesNotMatch(bubbleHtml, /retry:\s*3000/);
  assert.doesNotMatch(bubbleHtml, /keep-alive/);
  assert.doesNotMatch(bubbleHtml, /tool_start/);
  assert.doesNotMatch(bubbleHtml, /tool_end/);
  assert.doesNotMatch(bubbleHtml, /lookup/);
  assert.doesNotMatch(bubbleHtml, /SHOULD_NOT_APPEAR/);
});

test('handles plain-text SSE error event cleanly', async () => {
  const payload = [
    'event: error',
    'data: Upstream gateway timeout',
    '',
  ].join('\n');

  const { response } = createSseResponse([payload]);
  const WidgetClass = loadChatWidgetClass(async () => response);
  const { widget, appendedRows } = createWidgetInstance(WidgetClass);

  await widget._handleSend();

  const assistantMsg = widget.messages[widget.messages.length - 1];
  const bubbleHtml = appendedRows[0]._bubble.innerHTML;

  assert.match(assistantMsg.content, /Upstream gateway timeout/);
  assert.match(bubbleHtml, /Upstream gateway timeout/);
  assert.doesNotMatch(bubbleHtml, /event:\s*error/i);
});

test('breaks outer while loop cleanly when [DONE] arrives in an earlier chunk', async () => {
  const chunks = [
    'data: {"token":"First"}\n\n',
    'data: [DONE]\n\n',
    'data: {"token":"Second"}\n\n',
  ];

  const { response, getReadCount } = createSseResponse(chunks);
  const WidgetClass = loadChatWidgetClass(async () => response);
  const { widget } = createWidgetInstance(WidgetClass);

  await widget._handleSend();

  const assistantMsg = widget.messages[widget.messages.length - 1];
  assert.equal(assistantMsg.content, 'First');
  assert.equal(getReadCount(), 2);
});
