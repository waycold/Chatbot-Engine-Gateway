import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WIDGET_BUNDLE_PATH = path.resolve(__dirname, '../chat-widget.js');

function createWidgetDom() {
  const widgetSource = fs.readFileSync(WIDGET_BUNDLE_PATH, 'utf8');
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost:3000/',
    runScripts: 'dangerously',
    pretendToBeVisual: true
  });

  // Stub fetch so connectedCallback health checks resolve cleanly offline
  dom.window.fetch = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ status: 'ok', app_name: 'AI Gateway', version: '0.1.0' })
  });

  dom.window.eval(widgetSource);
  return dom;
}

test('bundled <ai-chat-widget> mounts cleanly in jsdom without Node.isConnected TypeError', () => {
  const dom = createWidgetDom();
  const { window } = dom;
  const { document } = window;

  assert.equal(typeof window.AiChatWidget, 'object');
  assert.equal(typeof window.AiChatWidget.init, 'function');
  assert.equal(typeof window.AiChatWidget.setTheme, 'function');

  const el = document.createElement('ai-chat-widget');
  el.setAttribute('api-url', 'http://localhost:8000');
  el.setAttribute('default-agent', 'ecommerce');
  el.setAttribute('theme', 'light');
  el.setAttribute('lock-agent', 'true');
  el.setAttribute('title', 'Store Assistant');
  el.setAttribute('subtitle', 'Catalog Support');
  document.body.appendChild(el);

  assert.ok(el.shadowRoot);
  assert.equal(el.getAttribute('theme'), 'light');
  assert.equal(el.shadowRoot.querySelector('#header-agent-name')?.textContent, 'Store Assistant');
  assert.equal(el.shadowRoot.querySelector('#header-agent-role')?.textContent, 'Catalog Support');

  const selectorBtn = el.shadowRoot.querySelector('#agent-selector-btn');
  assert.ok(selectorBtn);
  assert.equal(selectorBtn.disabled, true);

  const fab = el.shadowRoot.querySelector('#widget-fab');
  assert.equal(fab?.tagName, 'BUTTON');
  assert.equal(fab?.getAttribute('aria-controls'), 'widget-window');

  const input = el.shadowRoot.querySelector('#widget-input');
  assert.ok(input);

  // Locked widget ignores setAgent switches to other agents
  el.setAgent('portfolio');
  assert.equal(el.activeAgent, 'ecommerce');

  // Markdown rendering & XSS neutralization inside Shadow DOM
  const md = [
    '### 4. Cancelaciones',
    'Stack: `React`, `Vite`, `mermaid_graph`.',
    '<img src=x onerror=alert(1)> [bad](javascript:alert(1))'
  ].join('\n\n');

  el._appendMessageToDOM(
    { id: 'smoke_1', role: 'assistant', agent_id: 'ecommerce', content: md, timestamp: Date.now() },
    false
  );

  const bubble = el.shadowRoot.querySelector('#msg-smoke_1 .msg-bubble');
  assert.ok(bubble);
  assert.equal(bubble.querySelector('h3')?.textContent?.trim(), '4. Cancelaciones');
  const codes = Array.from(bubble.querySelectorAll('code')).map((c) => c.textContent);
  assert.deepEqual(codes, ['React', 'Vite', 'mermaid_graph']);
  assert.doesNotMatch(bubble.innerHTML, /INLINECODE/i);
  assert.equal(bubble.querySelector('img'), null);
  assert.equal(bubble.querySelector('script'), null);
  assert.equal(bubble.querySelector('[onerror]'), null);
  assert.equal(bubble.querySelector('a[href^="javascript:"]'), null);

  // Cleanup runs without throwing
  el.remove();
  dom.window.close();
});

test('widget isolates sessionId and message history per user-key and sends user_token', async () => {
  const dom = createWidgetDom();
  const { window } = dom;
  const { document } = window;

  const sentPayloads = [];
  window.fetch = async (url, init) => {
    if (String(url).endsWith('/health')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ status: 'ok', app_name: 'AI Gateway', version: '0.1.0' })
      };
    }
    sentPayloads.push(JSON.parse(init.body));
    return {
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      json: async () => ({ message: 'ok' })
    };
  };

  const el = document.createElement('ai-chat-widget');
  el.setAttribute('api-url', 'http://localhost:8000');
  el.setAttribute('default-agent', 'ecommerce');
  el.setAttribute('lock-agent', 'true');
  el.setAttribute('user-key', 'u_10');
  el.setAttribute('user-token', 'jwt-user-10');
  document.body.appendChild(el);

  try {
    const sessionA = el.sessionId;
    el.messages = [
      { id: 'm1', role: 'user', agent_id: 'ecommerce', content: 'Alice message', timestamp: Date.now() }
    ];
    el._saveSessionMessages();

    // Switch to another account in the same browser tab -> fresh sessionId & empty history
    el.setAttribute('user-key', 'u_20');
    el.setAttribute('user-token', 'jwt-user-20');
    const sessionB = el.sessionId;

    assert.notEqual(sessionB, sessionA);
    assert.equal(el.messages.length, 0);

    // Sending a message as u_20 includes user_token in request payload
    el.sendMessage('Bob question');
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(sentPayloads.length, 1);
    assert.equal(sentPayloads[0].session_id, sessionB);
    assert.equal(sentPayloads[0].user_token, 'jwt-user-20');

    // Switching back to u_10 restores Alice's session & history without Bob's messages
    el.setAttribute('user-key', 'u_10');
    el.setAttribute('user-token', 'jwt-user-10');
    assert.equal(el.sessionId, sessionA);
    assert.equal(el.messages.length, 1);
    assert.equal(el.messages[0].content, 'Alice message');
  } finally {
    el.remove();
    dom.window.close();
  }
});
