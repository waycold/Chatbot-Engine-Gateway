/**
 * Entry point for the bundled drop-in Shadow DOM chat widget (`frontend/chat-widget.js`).
 */
import { AiChatWidgetElement } from './element.js';

// Capture currentScript synchronously at top-level evaluation time
// (it is always null inside DOMContentLoaded callbacks).
const BOOTSTRAP_SCRIPT =
  document.currentScript || document.querySelector('script[src*="chat-widget.js"]');

if (!customElements.get('ai-chat-widget')) {
  customElements.define('ai-chat-widget', AiChatWidgetElement);
}

window.AiChatWidget = {
  _instance: null,

  init(options = {}) {
    if (this._instance) return this._instance;

    let widgetEl = document.querySelector('ai-chat-widget');
    if (!widgetEl) {
      widgetEl = document.createElement('ai-chat-widget');
      if (options.apiUrl) widgetEl.setAttribute('api-url', options.apiUrl);
      if (options.defaultAgent) widgetEl.setAttribute('default-agent', options.defaultAgent);
      if (options.theme) widgetEl.setAttribute('theme', options.theme);
      if (options.lockAgent) widgetEl.setAttribute('lock-agent', 'true');
      if (options.title) widgetEl.setAttribute('title', options.title);
      if (options.subtitle) widgetEl.setAttribute('subtitle', options.subtitle);
      if (options.userKey) widgetEl.setAttribute('user-key', options.userKey);
      if (options.userToken) widgetEl.setAttribute('user-token', options.userToken);
      document.body.appendChild(widgetEl);
    }
    this._instance = widgetEl;
    return widgetEl;
  },

  open() {
    this._instance?.open();
  },
  close() {
    this._instance?.close();
  },
  setAgent(id) {
    this._instance?.setAgent(id);
  },
  setTheme(theme) {
    this._instance?.setTheme(theme);
  },
  setUserContext(ctx) {
    this._instance?.setUserContext(ctx);
  },
  sendMessage(text, agentId) {
    this._instance?.sendMessage(text, agentId);
  },
  clearSession() {
    this._instance?.clearSession();
  }
};

function autoBootstrap() {
  const autoInit = BOOTSTRAP_SCRIPT?.dataset?.autoInit !== 'false';
  if (!autoInit || document.querySelector('ai-chat-widget')) return;

  window.AiChatWidget.init({
    apiUrl: BOOTSTRAP_SCRIPT?.dataset?.apiUrl || 'http://localhost:8000',
    defaultAgent: BOOTSTRAP_SCRIPT?.dataset?.agent || 'portfolio',
    theme: BOOTSTRAP_SCRIPT?.dataset?.theme || 'dark',
    lockAgent: BOOTSTRAP_SCRIPT?.dataset?.lockAgent === 'true',
    title: BOOTSTRAP_SCRIPT?.dataset?.title || '',
    subtitle: BOOTSTRAP_SCRIPT?.dataset?.subtitle || '',
    userKey: BOOTSTRAP_SCRIPT?.dataset?.userKey || '',
    userToken: BOOTSTRAP_SCRIPT?.dataset?.userToken || ''
  });
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'interactive' || document.readyState === 'complete') {
    autoBootstrap();
  } else {
    document.addEventListener('DOMContentLoaded', autoBootstrap);
  }
}
