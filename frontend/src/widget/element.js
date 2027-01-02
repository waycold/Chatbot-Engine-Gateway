/**
 * <ai-chat-widget> Shadow DOM Custom Element.
 */
import { AGENTS, DEFAULT_AGENT_ID, getAgent, normalizeAgentId } from '../shared/agents.js';
import { renderMarkdownInto } from '../shared/markdown.js';
import { escapeHtml } from '../shared/sanitizer.js';
import { consumeSseStream } from '../shared/sse.js';
import { WIDGET_STYLES } from './styles.js';

export class AiChatWidgetElement extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });

    this.apiUrl = (this.getAttribute('api-url') || 'http://localhost:8000').replace(/\/$/, '');
    this.activeAgent = normalizeAgentId(this.getAttribute('default-agent') || DEFAULT_AGENT_ID);
    this.isLocked = this.hasAttribute('lock-agent') && this.getAttribute('lock-agent') !== 'false';
    this.customTitle = this.getAttribute('title') || '';
    this.customSubtitle = this.getAttribute('subtitle') || '';
    this.userKey = this._normalizeUserKey(this.getAttribute('user-key'));
    this.userToken = (this.getAttribute('user-token') || '').trim();
    this.isOpen = false;
    this.isStreaming = false;
    this._isGatewayConnected = false;
    this.messages = [];
    this.abortController = null;
    this.sessionId = this._getOrCreateSessionId();
    this._pingTimer = null;
    this._rafId = null;
    this._pendingRender = null;
  }

  static get observedAttributes() {
    return ['api-url', 'default-agent', 'theme', 'lock-agent', 'title', 'subtitle', 'user-key', 'user-token'];
  }

  attributeChangedCallback(name, oldValue, newValue) {
    if (oldValue === newValue) return;
    if (name === 'api-url') {
      this.apiUrl = (newValue || 'http://localhost:8000').replace(/\/$/, '');
      return;
    }
    if (name === 'default-agent' && newValue) {
      const nextAgent = normalizeAgentId(newValue);
      if (nextAgent !== this.activeAgent) {
        this.activeAgent = nextAgent;
        this._switchSessionScope();
      }
      if (this.shadowRoot?.querySelector('#header-agent-name')) {
        this._updateAgentDisplay();
      }
      return;
    }
    if (name === 'lock-agent') {
      this.isLocked = this.hasAttribute('lock-agent') && newValue !== 'false';
      this._syncLockState();
      return;
    }
    if (name === 'title') {
      this.customTitle = newValue || '';
      if (this.shadowRoot?.querySelector('#header-agent-name')) {
        this._updateAgentDisplay();
      }
      return;
    }
    if (name === 'subtitle') {
      this.customSubtitle = newValue || '';
      if (this.shadowRoot?.querySelector('#header-agent-role')) {
        this._updateAgentDisplay();
      }
      return;
    }
    if (name === 'user-key') {
      const nextKey = this._normalizeUserKey(newValue);
      if (nextKey !== this.userKey) {
        this.userKey = nextKey;
        this._switchSessionScope();
      }
      return;
    }
    if (name === 'user-token') {
      this.userToken = (newValue || '').trim();
    }
  }

  connectedCallback() {
    if (!this.hasAttribute('theme')) {
      this.setAttribute('theme', 'dark');
    }
    this._render();
    this._bindEvents();
    this._syncLockState();
    this._checkHealth();
    this._loadSessionMessages();

    this._pingTimer = setInterval(() => this._checkHealth(), 30000);
  }

  disconnectedCallback() {
    if (this._pingTimer) {
      clearInterval(this._pingTimer);
      this._pingTimer = null;
    }
    this._cancelPendingRender();
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
  }

  _getDisplayMeta(agent) {
    return {
      name: this.customTitle || agent.name,
      role: this.customSubtitle || agent.role
    };
  }

  _syncLockState() {
    const root = this.shadowRoot;
    if (!root) return;
    const selectorBtn = root.querySelector('#agent-selector-btn');
    const dropdown = root.querySelector('#agent-dropdown');
    if (selectorBtn) {
      selectorBtn.disabled = Boolean(this.isLocked);
      selectorBtn.setAttribute('aria-haspopup', this.isLocked ? 'false' : 'listbox');
      selectorBtn.title = this.isLocked ? 'Agent locked by host' : 'Switch AI agent';
    }
    if (this.isLocked && dropdown) {
      dropdown.classList.remove('open');
      selectorBtn?.classList.remove('dropdown-open');
      selectorBtn?.setAttribute('aria-expanded', 'false');
    }
  }

  // --- Session Management (sessionStorage, scoped by agent + user-key) ---
  _normalizeUserKey(raw) {
    const cleaned = String(raw || '').trim();
    return cleaned || 'anon';
  }

  _getSessionScope() {
    return `${this.activeAgent}:${this.userKey}`;
  }

  _getSessionIdStorageKey() {
    return `ai_gateway_session_id:${this._getSessionScope()}`;
  }

  _getHistoryStorageKey() {
    return `ai_chat_history_${this._getSessionScope()}_${this.sessionId}`;
  }

  _getOrCreateSessionId() {
    const storageKey = this._getSessionIdStorageKey();
    let id = sessionStorage.getItem(storageKey);
    if (!id) {
      id = 'sess_' + Math.random().toString(36).substring(2, 10) + Date.now().toString(36);
      sessionStorage.setItem(storageKey, id);
    }
    return id;
  }

  _switchSessionScope() {
    this._cancelPendingRender();
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
    this.sessionId = this._getOrCreateSessionId();
    this.messages = [];
    if (this.shadowRoot?.querySelector('#window-body')) {
      this._loadSessionMessages();
    } else {
      try {
        const saved = sessionStorage.getItem(this._getHistoryStorageKey());
        if (saved) this.messages = JSON.parse(saved);
      } catch {
        this.messages = [];
      }
    }
    const sessBtn = this.shadowRoot?.querySelector('#footer-sess-btn');
    if (sessBtn) {
      sessBtn.textContent = this.sessionId.substring(0, 14) + '...';
      sessBtn.title = this.sessionId;
    }
  }

  _loadSessionMessages() {
    try {
      const saved = sessionStorage.getItem(this._getHistoryStorageKey());
      this.messages = saved ? JSON.parse(saved) : [];
      this._renderMessagesFeed();
    } catch (e) {
      this.messages = [];
      console.warn('Could not load session history:', e);
      this._renderMessagesFeed();
    }
  }

  _saveSessionMessages() {
    try {
      sessionStorage.setItem(this._getHistoryStorageKey(), JSON.stringify(this.messages));
    } catch (e) {
      console.warn('Could not save session history:', e);
    }
  }

  // --- Health Check ---
  async _checkHealth() {
    const dot = this.shadowRoot?.querySelector('.status-indicator-dot');
    if (dot) {
      dot.className = 'status-indicator-dot checking';
      dot.title = 'Checking connection to Gateway...';
    }

    try {
      const res = await fetch(`${this.apiUrl}/health`, { method: 'GET', mode: 'cors' });
      if (res.ok) {
        const data = await res.json();
        this._isGatewayConnected = true;
        if (dot) {
          dot.className = 'status-indicator-dot online';
          dot.title = `Connected: ${data.app_name || 'AI Gateway'} (${data.version || 'v0.1.0'})`;
        }
      } else {
        throw new Error(`HTTP ${res.status}`);
      }
    } catch {
      this._isGatewayConnected = false;
      if (dot) {
        dot.className = 'status-indicator-dot offline';
        dot.title = `No connection to AI Gateway (${this.apiUrl})`;
      }
    }
  }

  // --- DOM Structure Render ---
  _render() {
    const agent = getAgent(this.activeAgent);
    const meta = this._getDisplayMeta(agent);

    this.shadowRoot.innerHTML = `
      <style>${WIDGET_STYLES}</style>

      <div class="widget-root">
        <div
          class="widget-window"
          id="widget-window"
          part="window"
          role="dialog"
          aria-modal="false"
          aria-label="AI Chat Assistant"
        >
          <div class="window-header" part="header">
            <button
              type="button"
              class="header-agent-info"
              id="agent-selector-btn"
              aria-haspopup="listbox"
              aria-expanded="false"
              aria-controls="agent-dropdown"
              title="Switch AI agent"
            >
              <div class="agent-avatar-badge" id="header-avatar" aria-hidden="true">${agent.icon}</div>
              <div class="agent-title-box">
                <div class="agent-title-row">
                  <span class="agent-title" id="header-agent-name">${escapeHtml(meta.name)}</span>
                  <svg class="agent-chevron" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                    <path d="m6 9 6 6 6-6"/>
                  </svg>
                </div>
                <span class="agent-subrole" id="header-agent-role">${escapeHtml(meta.role)}</span>
              </div>
            </button>

            <div class="agent-dropdown-menu" id="agent-dropdown" role="listbox" aria-label="Select AI agent">
              ${Object.values(AGENTS)
                .map(
                  (a) => `
                <button
                  type="button"
                  role="option"
                  aria-selected="${a.id === this.activeAgent ? 'true' : 'false'}"
                  class="agent-menu-item ${a.id === this.activeAgent ? 'active' : ''}"
                  data-agent-id="${a.id}"
                >
                  <span class="agent-menu-icon" aria-hidden="true">${a.icon}</span>
                  <div class="agent-menu-content">
                    <span class="agent-menu-name">${escapeHtml(a.name)}</span>
                    <span class="agent-menu-desc">${escapeHtml(a.desc)}</span>
                  </div>
                </button>
              `
                )
                .join('')}
            </div>

            <div class="header-controls">
              <span class="status-indicator-dot checking" title="Verifying connection" role="status" aria-label="Gateway connection status"></span>
              <button type="button" class="btn-header-action" id="btn-clear-chat" title="Clear and new session" aria-label="Clear conversation">
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>
                </svg>
              </button>
              <button type="button" class="btn-header-action" id="btn-minimize-window" title="Minimize" aria-label="Close chat window">
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="M18 6L6 18M6 6l12 12"/>
                </svg>
              </button>
            </div>
          </div>

          <div class="confirm-bar" id="confirm-bar" role="alertdialog" aria-label="Confirm clear conversation">
            <span>Start a new conversation?</span>
            <div class="confirm-bar-actions">
              <button type="button" class="btn-confirm-cancel" id="btn-cancel-clear">Cancel</button>
              <button type="button" class="btn-confirm-accept" id="btn-confirm-clear">Reset</button>
            </div>
          </div>

          <div class="window-body" id="window-body" part="body" role="log" aria-live="polite">
            ${this._getWelcomeHtml(agent)}
          </div>

          <div class="tool-status" id="tool-status" role="status" aria-live="polite">
            <span class="tool-status-dot" aria-hidden="true"></span>
            <span class="tool-status-label" id="tool-status-label"></span>
          </div>

          <div class="typing-wave" id="typing-indicator" style="display: none; margin: 0 16px 8px;" aria-label="Assistant is typing">
            <span class="typing-wave-dot"></span>
            <span class="typing-wave-dot"></span>
            <span class="typing-wave-dot"></span>
          </div>

          <div class="window-footer" part="footer">
            <div class="input-box">
              <textarea
                class="widget-textarea"
                id="widget-input"
                aria-label="Message input"
                placeholder="Type a message... (Enter to send)"
                rows="1"
                maxlength="3000"
              ></textarea>

              <button type="button" class="btn-abort-widget" id="btn-abort" style="display: none;" aria-label="Stop generating response">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="currentColor" aria-hidden="true">
                  <rect x="6" y="6" width="12" height="12" rx="2"/>
                </svg>
                <span>Stop</span>
              </button>

              <button type="button" class="btn-send-widget" id="btn-send" disabled aria-label="Send message">
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path d="m22 2-7 20-4-9-9-4Z"/>
                  <path d="M22 2 11 13"/>
                </svg>
              </button>
            </div>

            <div class="footer-credits">
              <span>AI Gateway • Streaming SSE</span>
              <span class="session-indicator" id="footer-sess-btn" title="${escapeHtml(this.sessionId)}">${escapeHtml(this.sessionId.substring(0, 14))}...</span>
            </div>
          </div>
        </div>

        <button
          type="button"
          class="widget-fab"
          id="widget-fab"
          part="fab"
          aria-expanded="false"
          aria-controls="widget-window"
          aria-label="Open AI assistant"
        >
          <span class="fab-pulse-badge" id="fab-pulse" aria-hidden="true"></span>
          <svg class="fab-icon-chat" viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>
          </svg>
          <svg class="fab-icon-close" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path d="M18 6L6 18M6 6l12 12"/>
          </svg>
        </button>
      </div>
    `;
  }

  _getWelcomeHtml(agent) {
    const meta = this._getDisplayMeta(agent);
    return `
      <div class="widget-welcome" id="widget-welcome">
        <div class="welcome-icon-box" aria-hidden="true">${agent.icon}</div>
        <h3 class="welcome-heading">${escapeHtml(meta.name)}</h3>
        <p class="welcome-text">${escapeHtml(agent.desc)}</p>
        <div class="widget-starters-list">
          ${agent.starters
            .map(
              (st) => `
            <button type="button" class="widget-starter-btn" data-starter="${escapeHtml(st)}">
              <span class="starter-bullet" aria-hidden="true">›</span>
              <span>${escapeHtml(st)}</span>
            </button>
          `
            )
            .join('')}
        </div>
      </div>
    `;
  }

  // --- Event Binding ---
  _bindEvents() {
    const root = this.shadowRoot;
    const fab = root.querySelector('#widget-fab');
    const windowEl = root.querySelector('#widget-window');
    const minimizeBtn = root.querySelector('#btn-minimize-window');
    const agentBtn = root.querySelector('#agent-selector-btn');
    const agentDropdown = root.querySelector('#agent-dropdown');
    const clearBtn = root.querySelector('#btn-clear-chat');
    const confirmBar = root.querySelector('#confirm-bar');
    const confirmCancelBtn = root.querySelector('#btn-cancel-clear');
    const confirmAcceptBtn = root.querySelector('#btn-confirm-clear');
    const input = root.querySelector('#widget-input');
    const sendBtn = root.querySelector('#btn-send');
    const abortBtn = root.querySelector('#btn-abort');
    const body = root.querySelector('#window-body');

    const closeDropdown = () => {
      agentDropdown?.classList.remove('open');
      agentBtn?.classList.remove('dropdown-open');
      agentBtn?.setAttribute('aria-expanded', 'false');
    };

    const closeWindow = () => {
      this.isOpen = false;
      fab?.classList.remove('open');
      fab?.setAttribute('aria-expanded', 'false');
      fab?.setAttribute('aria-label', 'Open AI assistant');
      windowEl?.classList.remove('visible');
      closeDropdown();
      confirmBar?.classList.remove('open');
      fab?.focus();
    };

    // FAB Toggle
    fab.addEventListener('click', () => {
      if (this.isOpen) {
        closeWindow();
        return;
      }
      this.isOpen = true;
      fab.classList.add('open');
      fab.setAttribute('aria-expanded', 'true');
      fab.setAttribute('aria-label', 'Close AI assistant');
      windowEl.classList.add('visible');
      const pulse = root.querySelector('#fab-pulse');
      if (pulse) pulse.style.display = 'none';
      setTimeout(() => input.focus(), 150);
      this._scrollToBottom(true);
    });

    // Minimize
    minimizeBtn.addEventListener('click', closeWindow);

    // Escape closes dropdown -> confirm bar -> window
    root.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (agentDropdown?.classList.contains('open')) {
        e.preventDefault();
        closeDropdown();
        agentBtn?.focus();
        return;
      }
      if (confirmBar?.classList.contains('open')) {
        e.preventDefault();
        confirmBar.classList.remove('open');
        clearBtn?.focus();
        return;
      }
      if (this.isOpen) {
        e.preventDefault();
        closeWindow();
      }
    });

    // Agent Selector dropdown
    agentBtn.addEventListener('click', (e) => {
      if (this.isLocked) return;
      e.stopPropagation();
      const willOpen = !agentDropdown.classList.contains('open');
      agentDropdown.classList.toggle('open', willOpen);
      agentBtn.classList.toggle('dropdown-open', willOpen);
      agentBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });

    // Click outside agent dropdown
    root.addEventListener('click', (e) => {
      if (!agentBtn.contains(e.target) && !agentDropdown.contains(e.target)) {
        closeDropdown();
      }
    });

    // Select Agent
    agentDropdown.querySelectorAll('.agent-menu-item').forEach((item) => {
      item.addEventListener('click', () => {
        const newAgentId = item.dataset.agentId;
        this.setAgent(newAgentId);
        closeDropdown();
        agentBtn?.focus();
      });
    });

    // Inline confirm bar replaces blocking window.confirm()
    clearBtn.addEventListener('click', () => {
      if (this.messages.length === 0) {
        this.clearSession();
        return;
      }
      confirmBar?.classList.toggle('open');
      if (confirmBar?.classList.contains('open')) {
        confirmCancelBtn?.focus();
      }
    });

    confirmCancelBtn?.addEventListener('click', () => {
      confirmBar?.classList.remove('open');
      clearBtn?.focus();
    });

    confirmAcceptBtn?.addEventListener('click', () => {
      confirmBar?.classList.remove('open');
      this.clearSession();
      input?.focus();
    });

    // Delegated clicks inside message body (starters + code copy)
    body.addEventListener('click', (e) => {
      const starterBtn = e.target.closest('.widget-starter-btn');
      if (starterBtn) {
        const text = starterBtn.dataset.starter;
        if (text) {
          input.value = text;
          this._handleSend();
        }
        return;
      }

      const copyBtn = e.target.closest('.btn-copy-code');
      if (copyBtn) {
        const codeText = copyBtn
          .closest('.code-block-container')
          ?.querySelector('pre > code')?.textContent;
        if (codeText !== undefined && navigator?.clipboard?.writeText) {
          navigator.clipboard.writeText(codeText).then(() => {
            const label = copyBtn.querySelector('.copy-text');
            if (label) {
              const old = label.textContent;
              label.textContent = 'Copied!';
              setTimeout(() => {
                label.textContent = old;
              }, 2000);
            }
          });
        }
      }
    });

    // Auto-resize textarea
    input.addEventListener('input', () => {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 120) + 'px';
      sendBtn.disabled = !input.value.trim() || this.isStreaming;
    });

    // IME-safe Enter-to-submit (Shift+Enter inserts newline)
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        if (e.isComposing || e.keyCode === 229) {
          return;
        }
        if (!sendBtn.disabled) {
          this._handleSend();
        }
      }
    });

    sendBtn.addEventListener('click', () => this._handleSend());

    abortBtn.addEventListener('click', () => {
      if (this.abortController) {
        this.abortController.abort();
        this.abortController = null;
      }
    });
  }

  _updateAgentDisplay() {
    const agent = getAgent(this.activeAgent);
    const meta = this._getDisplayMeta(agent);
    const root = this.shadowRoot;
    const avatarEl = root?.querySelector('#header-avatar');
    const nameEl = root?.querySelector('#header-agent-name');
    const roleEl = root?.querySelector('#header-agent-role');
    if (avatarEl) avatarEl.textContent = agent.icon;
    if (nameEl) nameEl.textContent = meta.name;
    if (roleEl) roleEl.textContent = meta.role;

    root?.querySelectorAll('.agent-menu-item').forEach((el) => {
      const isMatch = el.dataset.agentId === this.activeAgent;
      el.classList.toggle('active', isMatch);
      el.setAttribute('aria-selected', isMatch ? 'true' : 'false');
    });

    if (this.messages.length === 0) {
      const body = root?.querySelector('#window-body');
      if (body) body.innerHTML = this._getWelcomeHtml(agent);
    }
  }

  _isNearBottom() {
    const body = this.shadowRoot?.querySelector('#window-body');
    if (!body || typeof body.scrollHeight !== 'number' || typeof body.clientHeight !== 'number') {
      return true;
    }
    return body.scrollHeight - (body.scrollTop || 0) - body.clientHeight < 100;
  }

  _scrollToBottom(force = false) {
    const body = this.shadowRoot?.querySelector('#window-body');
    if (!body) return;
    if (force || this._isNearBottom()) {
      body.scrollTop = body.scrollHeight;
    }
  }

  _setToolStatus(label) {
    const statusEl = this.shadowRoot?.querySelector('#tool-status');
    const labelEl = this.shadowRoot?.querySelector('#tool-status-label');
    if (!statusEl || !labelEl) return;
    if (label) {
      labelEl.textContent = String(label);
      statusEl.classList.add('visible');
    } else {
      labelEl.textContent = '';
      statusEl.classList.remove('visible');
    }
  }

  _cancelPendingRender() {
    if (this._rafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._rafId);
    }
    this._rafId = null;
    this._pendingRender = null;
  }

  _scheduleBubbleRender(bubble, markdownText) {
    const shouldStick = this._isNearBottom();
    const flush = () => {
      this._rafId = null;
      this._pendingRender = null;
      renderMarkdownInto(bubble, markdownText, { cursorClass: 'cursor-caret' });
      if (shouldStick) this._scrollToBottom(true);
    };

    if (typeof requestAnimationFrame === 'function') {
      this._pendingRender = flush;
      if (this._rafId === null) {
        this._rafId = requestAnimationFrame(() => {
          const fn = this._pendingRender;
          if (fn) fn();
        });
      }
      return;
    }

    flush();
  }

  // --- Message Rendering Feed ---
  _renderMessagesFeed() {
    const body = this.shadowRoot.querySelector('#window-body');
    if (!body) return;
    if (this.messages.length === 0) {
      body.innerHTML = this._getWelcomeHtml(getAgent(this.activeAgent));
      return;
    }

    body.innerHTML = '';
    this.messages.forEach((msg) => {
      this._appendMessageToDOM(msg, false);
    });
    this._scrollToBottom(true);
  }

  _appendMessageToDOM(msg, shouldScroll = true) {
    const body = this.shadowRoot.querySelector('#window-body');
    const welcome = body.querySelector?.('#widget-welcome');
    if (welcome) welcome.remove();

    const row = document.createElement('div');
    row.className = `msg-row ${msg.role}`;
    row.id = `msg-${msg.id}`;

    if (msg.role === 'user') {
      row.innerHTML = `<div class="msg-bubble">${escapeHtml(msg.content)}</div>`;
    } else if (msg.role === 'assistant') {
      const agent = getAgent(msg.agent_id || this.activeAgent);
      row.innerHTML = `
        <div class="msg-avatar" aria-hidden="true">${agent.icon}</div>
        <div class="msg-content-wrap">
          <div class="msg-header-meta">
            <span class="agent-tag">${escapeHtml(agent.name)}</span>
            <span>${new Date(msg.timestamp || Date.now()).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
          </div>
          <div class="msg-bubble markdown-body"></div>
        </div>
      `;
      const bubble = row.querySelector('.msg-bubble');
      renderMarkdownInto(bubble, msg.content);
    } else {
      row.innerHTML = `<div class="msg-bubble">${escapeHtml(msg.content)}</div>`;
    }

    body.appendChild(row);
    if (shouldScroll) this._scrollToBottom(true);
  }

  // --- Send & SSE Streaming Pipeline ---
  async _handleSend() {
    const input = this.shadowRoot.querySelector('#widget-input');
    const sendBtn = this.shadowRoot.querySelector('#btn-send');
    const text = input.value.trim();
    if (!text || this.isStreaming) return;

    input.value = '';
    input.style.height = 'auto';
    if (sendBtn) sendBtn.disabled = true;

    const userMsg = {
      id: 'msg_' + Date.now(),
      role: 'user',
      content: text,
      timestamp: Date.now()
    };
    this.messages.push(userMsg);
    this._appendMessageToDOM(userMsg);
    this._saveSessionMessages();

    const assistantMsg = {
      id: 'msg_ai_' + Date.now(),
      role: 'assistant',
      agent_id: this.activeAgent,
      content: '',
      timestamp: Date.now()
    };
    this.messages.push(assistantMsg);

    const body = this.shadowRoot.querySelector('#window-body');
    const row = document.createElement('div');
    row.className = 'msg-row assistant';
    row.id = `msg-${assistantMsg.id}`;
    const agent = getAgent(this.activeAgent);

    row.innerHTML = `
      <div class="msg-avatar" aria-hidden="true">${agent.icon}</div>
      <div class="msg-content-wrap">
        <div class="msg-header-meta">
          <span class="agent-tag">${escapeHtml(agent.name)}</span>
          <span>${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
        </div>
        <div class="msg-bubble markdown-body"><span class="cursor-caret"></span></div>
      </div>
    `;
    body.appendChild(row);
    this._scrollToBottom(true);

    const bubble = row.querySelector('.msg-bubble');
    const typingIndicator = this.shadowRoot.querySelector('#typing-indicator');
    const abortBtn = this.shadowRoot.querySelector('#btn-abort');

    this.isStreaming = true;
    if (typingIndicator) typingIndicator.style.display = 'inline-flex';
    if (abortBtn) abortBtn.style.display = 'flex';
    this._setToolStatus('');
    this.abortController = new AbortController();

    const payload = {
      agent_id: this.activeAgent,
      session_id: this.sessionId,
      message: text,
      stream: true
    };
    if (this.userToken) {
      payload.user_token = this.userToken;
    }

    try {
      const response = await fetch(`${this.apiUrl}/api/v1/chat/stream`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream, application/json'
        },
        body: JSON.stringify(payload),
        signal: this.abortController.signal,
        credentials: 'include'
      });

      if (typingIndicator) typingIndicator.style.display = 'none';

      if (!response.ok) {
        throw new Error(`Server error: HTTP ${response.status}`);
      }

      if (response.body && response.headers.get('content-type')?.includes('text/event-stream')) {
        let accumulatedText = '';

        await consumeSseStream(response, {
          onToolStart: (data) => {
            const label = data?.label || 'Working...';
            this._setToolStatus(label);
          },
          onToolEnd: () => {
            this._setToolStatus('');
          },
          onToken: (chunk) => {
            this._setToolStatus('');
            accumulatedText += chunk;
            assistantMsg.content = accumulatedText;
            this._scheduleBubbleRender(bubble, accumulatedText);
          },
          onDone: () => {
            this._setToolStatus('');
          }
        });

        this._cancelPendingRender();
        const finalStick = this._isNearBottom();
        renderMarkdownInto(bubble, accumulatedText || 'Response completed.');
        assistantMsg.content = accumulatedText;
        if (finalStick) this._scrollToBottom(true);
      } else {
        const data = await response.json();
        const replyText = data.message || 'Response received.';
        assistantMsg.content = replyText;
        renderMarkdownInto(bubble, replyText);
      }
    } catch (err) {
      this._cancelPendingRender();
      this._setToolStatus('');
      if (typingIndicator) typingIndicator.style.display = 'none';

      if (err.name === 'AbortError') {
        renderMarkdownInto(bubble, assistantMsg.content || '*Generation stopped by user.*');
      } else {
        const errMsg = `⚠️ **Connection error**: ${err.message}. Ensure the FastAPI backend is running at \`${this.apiUrl}\`.`;
        assistantMsg.content = errMsg;
        renderMarkdownInto(bubble, errMsg);
      }
    } finally {
      this._cancelPendingRender();
      this._setToolStatus('');
      this.isStreaming = false;
      this.abortController = null;
      if (abortBtn) abortBtn.style.display = 'none';
      if (sendBtn) sendBtn.disabled = false;
      this._saveSessionMessages();
      this._scrollToBottom();
    }
  }

  // --- Public Methods ---
  open() {
    if (!this.isOpen) {
      this.isOpen = true;
      const fab = this.shadowRoot?.querySelector('#widget-fab');
      const win = this.shadowRoot?.querySelector('#widget-window');
      const pulse = this.shadowRoot?.querySelector('#fab-pulse');
      fab?.classList.add('open');
      fab?.setAttribute('aria-expanded', 'true');
      fab?.setAttribute('aria-label', 'Close AI assistant');
      win?.classList.add('visible');
      if (pulse) pulse.style.display = 'none';
      this._scrollToBottom(true);
    }
  }

  close() {
    if (this.isOpen) {
      this.isOpen = false;
      const fab = this.shadowRoot?.querySelector('#widget-fab');
      const win = this.shadowRoot?.querySelector('#widget-window');
      fab?.classList.remove('open');
      fab?.setAttribute('aria-expanded', 'false');
      fab?.setAttribute('aria-label', 'Open AI assistant');
      win?.classList.remove('visible');
    }
  }

  setAgent(agentId) {
    const normalized = normalizeAgentId(agentId);
    if (!AGENTS[normalized]) return;
    if (this.isLocked && normalized !== this.activeAgent) return;
    if (normalized !== this.activeAgent) {
      this.activeAgent = normalized;
      this._switchSessionScope();
    }
    this._updateAgentDisplay();
  }

  setUserContext({ userKey, userToken } = {}) {
    if (userToken !== undefined) {
      this.setAttribute('user-token', userToken || '');
    }
    if (userKey !== undefined) {
      this.setAttribute('user-key', this._normalizeUserKey(userKey));
    }
  }

  setTheme(theme) {
    if (theme === 'light' || theme === 'dark' || theme === 'auto') {
      this.setAttribute('theme', theme);
    }
  }

  clearSession() {
    this._cancelPendingRender();
    this.sessionId = 'sess_' + Math.random().toString(36).substring(2, 10) + Date.now().toString(36);
    sessionStorage.setItem(this._getSessionIdStorageKey(), this.sessionId);
    this.messages = [];
    this._saveSessionMessages();
    this._renderMessagesFeed();
    const sessBtn = this.shadowRoot?.querySelector('#footer-sess-btn');
    if (sessBtn) {
      sessBtn.textContent = this.sessionId.substring(0, 14) + '...';
      sessBtn.title = this.sessionId;
    }
  }

  sendMessage(text, agentId = null) {
    if (agentId && !this.isLocked) this.setAgent(agentId);
    this.open();
    const input = this.shadowRoot.querySelector('#widget-input');
    input.value = text;
    this._handleSend();
  }
}
