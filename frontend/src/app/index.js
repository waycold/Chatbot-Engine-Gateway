/**
 * AI Agent Gateway - Full Application Controller
 * Refactored to share `agents.js`, `markdown.js`, `sanitizer.js`, and `sse.js`
 * with the drop-in Shadow DOM widget.
 */
import { AGENTS, DEFAULT_AGENT_ID, getAgent, normalizeAgentId } from '../shared/agents.js';
import { renderMarkdownInto, tableToMarkdown } from '../shared/markdown.js';
import { escapeHtml } from '../shared/sanitizer.js';
import { consumeSseStream } from '../shared/sse.js';

const APP_KPI_CLASSES = {
  base: 'kpi-badge',
  up: 'kpi-badge-up',
  down: 'kpi-badge-down',
  neutral: 'kpi-badge-neutral'
};

const APP_MARKDOWN_OPTIONS = {
  includeTableToolbar: true,
  kpiKeywords: true,
  kpiClasses: APP_KPI_CLASSES,
  copyLabelClass: 'copy-label',
  copyLabelText: 'Copy code'
};

class ChatbotApp {
  constructor() {
    this.apiBaseUrl = (localStorage.getItem('ai_gateway_api_url') || 'http://localhost:8000').replace(/\/$/, '');
    this.streamMode = localStorage.getItem('ai_gateway_stream_mode') || 'sse';
    this.activeAgent = normalizeAgentId(localStorage.getItem('ai_gateway_active_agent') || DEFAULT_AGENT_ID);
    localStorage.setItem('ai_gateway_active_agent', this.activeAgent);
    this.sessionId = this._initSessionId();

    this.messages = [];
    this.isStreaming = false;
    this.isConnected = false;
    this.abortController = null;
    this._healthCheckTimer = null;
    this._rafId = null;
    this._pendingRender = null;
    this.currentModel = 'gemini-3.7-flash';

    this.metrics = {
      latencyMs: 0,
      tokensCount: 0,
      speedTokensPerSec: 0
    };

    this._cacheDom();
    this._init();
  }

  _initSessionId() {
    let sid = sessionStorage.getItem('ai_gateway_session_id') || localStorage.getItem('ai_gateway_session_id');
    if (!sid) {
      sid = 'sess_' + Math.random().toString(36).substring(2, 10) + Date.now().toString(36);
      sessionStorage.setItem('ai_gateway_session_id', sid);
      localStorage.setItem('ai_gateway_session_id', sid);
    }
    return sid;
  }

  _generateNewSessionId() {
    const newSid = 'sess_' + Math.random().toString(36).substring(2, 10) + Date.now().toString(36);
    this.sessionId = newSid;
    sessionStorage.setItem('ai_gateway_session_id', newSid);
    localStorage.setItem('ai_gateway_session_id', newSid);
    this._updateSessionUI();
    return newSid;
  }

  _cacheDom() {
    this.dom = {
      app: document.getElementById('app'),
      navTabs: document.getElementById('nav-tabs'),
      agentSelectContainer: document.getElementById('agent-select-container'),
      agentTrigger: document.getElementById('agent-trigger'),
      activeAgentIcon: document.getElementById('active-agent-icon'),
      activeAgentName: document.getElementById('active-agent-name'),
      activeAgentDesc: document.getElementById('active-agent-desc'),
      agentOptions: document.getElementById('agent-options'),
      statusBadge: document.getElementById('connection-status-badge'),
      statusDot: document.getElementById('status-dot'),
      statusLabel: document.getElementById('status-label'),
      btnNewChat: document.getElementById('btn-new-chat'),
      btnExportChat: document.getElementById('btn-export-chat'),
      btnOpenSettings: document.getElementById('btn-open-settings'),

      metricsBar: document.getElementById('metrics-bar'),
      metricLatency: document.getElementById('metric-latency'),
      metricTokens: document.getElementById('metric-tokens'),
      metricSpeed: document.getElementById('metric-speed'),
      metricModel: document.getElementById('metric-model'),
      metricSseStatus: document.getElementById('metric-sse-status'),
      ssePulseDot: document.getElementById('sse-pulse-dot'),
      btnQuickReset: document.getElementById('btn-quick-reset'),

      analyticsQuickStrip: document.getElementById('analytics-quick-strip'),
      quickAnalyticsChips: document.getElementById('quick-analytics-chips'),

      chatScrollContainer: document.getElementById('chat-scroll-container'),
      welcomeScreen: document.getElementById('welcome-screen'),
      welcomeAvatar: document.getElementById('welcome-avatar'),
      welcomeTitle: document.getElementById('welcome-title'),
      welcomeSubtitle: document.getElementById('welcome-subtitle'),
      startersGrid: document.getElementById('starters-grid'),
      messagesContainer: document.getElementById('messages-container'),
      toolStatusIndicator: document.getElementById('tool-status-indicator'),
      toolStatusText: document.getElementById('tool-status-text'),
      typingIndicator: document.getElementById('typing-indicator'),
      typingAvatar: document.getElementById('typing-avatar'),
      btnScrollBottom: document.getElementById('btn-scroll-bottom'),
      scrollAnchor: document.getElementById('scroll-anchor'),

      chatForm: document.getElementById('chat-form'),
      messageInput: document.getElementById('message-input'),
      charCounter: document.getElementById('char-counter'),
      btnSend: document.getElementById('btn-send'),
      btnAbortStream: document.getElementById('btn-abort-stream'),
      footerSessionId: document.getElementById('footer-session-id'),
      sessionDisplay: document.getElementById('session-display'),

      settingsModal: document.getElementById('settings-modal'),
      btnCloseSettings: document.getElementById('btn-close-settings'),
      btnCancelSettings: document.getElementById('btn-cancel-settings'),
      btnSaveSettings: document.getElementById('btn-save-settings'),
      inputApiUrl: document.getElementById('input-api-url'),
      btnTestConnection: document.getElementById('btn-test-connection'),
      inputSessionId: document.getElementById('input-session-id'),
      btnCopySession: document.getElementById('btn-copy-session'),
      btnRegenSession: document.getElementById('btn-regen-session'),
      btnClearLocalStorage: document.getElementById('btn-clear-local-storage'),
      radioStreamModes: document.getElementsByName('stream_mode'),

      confirmModal: document.getElementById('confirm-modal'),
      btnCloseConfirm: document.getElementById('btn-close-confirm'),
      btnCancelConfirm: document.getElementById('btn-cancel-confirm'),
      btnConfirmClear: document.getElementById('btn-confirm-clear'),

      toastContainer: document.getElementById('toast-container')
    };
  }

  _init() {
    this._updateAgentUI();
    this._updateSessionUI();
    this._updateMetricsUI();
    this._loadStoredMessages();
    this._bindEvents();
    this._checkHealth();

    this._healthCheckTimer = setInterval(() => this._checkHealth(), 30000);
    window.addEventListener('focus', () => this._checkHealth());
  }

  _bindEvents() {
    const { dom } = this;

    // 1. Navbar Tabs Click
    dom.navTabs?.addEventListener('click', (e) => {
      const tab = e.target.closest('.nav-tab');
      if (tab?.dataset.agent && tab.dataset.agent !== this.activeAgent) {
        this.setAgent(tab.dataset.agent);
      }
    });

    // 2. Mobile Dropdown Selector Toggle (WAI-ARIA APG combobox pattern)
    if (dom.agentTrigger) {
      dom.agentTrigger.addEventListener('click', (e) => {
        e.stopPropagation();
        if (dom.agentSelectContainer.classList.contains('open')) {
          this._closeAgentDropdown();
        } else {
          this._openAgentDropdown();
        }
      });

      dom.agentTrigger.addEventListener('keydown', (e) => {
        const isOpen = dom.agentSelectContainer.classList.contains('open');
        switch (e.key) {
          case 'Enter':
          case ' ':
          case 'Spacebar':
            e.preventDefault();
            if (isOpen) {
              const highlighted = dom.agentOptions.querySelector('.option-item.highlighted');
              if (highlighted) this.setAgent(highlighted.dataset.agent);
              this._closeAgentDropdown();
            } else {
              this._openAgentDropdown();
            }
            break;
          case 'ArrowDown':
          case 'Down':
            e.preventDefault();
            if (!isOpen) this._openAgentDropdown();
            else this._moveAgentHighlight(1);
            break;
          case 'ArrowUp':
          case 'Up':
            e.preventDefault();
            if (!isOpen) this._openAgentDropdown();
            else this._moveAgentHighlight(-1);
            break;
          case 'Escape':
          case 'Esc':
            if (isOpen) {
              e.preventDefault();
              this._closeAgentDropdown();
              dom.agentTrigger.focus();
            }
            break;
          case 'Tab':
            if (isOpen) this._closeAgentDropdown();
            break;
          default:
            break;
        }
      });

      document.addEventListener('click', (e) => {
        if (dom.agentSelectContainer && !dom.agentSelectContainer.contains(e.target)) {
          this._closeAgentDropdown();
        }
      });

      dom.agentOptions.addEventListener('click', (e) => {
        const option = e.target.closest('.option-item');
        if (option) {
          this.setAgent(option.dataset.agent);
          this._closeAgentDropdown();
        }
      });
    }

    // 3. Analytics Quick Action Chips
    dom.quickAnalyticsChips?.addEventListener('click', (e) => {
      const pill = e.target.closest('.analytics-pill');
      const promptText = pill?.dataset.prompt;
      if (!promptText) return;
      if (this.activeAgent !== 'analytics') {
        this.setAgent('analytics');
      }
      dom.messageInput.value = promptText;
      this._autoResizeInput();
      dom.btnSend.disabled = false;
      this.handleSendMessage();
    });

    // 4. Quick Reset
    dom.btnQuickReset?.addEventListener('click', () => {
      this.clearConversation();
      this.showToast('Conversation reset and new session generated', 'success');
    });

    // 5. Input Handling & IME-safe Enter submit
    dom.messageInput.addEventListener('input', () => {
      this._autoResizeInput();
      dom.charCounter.textContent = `${dom.messageInput.value.length}/4000`;
      dom.btnSend.disabled = !dom.messageInput.value.trim() || this.isStreaming;
    });

    dom.messageInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        if (e.isComposing || e.keyCode === 229) return;
        if (!dom.btnSend.disabled) {
          this.handleSendMessage();
        }
      }
    });

    // 6. Form Submit
    dom.chatForm.addEventListener('submit', (e) => {
      e.preventDefault();
      this.handleSendMessage();
    });

    // 7. Abort Streaming
    dom.btnAbortStream.addEventListener('click', () => {
      if (this.abortController) {
        this.abortController.abort();
        this.showToast('Response generation cancelled', 'info');
      }
    });

    // 8. Scroll Container & Floating Scroll-To-Bottom
    dom.chatScrollContainer.addEventListener('scroll', () => {
      if (this._isNearBottom(150)) {
        dom.btnScrollBottom.classList.add('hidden');
      } else {
        dom.btnScrollBottom.classList.remove('hidden');
      }
    });

    dom.btnScrollBottom.addEventListener('click', () => {
      this.scrollToBottom(true, true);
    });

    // 9. Prompt Starters
    dom.startersGrid.addEventListener('click', (e) => {
      const chip = e.target.closest('.starter-chip');
      const prompt = chip?.dataset.prompt;
      if (!prompt) return;
      dom.messageInput.value = prompt;
      this._autoResizeInput();
      dom.btnSend.disabled = false;
      this.handleSendMessage();
    });

    // 10. Delegated Message Actions (DOM-based code/table copy, message copy, retry)
    dom.messagesContainer.addEventListener('click', (e) => {
      const copyTableBtn = e.target.closest('.btn-copy-table');
      if (copyTableBtn) {
        const table = copyTableBtn.closest('.table-wrapper')?.querySelector('table');
        const mdTable = tableToMarkdown(table);
        if (mdTable && navigator?.clipboard?.writeText) {
          navigator.clipboard.writeText(mdTable).then(() => {
            const label = copyTableBtn.querySelector('span');
            if (label) {
              const prev = label.textContent;
              label.textContent = 'Table Copied!';
              setTimeout(() => {
                label.textContent = prev;
              }, 2000);
            }
            this.showToast('Table copied to clipboard in Markdown format', 'success');
          });
        }
        return;
      }

      const copyCodeBtn = e.target.closest('.btn-copy-code');
      if (copyCodeBtn) {
        const codeText = copyCodeBtn
          .closest('.code-block-container')
          ?.querySelector('pre > code')?.textContent;
        if (codeText !== undefined && navigator?.clipboard?.writeText) {
          navigator.clipboard.writeText(codeText).then(() => {
            const label = copyCodeBtn.querySelector('.copy-label');
            if (label) {
              const prev = label.textContent;
              label.textContent = 'Copied!';
              setTimeout(() => {
                label.textContent = prev;
              }, 2000);
            }
            this.showToast('Code copied to clipboard', 'success');
          });
        }
        return;
      }

      const copyMsgBtn = e.target.closest('.btn-copy-message');
      if (copyMsgBtn) {
        const msgId = copyMsgBtn.dataset.msgId;
        const msg = this.messages.find((m) => m.id === msgId);
        if (msg && navigator?.clipboard?.writeText) {
          navigator.clipboard.writeText(msg.content).then(() => {
            this.showToast('Message copied to clipboard', 'success');
          });
        }
        return;
      }

      const retryBtn = e.target.closest('.btn-retry-message');
      if (retryBtn) {
        const failedRow = retryBtn.closest('.message-row');
        const failedMsgId = failedRow ? failedRow.id.replace(/^msg-/, '') : null;
        const failedIndex = failedMsgId ? this.messages.findIndex((m) => m.id === failedMsgId) : -1;

        let userMsgToRetry = null;
        if (failedIndex > 0 && this.messages[failedIndex - 1].role === 'user') {
          userMsgToRetry = this.messages[failedIndex - 1];
        } else {
          userMsgToRetry = [...this.messages].reverse().find((m) => m.role === 'user');
        }

        if (userMsgToRetry) {
          if (failedIndex > -1) {
            this.messages.splice(failedIndex, 1);
            this._saveStoredMessages();
          }
          failedRow?.parentNode?.removeChild(failedRow);
          this.handleSendMessage({ isRetry: true, retryUserMsg: userMsgToRetry });
        }
      }
    });

    // 11. Modals & Escape Dismissal
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (!dom.settingsModal.classList.contains('hidden')) {
        dom.settingsModal.classList.add('hidden');
        dom.btnOpenSettings?.focus();
      } else if (!dom.confirmModal.classList.contains('hidden')) {
        dom.confirmModal.classList.add('hidden');
        dom.btnNewChat?.focus();
      }
    });

    dom.btnNewChat.addEventListener('click', () => dom.confirmModal.classList.remove('hidden'));
    dom.btnCloseConfirm.addEventListener('click', () => dom.confirmModal.classList.add('hidden'));
    dom.btnCancelConfirm.addEventListener('click', () => dom.confirmModal.classList.add('hidden'));
    dom.btnConfirmClear.addEventListener('click', () => {
      this.clearConversation();
      dom.confirmModal.classList.add('hidden');
      this.showToast('New session started', 'success');
    });

    dom.btnExportChat.addEventListener('click', () => this.exportConversation());

    dom.btnOpenSettings.addEventListener('click', () => this._openSettingsModal());
    dom.btnCloseSettings.addEventListener('click', () => dom.settingsModal.classList.add('hidden'));
    dom.btnCancelSettings.addEventListener('click', () => dom.settingsModal.classList.add('hidden'));
    dom.btnSaveSettings.addEventListener('click', () => this._saveSettings());
    dom.btnTestConnection.addEventListener('click', () => this._testCustomConnection());

    dom.btnCopySession.addEventListener('click', () => {
      navigator.clipboard.writeText(this.sessionId).then(() => {
        this.showToast('Session ID copied', 'info');
      });
    });

    dom.btnRegenSession.addEventListener('click', () => {
      this._generateNewSessionId();
      dom.inputSessionId.value = this.sessionId;
      this.showToast('New Session ID generated', 'success');
    });

    dom.btnClearLocalStorage.addEventListener('click', () => {
      if (confirm('Are you sure you want to clear all local storage?')) {
        localStorage.clear();
        sessionStorage.clear();
        location.reload();
      }
    });

    dom.footerSessionId.addEventListener('click', () => {
      navigator.clipboard.writeText(this.sessionId).then(() => {
        this.showToast(`Session ID copied: ${this.sessionId}`, 'info');
      });
    });
  }

  _autoResizeInput() {
    const input = this.dom.messageInput;
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 160) + 'px';
  }

  _isNearBottom(threshold = 120) {
    const el = this.dom.chatScrollContainer;
    if (!el) return true;
    return el.scrollHeight - el.scrollTop - el.clientHeight < threshold;
  }

  scrollToBottom(smooth = true, force = false) {
    const el = this.dom.chatScrollContainer;
    if (!el) return;
    if (force || this._isNearBottom()) {
      el.scrollTo({
        top: el.scrollHeight,
        behavior: smooth ? 'smooth' : 'auto'
      });
    }
  }

  _setToolStatus(label) {
    const { toolStatusIndicator, toolStatusText } = this.dom;
    if (!toolStatusIndicator || !toolStatusText) return;
    if (label) {
      toolStatusText.textContent = String(label);
      toolStatusIndicator.classList.remove('hidden');
    } else {
      toolStatusText.textContent = '';
      toolStatusIndicator.classList.add('hidden');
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
      renderMarkdownInto(bubble, markdownText, {
        ...APP_MARKDOWN_OPTIONS,
        cursorClass: 'streaming-cursor'
      });
      if (shouldStick) this.scrollToBottom(false, true);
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

  _updateSessionUI() {
    this.dom.sessionDisplay.textContent = this.sessionId.substring(0, 14) + '...';
    this.dom.sessionDisplay.title = this.sessionId;
    if (this.dom.inputSessionId) {
      this.dom.inputSessionId.value = this.sessionId;
    }
  }

  _updateMetricsUI() {
    const { dom, metrics } = this;
    if (dom.metricLatency) {
      dom.metricLatency.textContent = metrics.latencyMs > 0 ? `${metrics.latencyMs} ms` : '-- ms';
    }
    if (dom.metricTokens) {
      dom.metricTokens.textContent = metrics.tokensCount > 0 ? `${metrics.tokensCount}` : '--';
    }
    if (dom.metricSpeed) {
      dom.metricSpeed.textContent =
        metrics.speedTokensPerSec > 0 ? `${metrics.speedTokensPerSec.toFixed(1)} tok/s` : '-- tok/s';
    }
    if (dom.metricModel) {
      dom.metricModel.textContent = this.currentModel;
    }
    if (dom.metricSseStatus) {
      dom.metricSseStatus.textContent = this.isStreaming
        ? 'Streaming...'
        : this.isConnected
          ? 'Live'
          : 'Offline';
    }
  }

  setAgent(agentId) {
    const normalized = normalizeAgentId(agentId);
    if (!AGENTS[normalized]) return;
    this.activeAgent = normalized;
    localStorage.setItem('ai_gateway_active_agent', normalized);
    this._updateAgentUI();

    if (this.messages.length === 0) {
      this._renderWelcomeScreen();
    }
    this.showToast(`Active tab: ${AGENTS[normalized].name}`, 'info');
  }

  _updateAgentUI() {
    const agent = getAgent(this.activeAgent);

    this.dom.navTabs?.querySelectorAll('.nav-tab').forEach((tab) => {
      const isMatch = tab.dataset.agent === this.activeAgent;
      tab.classList.toggle('active', isMatch);
      tab.setAttribute('aria-selected', isMatch ? 'true' : 'false');
    });

    if (this.dom.activeAgentIcon) this.dom.activeAgentIcon.textContent = agent.icon;
    if (this.dom.activeAgentName) this.dom.activeAgentName.textContent = agent.name;
    if (this.dom.activeAgentDesc) this.dom.activeAgentDesc.textContent = agent.role;
    if (this.dom.typingAvatar) this.dom.typingAvatar.textContent = agent.icon;

    this.dom.agentOptions?.querySelectorAll('.option-item').forEach((opt) => {
      const isMatch = opt.dataset.agent === this.activeAgent;
      opt.classList.toggle('active', isMatch);
      opt.setAttribute('aria-selected', isMatch ? 'true' : 'false');
    });

    this._renderWelcomeScreen();
  }

  _openAgentDropdown() {
    const { dom } = this;
    dom.agentSelectContainer.classList.add('open');
    dom.agentTrigger.setAttribute('aria-expanded', 'true');
    const options = Array.from(dom.agentOptions.querySelectorAll('.option-item'));
    const current = options.find((opt) => opt.dataset.agent === this.activeAgent) || options[0];
    if (current) this._highlightAgentOption(current);
  }

  _closeAgentDropdown() {
    const { dom } = this;
    dom.agentSelectContainer.classList.remove('open');
    dom.agentTrigger.setAttribute('aria-expanded', 'false');
    dom.agentTrigger.removeAttribute('aria-activedescendant');
    dom.agentOptions.querySelectorAll('.option-item.highlighted').forEach((opt) => {
      opt.classList.remove('highlighted');
    });
  }

  _highlightAgentOption(optionEl) {
    const { dom } = this;
    dom.agentOptions.querySelectorAll('.option-item.highlighted').forEach((opt) => {
      opt.classList.remove('highlighted');
    });
    optionEl.classList.add('highlighted');
    if (optionEl.id) dom.agentTrigger.setAttribute('aria-activedescendant', optionEl.id);
    if (typeof optionEl.scrollIntoView === 'function') {
      optionEl.scrollIntoView({ block: 'nearest' });
    }
  }

  _moveAgentHighlight(delta) {
    const options = Array.from(this.dom.agentOptions.querySelectorAll('.option-item'));
    if (options.length === 0) return;
    const currentIndex = options.findIndex((opt) => opt.classList.contains('highlighted'));
    const nextIndex =
      currentIndex === -1
        ? delta > 0
          ? 0
          : options.length - 1
        : (currentIndex + delta + options.length) % options.length;
    this._highlightAgentOption(options[nextIndex]);
  }

  _renderWelcomeScreen() {
    const agent = getAgent(this.activeAgent);
    this.dom.welcomeAvatar.textContent = agent.icon;
    this.dom.welcomeTitle.textContent = agent.welcome;
    this.dom.welcomeSubtitle.textContent = agent.welcomeSubtitle;

    this.dom.startersGrid.innerHTML = agent.starters
      .map(
        (starter) => `
      <button type="button" class="starter-chip" data-prompt="${escapeHtml(starter)}">
        <span class="starter-chip-icon" aria-hidden="true">›</span>
        <span>${escapeHtml(starter)}</span>
      </button>
    `
      )
      .join('');
  }

  _loadStoredMessages() {
    try {
      const stored = localStorage.getItem(`ai_chat_history_${this.sessionId}`);
      if (stored) {
        this.messages = JSON.parse(stored);
        this._renderMessageFeed();
      } else {
        this.dom.welcomeScreen.classList.remove('hidden');
      }
    } catch (err) {
      console.warn('Error loading chat history:', err);
      this.dom.welcomeScreen.classList.remove('hidden');
    }
  }

  _saveStoredMessages() {
    try {
      localStorage.setItem(`ai_chat_history_${this.sessionId}`, JSON.stringify(this.messages));
    } catch (err) {
      console.warn('Error persisting messages:', err);
    }
  }

  _renderMessageFeed() {
    this.dom.messagesContainer.innerHTML = '';
    if (this.messages.length === 0) {
      this.dom.welcomeScreen.classList.remove('hidden');
      return;
    }

    this.dom.welcomeScreen.classList.add('hidden');
    this.messages.forEach((msg) => this._renderMessageRow(msg));
    this.scrollToBottom(false, true);
  }

  _renderMessageRow(msg) {
    const row = document.createElement('div');
    row.className = `message-row ${msg.role}`;
    row.id = `msg-${msg.id}`;

    if (msg.role === 'user') {
      row.innerHTML = `
        <div class="message-bubble">
          <p>${escapeHtml(msg.content)}</p>
        </div>
        <div class="message-avatar user-avatar">You</div>
      `;
    } else if (msg.role === 'assistant') {
      const agent = getAgent(msg.agent_id || this.activeAgent);
      const timeFormatted = new Date(msg.timestamp || Date.now()).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit'
      });

      row.innerHTML = `
        <div class="message-avatar" aria-hidden="true">${agent.icon}</div>
        <div class="message-content-wrapper">
          <div class="message-meta-header">
            <span class="agent-badge-label">${escapeHtml(agent.name)}</span>
            <span class="message-timestamp">${timeFormatted}</span>
          </div>
          <div class="message-bubble markdown-body"></div>
          <div class="message-toolbar">
            <button type="button" class="btn-toolbar-action btn-copy-message" data-msg-id="${escapeHtml(msg.id)}" title="Copy response">
              <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
              </svg>
              <span>Copy</span>
            </button>
            ${
              msg.metadata?.tokens_used
                ? `<span class="meta-stats">${escapeHtml(msg.metadata.tokens_used)} tokens • ${escapeHtml(msg.metadata.latency_ms || '')}ms</span>`
                : ''
            }
          </div>
        </div>
      `;
      const bubble = row.querySelector('.message-bubble');
      renderMarkdownInto(bubble, msg.content, APP_MARKDOWN_OPTIONS);
    } else {
      row.innerHTML = `
        <div class="message-bubble">
          <span>${escapeHtml(msg.content)}</span>
        </div>
      `;
    }

    this.dom.messagesContainer.appendChild(row);
  }

  async _checkHealth() {
    const { statusDot, statusLabel } = this.dom;
    statusDot.className = 'status-dot status-checking';
    statusLabel.textContent = 'Verifying...';

    try {
      const response = await fetch(`${this.apiBaseUrl}/health`, {
        method: 'GET',
        headers: { Accept: 'application/json' },
        mode: 'cors'
      });

      if (response.ok) {
        const data = await response.json();
        this.isConnected = true;
        statusDot.className = 'status-dot status-online';
        statusLabel.textContent = 'Online';
        this.dom.statusBadge.title = `Connected to ${data.app_name || 'AI Gateway'} (v${data.version || '0.1.0'}) [${data.environment || 'dev'}]`;
      } else {
        throw new Error(`HTTP ${response.status}`);
      }
    } catch {
      this.isConnected = false;
      statusDot.className = 'status-dot status-offline';
      statusLabel.textContent = 'Offline';
      this.dom.statusBadge.title = `No connection to ${this.apiBaseUrl}. Ensure FastAPI is running.`;
    }
    this._updateMetricsUI();
  }

  async _testCustomConnection() {
    const url = this.dom.inputApiUrl.value.trim().replace(/\/$/, '');
    const btn = this.dom.btnTestConnection;
    btn.disabled = true;
    btn.textContent = 'Testing...';

    const startTime = performance.now();
    try {
      const res = await fetch(`${url}/health`, { method: 'GET', mode: 'cors' });
      const latency = Math.round(performance.now() - startTime);
      if (res.ok) {
        const data = await res.json();
        this.showToast(`Ping successful (${latency}ms): ${data.app_name || 'Gateway'} OK`, 'success');
      } else {
        throw new Error(`HTTP ${res.status}`);
      }
    } catch (err) {
      this.showToast(`Error connecting to ${url}: ${err.message}`, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Test Ping';
    }
  }

  async handleSendMessage(options = {}) {
    const { isRetry = false, retryUserMsg = null } = options;
    const text = isRetry
      ? retryUserMsg
        ? retryUserMsg.content
        : ''
      : this.dom.messageInput.value.trim();
    if (!text || this.isStreaming) return;

    if (!isRetry) {
      this.dom.messageInput.value = '';
      this.dom.charCounter.textContent = '0/4000';
      this._autoResizeInput();
    }
    this.dom.btnSend.disabled = true;
    this.dom.welcomeScreen.classList.add('hidden');

    let userMsg;
    if (isRetry && retryUserMsg) {
      userMsg = retryUserMsg;
    } else {
      userMsg = {
        id: 'msg_user_' + Date.now(),
        role: 'user',
        content: text,
        timestamp: Date.now()
      };
      this.messages.push(userMsg);
      this._renderMessageRow(userMsg);
      this.scrollToBottom(true, true);
      this._saveStoredMessages();
    }

    const assistantMsg = {
      id: 'msg_ai_' + Date.now(),
      role: 'assistant',
      agent_id: this.activeAgent,
      content: '',
      timestamp: Date.now(),
      metadata: {}
    };
    this.messages.push(assistantMsg);

    const row = document.createElement('div');
    row.className = 'message-row assistant';
    row.id = `msg-${assistantMsg.id}`;
    const agent = getAgent(this.activeAgent);
    const timeFormatted = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    row.innerHTML = `
      <div class="message-avatar" aria-hidden="true">${agent.icon}</div>
      <div class="message-content-wrapper">
        <div class="message-meta-header">
          <span class="agent-badge-label">${escapeHtml(agent.name)}</span>
          <span class="message-timestamp">${timeFormatted}</span>
        </div>
        <div class="message-bubble markdown-body">
          <span class="streaming-cursor" aria-hidden="true"></span>
        </div>
        <div class="message-toolbar hidden" id="toolbar-${assistantMsg.id}">
          <button type="button" class="btn-toolbar-action btn-copy-message" data-msg-id="${assistantMsg.id}" title="Copy response">
            <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
              <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
            </svg>
            <span>Copy</span>
          </button>
          <span class="meta-stats" id="stats-${assistantMsg.id}"></span>
        </div>
      </div>
    `;
    this.dom.messagesContainer.appendChild(row);
    this.scrollToBottom(true, true);
    this.dom.typingIndicator.classList.add('hidden');
    this._setToolStatus('');

    const bubble = row.querySelector('.message-bubble');
    const toolbar = row.querySelector(`#toolbar-${assistantMsg.id}`);
    const stats = row.querySelector(`#stats-${assistantMsg.id}`);

    this.isStreaming = true;
    this.dom.btnAbortStream.classList.remove('hidden');
    this.abortController = new AbortController();

    const requestPayload = {
      agent_id: this.activeAgent,
      session_id: this.sessionId,
      message: text,
      stream: this.streamMode === 'sse'
    };

    const requestStartTime = performance.now();
    let firstTokenTime = null;
    let tokenCount = 0;

    this.metrics = { latencyMs: 0, tokensCount: 0, speedTokensPerSec: 0 };
    this._updateMetricsUI();

    try {
      const endpoint =
        this.streamMode === 'sse'
          ? `${this.apiBaseUrl}/api/v1/chat/stream`
          : `${this.apiBaseUrl}/api/v1/chat`;

      const response = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream, application/json'
        },
        body: JSON.stringify(requestPayload),
        signal: this.abortController.signal,
        mode: 'cors',
        credentials: 'include'
      });

      this.dom.typingIndicator.classList.add('hidden');

      if (!response.ok) {
        const errDetail = await response.text();
        throw new Error(`HTTP ${response.status}: ${errDetail || response.statusText}`);
      }

      const isSseResponse = response.headers.get('content-type')?.includes('text/event-stream');

      if (isSseResponse && response.body) {
        let accumulatedText = '';

        await consumeSseStream(response, {
          onToolStart: (data) => {
            this._setToolStatus(data?.label || 'Executing tool...');
          },
          onToolEnd: () => {
            this._setToolStatus('');
          },
          onToken: (chunk) => {
            this._setToolStatus('');
            if (firstTokenTime === null) {
              firstTokenTime = performance.now();
              this.metrics.latencyMs = Math.round(firstTokenTime - requestStartTime);
            }
            accumulatedText += chunk;
            tokenCount += 1;

            const elapsedSec = (performance.now() - (firstTokenTime || requestStartTime)) / 1000;
            this.metrics.tokensCount = tokenCount;
            if (elapsedSec > 0) {
              this.metrics.speedTokensPerSec = tokenCount / elapsedSec;
            }
            this._updateMetricsUI();

            assistantMsg.content = accumulatedText;
            this._scheduleBubbleRender(bubble, accumulatedText);
          },
          onDone: () => {
            this._setToolStatus('');
          }
        });

        this._cancelPendingRender();
        const stick = this._isNearBottom();
        assistantMsg.content = accumulatedText || 'Response completed.';
        renderMarkdownInto(bubble, assistantMsg.content, APP_MARKDOWN_OPTIONS);
        if (stick) this.scrollToBottom(false, true);
      } else {
        const data = await response.json();
        const replyText = data.message || 'Response completed.';
        assistantMsg.content = replyText;
        assistantMsg.metadata = data.metadata || {};
        renderMarkdownInto(bubble, replyText, APP_MARKDOWN_OPTIONS);

        this.metrics.latencyMs = Math.round(performance.now() - requestStartTime);
        tokenCount = replyText.split(/\s+/).length;
        this.metrics.tokensCount = tokenCount;
      }

      const totalLatency = Math.round(performance.now() - requestStartTime);
      this.metrics.latencyMs = this.metrics.latencyMs || totalLatency;
      this.metrics.tokensCount = tokenCount;
      this._updateMetricsUI();

      assistantMsg.metadata.latency_ms = totalLatency;
      if (tokenCount > 0) assistantMsg.metadata.tokens_used = tokenCount;

      if (toolbar) toolbar.classList.remove('hidden');
      if (stats) {
        stats.textContent = `${totalLatency}ms${tokenCount ? ` • ~${tokenCount} tokens` : ''}`;
      }
    } catch (err) {
      this._cancelPendingRender();
      this._setToolStatus('');
      this.dom.typingIndicator.classList.add('hidden');

      if (err.name === 'AbortError') {
        assistantMsg.content = assistantMsg.content || '*Generation stopped by user.*';
        renderMarkdownInto(bubble, assistantMsg.content, APP_MARKDOWN_OPTIONS);
      } else {
        const errorMsg = `⚠️ **Connection error with AI Gateway**:\n\`${err.message}\`\n\nVerify that the service is running at \`${this.apiBaseUrl}\` or check settings via the ⚙️ icon.`;
        assistantMsg.content = errorMsg;
        renderMarkdownInto(bubble, errorMsg, APP_MARKDOWN_OPTIONS);
        bubble.classList.add('message-bubble-error');

        const avatarEl = row.querySelector('.message-avatar');
        if (avatarEl) {
          avatarEl.classList.add('message-avatar-error');
          avatarEl.textContent = '⚠️';
        }

        const retryContainer = document.createElement('div');
        retryContainer.style.marginTop = '10px';
        retryContainer.innerHTML = `
          <button type="button" class="btn-secondary btn-retry-message" style="font-size: 12px; padding: 4px 10px;">
            🔄 Retry request
          </button>
        `;
        bubble.appendChild(retryContainer);
        this.showToast('Error getting response from agent', 'error');
      }
    } finally {
      this._cancelPendingRender();
      this._setToolStatus('');
      this.isStreaming = false;
      this.abortController = null;
      this.dom.btnAbortStream.classList.add('hidden');
      this.dom.btnSend.disabled = !this.dom.messageInput.value.trim();
      this._saveStoredMessages();
      this._updateMetricsUI();
      this.scrollToBottom();
    }
  }

  clearConversation() {
    this._cancelPendingRender();
    this.messages = [];
    this._generateNewSessionId();
    this._renderMessageFeed();
    this._saveStoredMessages();
    this.metrics = { latencyMs: 0, tokensCount: 0, speedTokensPerSec: 0 };
    this._updateMetricsUI();
  }

  exportConversation() {
    if (this.messages.length === 0) {
      this.showToast('No messages to export', 'info');
      return;
    }

    const agent = getAgent(this.activeAgent);
    let mdContent = `# Chat Transcript - AI Agent Gateway\n\n`;
    mdContent += `- **Date:** ${new Date().toLocaleString()}\n`;
    mdContent += `- **Agent:** ${agent.name} (${this.activeAgent})\n`;
    mdContent += `- **Session ID:** \`${this.sessionId}\`\n\n---\n\n`;

    this.messages.forEach((msg) => {
      const time = new Date(msg.timestamp).toLocaleTimeString();
      if (msg.role === 'user') {
        mdContent += `### 👤 User (${time})\n\n${msg.content}\n\n`;
      } else if (msg.role === 'assistant') {
        mdContent += `### 🤖 ${agent.name} (${time})\n\n${msg.content}\n\n`;
      }
    });

    const blob = new Blob([mdContent], { type: 'text/markdown;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `chat_export_${this.activeAgent}_${Date.now()}.md`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);

    this.showToast('Conversation exported as Markdown (.md)', 'success');
  }

  _openSettingsModal() {
    const { dom } = this;
    dom.inputApiUrl.value = this.apiBaseUrl;
    dom.inputSessionId.value = this.sessionId;
    dom.radioStreamModes.forEach((radio) => {
      radio.checked = radio.value === this.streamMode;
    });
    dom.settingsModal.classList.remove('hidden');
  }

  _saveSettings() {
    const { dom } = this;
    const newUrl = dom.inputApiUrl.value.trim().replace(/\/$/, '') || 'http://localhost:8000';
    this.apiBaseUrl = newUrl;
    localStorage.setItem('ai_gateway_api_url', newUrl);

    dom.radioStreamModes.forEach((radio) => {
      if (radio.checked) {
        this.streamMode = radio.value;
        localStorage.setItem('ai_gateway_stream_mode', radio.value);
      }
    });

    dom.settingsModal.classList.add('hidden');
    this._checkHealth();
    this.showToast('Settings saved successfully', 'success');
  }

  showToast(message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    const icons = { success: '✓', error: '✕', info: 'ℹ' };

    toast.innerHTML = `
      <span style="font-weight: 700;">${icons[type] || '•'}</span>
      <span>${escapeHtml(message)}</span>
    `;
    this.dom.toastContainer.appendChild(toast);

    setTimeout(() => {
      toast.style.transition = 'opacity 0.25s ease, transform 0.25s ease';
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(8px)';
      setTimeout(() => toast.remove(), 250);
    }, 3200);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  window.App = new ChatbotApp();
});
