/**
 * AI Agent Gateway - Full Application Controller (Enhanced with Analytics Corporativo & Live Metrics)
 * ============================================================================
 * Vanilla ES6+ Asynchronous Single Page Application
 * Features:
 *   - Dedicated Navigation Tabs for Specialized Chats & Analytics Corporativo
 *   - Real-time Server-Sent Events (SSE) / ReadableStream token-by-token rendering
 *   - Live Performance Metrics Bar: Latency (ms), Tokens count, Speed (tok/s), Model & SSE Status
 *   - Corporate Analytics Quick Action Chips & KPI table rendering with smooth scroll
 *   - Zero-dependency custom Markdown & Code parser with table/code copy tools
 *   - Multi-agent orchestration (Portfolio, E-commerce, Analytics, General)
 *   - Session persistence & conversation management
 *   - Health monitoring & live connection status
 * ============================================================================
 */

(function () {
  'use strict';

  // --- 1. Agent Definitions & Prompt Starters ---
  const AGENT_CATALOG = {
    portfolio: {
      id: 'portfolio',
      name: 'Portfolio Agent',
      icon: '💼',
      role: 'Projects & CV',
      desc: 'Professional experience, CV, case studies, and technology stack',
      welcome: 'Welcome to Portfolio Agent',
      welcomeSubtitle: 'I can answer questions regarding projects, technologies used, case studies, and career trajectory.',
      starters: [
        'What are the most notable projects and their architectures?',
        'What technology stack do you specialize in for frontend and backend?',
        'Explain the AI microservice architecture built with FastAPI',
        'How is the real-time streaming pipeline designed with Google GenAI?'
      ]
    },
    ecommerce: {
      id: 'ecommerce',
      name: 'E-commerce Agent',
      icon: '🛍️',
      role: 'Catalog & Sales',
      desc: 'Product catalog, quotes, order support, and payment policies',
      welcome: 'Welcome to E-commerce Agent',
      welcomeSubtitle: 'Specialized assistant for product catalog, custom recommendations, quotes, and orders.',
      starters: [
        'What software solutions or services do you have available?',
        'Quote an AI chatbot integration for my business',
        'What are the accepted payment methods and warranties?',
        'Recommend the best architecture for an online store'
      ]
    },
    analytics: {
      id: 'analytics',
      name: 'Analytics Agent',
      icon: '📊',
      role: 'Corporate Analytics & KPIs',
      desc: 'Corporate metrics, business performance, conversion KPIs, and financial analysis',
      welcome: 'Corporate Analytics & Metrics Dashboard',
      welcomeSubtitle: 'Specialized analytics assistant for executive metrics, LLM inference performance, token usage, funnels, and business KPIs.',
      starters: [
        'Generate an executive summary of sales and quarterly revenue in table format',
        'Show web traffic breakdown, DAU, MAU, and average duration in a KPI table',
        'Analyze the conversion funnel (Visits -> Registration -> Cart -> Checkout)',
        'Show an API latency report (p50, p95, p99) and token consumption metrics'
      ]
    },
    general: {
      id: 'general',
      name: 'General Assistant',
      icon: '⚡',
      role: 'Multi-Agent Assistant',
      desc: 'General orchestrator, open inquiries, and comprehensive assistance',
      welcome: 'Welcome to General Assistant',
      welcomeSubtitle: 'Smart orchestrator with tool access and open-ended assistance for any inquiry.',
      starters: [
        'What agents are available and what are their capabilities?',
        'How does distributed conversation memory work with Redis?',
        'Help me write technical documentation for the gateway',
        'How do I integrate the drop-in widget into a web application?'
      ]
    }
  };

  // --- 2. Enhanced Markdown & Code Parser Engine (Zero Dependencies) ---
  class MarkdownEngine {
    static escapeHtml(str) {
      if (typeof str !== 'string') return '';
      return str
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
    }

    static render(markdownText) {
      if (!markdownText) return '';

      let text = markdownText.replace(/\r\n/g, '\n');

      // 1. Isolate and preserve fenced code blocks
      const codeBlocks = [];
      text = text.replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (match, lang, code) => {
        const placeholder = `__CODE_BLOCK_${codeBlocks.length}__`;
        codeBlocks.push({ lang: lang.trim() || 'plaintext', code });
        return placeholder;
      });

      // 2. Isolate inline code
      const inlineCodes = [];
      text = text.replace(/`([^`\n]+)`/g, (match, code) => {
        const placeholder = `__INLINE_CODE_${inlineCodes.length}__`;
        inlineCodes.push(this.escapeHtml(code));
        return placeholder;
      });

      // 3. Escape HTML in ordinary text to avoid XSS
      text = this.escapeHtml(text);

      // 4. Headers
      text = text.replace(/^### (.*$)/gim, '<h3>$1</h3>');
      text = text.replace(/^## (.*$)/gim, '<h2>$1</h2>');
      text = text.replace(/^# (.*$)/gim, '<h1>$1</h1>');

      // 5. Blockquotes
      text = text.replace(/^\> (.*$)/gim, '<blockquote>$1</blockquote>');

      // 6. Bold, Italics, Strikethrough
      text = text.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      text = text.replace(/__([^_]+)__/g, '<strong>$1</strong>');
      text = text.replace(/\*([^*]+)\*/g, '<em>$1</em>');
      text = text.replace(/_([^_]+)_/g, '<em>$1</em>');
      text = text.replace(/~~([^~]+)~~/g, '<del>$1</del>');

      // 7. Links with security attributes
      text = text.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');

      // 8. Horizontal rules
      text = text.replace(/^---$/gim, '<hr>');

      // 9. Enhanced Markdown Tables with Smooth Scroll & KPI Badge Highlighting
      text = text.replace(/((?:\|[^\n]+\|\r?\n)+)/g, (tableMatch) => {
        const lines = tableMatch.trim().split('\n').filter(l => l.trim().length > 0);
        if (lines.length < 2) return tableMatch;

        // Parse alignments
        let alignments = [];
        let cleanLines = [];

        lines.forEach(line => {
          if (line.includes('---')) {
            const alignCells = line.split('|').map(c => c.trim()).filter((c, i, arr) => i > 0 && i < arr.length - 1);
            alignments = alignCells.map(c => {
              if (c.startsWith(':') && c.endsWith(':')) return 'center';
              if (c.endsWith(':')) return 'right';
              return 'left';
            });
          } else {
            cleanLines.push(line);
          }
        });

        if (cleanLines.length === 0) return tableMatch;

        let rawTableText = this.escapeHtml(tableMatch.trim());
        let tableHtml = `
          <div class="table-wrapper">
            <div class="table-toolbar">
              <span class="table-tag">📊 Data / Metrics</span>
              <button type="button" class="btn-copy-table" data-raw-table="${rawTableText}">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                  <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                </svg>
                <span>Copy Table</span>
              </button>
            </div>
            <div class="table-scroll-container">
              <table>
        `;

        cleanLines.forEach((line, idx) => {
          const cells = line.split('|').map(c => c.trim()).filter((c, i, arr) => i > 0 && i < arr.length - 1);
          
          if (idx === 0) {
            tableHtml += '<thead><tr>';
            cells.forEach((cell, cIdx) => {
              const align = alignments[cIdx] || 'left';
              tableHtml += `<th style="text-align: ${align};">${cell}</th>`;
            });
            tableHtml += '</tr></thead><tbody>';
          } else {
            tableHtml += '<tr>';
            cells.forEach((cell, cIdx) => {
              const align = alignments[cIdx] || (/^[\$€£]?\s*[\d,.]+%?$/.test(cell) ? 'right' : 'left');
              
              // Detect KPI Positive / Negative percentages
              let formattedCell = cell;
              if (/^\+[\d,.]+%/.test(cell) || /^(Exceeded|Excellent|High|Positive|Superado|Excelente|Alto|Positivo)/i.test(cell)) {
                formattedCell = `<span class="kpi-badge kpi-badge-up">▲ ${cell}</span>`;
              } else if (/^\-[\d,.]+%/.test(cell) || /^(Low|Negative|Critical|Alert|Bajo|Negativo|Crítico|Alerta)/i.test(cell)) {
                formattedCell = `<span class="kpi-badge kpi-badge-down">▼ ${cell}</span>`;
              } else if (/\b(OK|Stable|Normal|Target|Meta|Estable)\b/i.test(cell)) {
                formattedCell = `<span class="kpi-badge kpi-badge-neutral">● ${cell}</span>`;
              }

              tableHtml += `<td style="text-align: ${align};">${formattedCell}</td>`;
            });
            tableHtml += '</tr>';
          }
        });

        tableHtml += '</tbody></table></div></div>';
        return tableHtml;
      });

      // 10. Ordered and Unordered Lists
      text = text.replace(/((?:^(?:[\*\-\+]|\d+\.) .*(?:\n|$))+)/gim, (listMatch) => {
        const isOrdered = /^\d+\./.test(listMatch.trim());
        const tag = isOrdered ? 'ol' : 'ul';
        const items = listMatch.trim().split('\n').map(item => {
          const itemText = item.replace(/^(?:[\*\-\+]|\d+\.)\s+/, '');
          return `<li>${itemText}</li>`;
        }).join('');
        return `<${tag}>${items}</${tag}>`;
      });

      // 11. Paragraphs
      const paragraphs = text.split(/\n{2,}/);
      text = paragraphs.map(p => {
        p = p.trim();
        if (!p) return '';
        if (p.startsWith('<h') || p.startsWith('<blockquote') || p.startsWith('<div') || 
            p.startsWith('<ul') || p.startsWith('<ol') || p.startsWith('<hr') || p.startsWith('__CODE_BLOCK_')) {
          return p;
        }
        return `<p>${p.replace(/\n/g, '<br>')}</p>`;
      }).join('\n');

      // 12. Restore inline codes
      inlineCodes.forEach((code, idx) => {
        text = text.replace(`__INLINE_CODE_${idx}__`, `<code>${code}</code>`);
      });

      // 13. Restore code blocks with interactive Header & Copy Button
      codeBlocks.forEach((block, idx) => {
        const escapedCode = this.escapeHtml(block.code);
        const codeBlockHtml = `
          <div class="code-block-container" data-block-id="${idx}">
            <div class="code-header">
              <span class="code-language">${block.lang}</span>
              <button type="button" class="btn-copy-code" data-raw-code="${this.escapeHtml(block.code)}">
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                  <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                </svg>
                <span class="copy-label">Copy code</span>
              </button>
            </div>
            <pre><code class="language-${block.lang}">${escapedCode}</code></pre>
          </div>
        `;
        text = text.replace(`__CODE_BLOCK_${idx}__`, codeBlockHtml);
      });

      return text;
    }
  }

  // --- 3. Main Application Class ---
  class ChatbotApp {
    constructor() {
      // Configuration & Persistent State
      this.apiBaseUrl = localStorage.getItem('ai_gateway_api_url') || 'http://localhost:8000';
      this.streamMode = localStorage.getItem('ai_gateway_stream_mode') || 'sse'; // 'sse' or 'sync'
      this.activeAgent = localStorage.getItem('ai_gateway_active_agent') || 'portfolio';
      this.sessionId = this._initSessionId();
      
      // Runtime State & Metrics
      this.messages = [];
      this.isStreaming = false;
      this.isConnected = false;
      this.abortController = null;
      this._healthCheckTimer = null;
      this.currentModel = 'gemini-3.7-flash';

      // Performance Metrics Tracking
      this.metrics = {
        latencyMs: 0,
        tokensCount: 0,
        speedTokensPerSec: 0
      };

      // DOM Elements Cache
      this._cacheDom();

      // Initialization
      this._init();
    }

    // --- Session ID Management ---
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

    // --- Cache DOM References ---
    _cacheDom() {
      this.dom = {
        app: document.getElementById('app'),
        // Header & Navigation Tabs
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

        // Live Metrics Toolbar
        metricsBar: document.getElementById('metrics-bar'),
        metricLatency: document.getElementById('metric-latency'),
        metricTokens: document.getElementById('metric-tokens'),
        metricSpeed: document.getElementById('metric-speed'),
        metricModel: document.getElementById('metric-model'),
        metricSseStatus: document.getElementById('metric-sse-status'),
        ssePulseDot: document.getElementById('sse-pulse-dot'),
        btnQuickReset: document.getElementById('btn-quick-reset'),

        // Analytics Quick Actions Strip
        analyticsQuickStrip: document.getElementById('analytics-quick-strip'),
        quickAnalyticsChips: document.getElementById('quick-analytics-chips'),
        
        // Chat Area
        chatScrollContainer: document.getElementById('chat-scroll-container'),
        welcomeScreen: document.getElementById('welcome-screen'),
        welcomeAvatar: document.getElementById('welcome-avatar'),
        welcomeTitle: document.getElementById('welcome-title'),
        welcomeSubtitle: document.getElementById('welcome-subtitle'),
        startersGrid: document.getElementById('starters-grid'),
        messagesContainer: document.getElementById('messages-container'),
        typingIndicator: document.getElementById('typing-indicator'),
        typingAvatar: document.getElementById('typing-avatar'),
        btnScrollBottom: document.getElementById('btn-scroll-bottom'),
        scrollAnchor: document.getElementById('scroll-anchor'),

        // Footer Input
        chatForm: document.getElementById('chat-form'),
        messageInput: document.getElementById('message-input'),
        charCounter: document.getElementById('char-counter'),
        btnSend: document.getElementById('btn-send'),
        btnAbortStream: document.getElementById('btn-abort-stream'),
        footerSessionId: document.getElementById('footer-session-id'),
        sessionDisplay: document.getElementById('session-display'),

        // Settings Modal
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

        // Confirm Modal
        confirmModal: document.getElementById('confirm-modal'),
        btnCloseConfirm: document.getElementById('btn-close-confirm'),
        btnCancelConfirm: document.getElementById('btn-cancel-confirm'),
        btnConfirmClear: document.getElementById('btn-confirm-clear'),

        // Toast Container
        toastContainer: document.getElementById('toast-container')
      };
    }

    // --- App Lifecycle Initialization ---
    _init() {
      this._updateAgentUI();
      this._updateSessionUI();
      this._updateMetricsUI();
      this._loadStoredMessages();
      this._bindEvents();
      this._checkHealth();

      // Check health every 30 seconds
      this._healthCheckTimer = setInterval(() => this._checkHealth(), 30000);
      
      // Ping on window focus
      window.addEventListener('focus', () => this._checkHealth());
    }

    // --- Event Listeners ---
    _bindEvents() {
      const { dom } = this;

      // 1. Navbar Tabs Click
      if (dom.navTabs) {
        dom.navTabs.addEventListener('click', (e) => {
          const tab = e.target.closest('.nav-tab');
          if (tab) {
            const agentId = tab.dataset.agent;
            if (agentId && agentId !== this.activeAgent) {
              this.setAgent(agentId);
            }
          }
        });
      }

      // 2. Mobile Dropdown Selector Toggle (mouse + full keyboard support,
      // following the WAI-ARIA APG combobox keyboard pattern: focus stays on
      // the trigger and the highlighted option is tracked via
      // aria-activedescendant plus a `.highlighted` class).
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
            case 'Spacebar': // legacy IE/Edge key name
              e.preventDefault();
              if (isOpen) {
                const highlighted = dom.agentOptions.querySelector('.option-item.highlighted');
                if (highlighted) {
                  this.setAgent(highlighted.dataset.agent);
                }
                this._closeAgentDropdown();
              } else {
                this._openAgentDropdown();
              }
              break;

            case 'ArrowDown':
            case 'Down': // legacy key name
              e.preventDefault();
              if (!isOpen) {
                this._openAgentDropdown();
              } else {
                this._moveAgentHighlight(1);
              }
              break;

            case 'ArrowUp':
            case 'Up': // legacy key name
              e.preventDefault();
              if (!isOpen) {
                this._openAgentDropdown();
              } else {
                this._moveAgentHighlight(-1);
              }
              break;

            case 'Escape':
            case 'Esc': // legacy key name
              if (isOpen) {
                e.preventDefault();
                this._closeAgentDropdown();
                dom.agentTrigger.focus();
              }
              break;

            case 'Tab':
              // Don't trap focus, but the open popup no longer applies once
              // focus is about to leave the trigger.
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

      // 3. Analytics Quick Action Chips Click
      if (dom.quickAnalyticsChips) {
        dom.quickAnalyticsChips.addEventListener('click', (e) => {
          const pill = e.target.closest('.analytics-pill');
          if (pill) {
            const promptText = pill.dataset.prompt;
            if (promptText) {
              // Ensure we are on analytics agent
              if (this.activeAgent !== 'analytics') {
                this.setAgent('analytics');
              }
              dom.messageInput.value = promptText;
              this._autoResizeInput();
              dom.btnSend.disabled = false;
              this.handleSendMessage();
            }
          }
        });
      }

      // 4. Quick Reset Button in Metrics Bar
      if (dom.btnQuickReset) {
        dom.btnQuickReset.addEventListener('click', () => {
          this.clearConversation();
          this.showToast('Conversation reset and new session generated', 'success');
        });
      }

      // 5. Input Handling & Auto-resize
      dom.messageInput.addEventListener('input', () => {
        this._autoResizeInput();
        const length = dom.messageInput.value.length;
        dom.charCounter.textContent = `${length}/4000`;
        dom.btnSend.disabled = !dom.messageInput.value.trim() || this.isStreaming;
      });

      dom.messageInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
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

      // 7. Abort Streaming Button
      dom.btnAbortStream.addEventListener('click', () => {
        if (this.abortController) {
          this.abortController.abort();
          this.showToast('Response generation cancelled', 'info');
        }
      });

      // 8. Scroll container & Floating Scroll-To-Bottom
      dom.chatScrollContainer.addEventListener('scroll', () => {
        const threshold = 150;
        const isNearBottom = dom.chatScrollContainer.scrollHeight - dom.chatScrollContainer.scrollTop - dom.chatScrollContainer.clientHeight < threshold;
        if (isNearBottom) {
          dom.btnScrollBottom.classList.add('hidden');
        } else {
          dom.btnScrollBottom.classList.remove('hidden');
        }
      });

      dom.btnScrollBottom.addEventListener('click', () => {
        this.scrollToBottom(true);
      });

      // 9. Prompt Starters Click
      dom.startersGrid.addEventListener('click', (e) => {
        const chip = e.target.closest('.starter-chip');
        if (chip) {
          const prompt = chip.dataset.prompt;
          if (prompt) {
            dom.messageInput.value = prompt;
            this._autoResizeInput();
            dom.btnSend.disabled = false;
            this.handleSendMessage();
          }
        }
      });

      // 10. Message Body Delegated Actions (Copy code, Copy table, Copy message, Retry)
      dom.messagesContainer.addEventListener('click', (e) => {
        // Copy Table Button
        const copyTableBtn = e.target.closest('.btn-copy-table');
        if (copyTableBtn) {
          const rawTable = copyTableBtn.dataset.rawTable;
          if (rawTable) {
            navigator.clipboard.writeText(rawTable).then(() => {
              const prevHtml = copyTableBtn.innerHTML;
              copyTableBtn.innerHTML = `✓ <span>Table Copied!</span>`;
              setTimeout(() => copyTableBtn.innerHTML = prevHtml, 2000);
              this.showToast('Table copied to clipboard in Markdown format', 'success');
            });
          }
          return;
        }

        // Copy Code Button
        const copyCodeBtn = e.target.closest('.btn-copy-code');
        if (copyCodeBtn) {
          const codeText = copyCodeBtn.dataset.rawCode;
          if (codeText) {
            navigator.clipboard.writeText(codeText).then(() => {
              const label = copyCodeBtn.querySelector('.copy-label');
              if (label) {
                const prev = label.textContent;
                label.textContent = 'Copied!';
                setTimeout(() => label.textContent = prev, 2000);
              }
              this.showToast('Code copied to clipboard', 'success');
            });
          }
          return;
        }

        // Copy Message Button
        const copyMsgBtn = e.target.closest('.btn-copy-message');
        if (copyMsgBtn) {
          const msgId = copyMsgBtn.dataset.msgId;
          const msg = this.messages.find(m => m.id === msgId);
          if (msg) {
            navigator.clipboard.writeText(msg.content).then(() => {
              this.showToast('Message copied to clipboard', 'success');
            });
          }
          return;
        }

        // Retry button: resend the ALREADY-RECORDED user message without
        // re-appending/re-rendering/re-persisting it (that would duplicate it
        // in this.messages / localStorage history). Also remove the failed
        // assistant/error entry (row + message) before the new attempt starts.
        const retryBtn = e.target.closest('.btn-retry-message');
        if (retryBtn) {
          const failedRow = retryBtn.closest('.message-row');
          const failedMsgId = failedRow ? failedRow.id.replace(/^msg-/, '') : null;
          const failedIndex = failedMsgId ? this.messages.findIndex(m => m.id === failedMsgId) : -1;

          let userMsgToRetry = null;
          if (failedIndex > 0 && this.messages[failedIndex - 1].role === 'user') {
            userMsgToRetry = this.messages[failedIndex - 1];
          } else {
            userMsgToRetry = [...this.messages].reverse().find(m => m.role === 'user');
          }

          if (userMsgToRetry) {
            // Remove the failed assistant/error entry so retrying doesn't
            // leave a stale error message sitting alongside the new response.
            if (failedIndex > -1) {
              this.messages.splice(failedIndex, 1);
              this._saveStoredMessages();
            }
            if (failedRow && failedRow.parentNode) {
              failedRow.parentNode.removeChild(failedRow);
            }
            this.handleSendMessage({ isRetry: true, retryUserMsg: userMsgToRetry });
          }
          return;
        }
      });

      // 11. Header Action Modals
      dom.btnNewChat.addEventListener('click', () => {
        dom.confirmModal.classList.remove('hidden');
      });

      dom.btnCloseConfirm.addEventListener('click', () => dom.confirmModal.classList.add('hidden'));
      dom.btnCancelConfirm.addEventListener('click', () => dom.confirmModal.classList.add('hidden'));

      dom.btnConfirmClear.addEventListener('click', () => {
        this.clearConversation();
        dom.confirmModal.classList.add('hidden');
        this.showToast('New session started', 'success');
      });

      // Export conversation
      dom.btnExportChat.addEventListener('click', () => {
        this.exportConversation();
      });

      // Settings Modal
      dom.btnOpenSettings.addEventListener('click', () => {
        this._openSettingsModal();
      });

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

      // Click session display in footer to copy
      dom.footerSessionId.addEventListener('click', () => {
        navigator.clipboard.writeText(this.sessionId).then(() => {
          this.showToast(`Session ID copied: ${this.sessionId}`, 'info');
        });
      });
    }

    // --- UI Helpers ---
    _autoResizeInput() {
      const input = this.dom.messageInput;
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 160) + 'px';
    }

    scrollToBottom(smooth = true) {
      const el = this.dom.chatScrollContainer;
      el.scrollTo({
        top: el.scrollHeight,
        behavior: smooth ? 'smooth' : 'auto'
      });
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
        dom.metricSpeed.textContent = metrics.speedTokensPerSec > 0 ? `${metrics.speedTokensPerSec.toFixed(1)} tok/s` : '-- tok/s';
      }
      if (dom.metricModel) {
        dom.metricModel.textContent = this.currentModel;
      }
      if (dom.metricSseStatus) {
        dom.metricSseStatus.textContent = this.isStreaming ? 'Streaming...' : (this.isConnected ? 'Live' : 'Connected');
      }
    }

    setAgent(agentId) {
      if (!AGENT_CATALOG[agentId]) return;
      this.activeAgent = agentId;
      localStorage.setItem('ai_gateway_active_agent', agentId);
      this._updateAgentUI();

      // If no conversation messages yet, update the welcome screen
      if (this.messages.length === 0) {
        this._renderWelcomeScreen();
      }

      this.showToast(`Active tab: ${AGENT_CATALOG[agentId].name}`, 'info');
    }

    _updateAgentUI() {
      const agent = AGENT_CATALOG[this.activeAgent] || AGENT_CATALOG.portfolio;
      
      // Update Top Nav Tabs active state
      if (this.dom.navTabs) {
        this.dom.navTabs.querySelectorAll('.nav-tab').forEach(tab => {
          const isMatch = tab.dataset.agent === this.activeAgent;
          tab.classList.toggle('active', isMatch);
          tab.setAttribute('aria-selected', isMatch ? 'true' : 'false');
        });
      }

      // Update mobile select display
      if (this.dom.activeAgentIcon) this.dom.activeAgentIcon.textContent = agent.icon;
      if (this.dom.activeAgentName) this.dom.activeAgentName.textContent = agent.name;
      if (this.dom.activeAgentDesc) this.dom.activeAgentDesc.textContent = agent.role;
      if (this.dom.typingAvatar) this.dom.typingAvatar.textContent = agent.icon;

      // Update dropdown options
      if (this.dom.agentOptions) {
        this.dom.agentOptions.querySelectorAll('.option-item').forEach(opt => {
          const isMatch = opt.dataset.agent === this.activeAgent;
          opt.classList.toggle('active', isMatch);
          opt.setAttribute('aria-selected', isMatch ? 'true' : 'false');
        });
      }

      this._renderWelcomeScreen();
    }

    // --- Mobile Agent Selector: keyboard-accessible open/close/highlight ---
    // (shared by both the click and keydown handlers wired in _bindEvents)
    _openAgentDropdown() {
      const { dom } = this;
      dom.agentSelectContainer.classList.add('open');
      dom.agentTrigger.setAttribute('aria-expanded', 'true');

      // Highlight the currently active agent's option (or the first option
      // as a fallback) so ArrowUp/ArrowDown has a starting point.
      const options = Array.from(dom.agentOptions.querySelectorAll('.option-item'));
      const current = options.find(opt => opt.dataset.agent === this.activeAgent) || options[0];
      if (current) this._highlightAgentOption(current);
    }

    _closeAgentDropdown() {
      const { dom } = this;
      dom.agentSelectContainer.classList.remove('open');
      dom.agentTrigger.setAttribute('aria-expanded', 'false');
      dom.agentTrigger.removeAttribute('aria-activedescendant');
      dom.agentOptions.querySelectorAll('.option-item.highlighted').forEach(opt => {
        opt.classList.remove('highlighted');
      });
    }

    _highlightAgentOption(optionEl) {
      const { dom } = this;
      dom.agentOptions.querySelectorAll('.option-item.highlighted').forEach(opt => {
        opt.classList.remove('highlighted');
      });
      optionEl.classList.add('highlighted');
      if (optionEl.id) {
        dom.agentTrigger.setAttribute('aria-activedescendant', optionEl.id);
      }
      if (typeof optionEl.scrollIntoView === 'function') {
        optionEl.scrollIntoView({ block: 'nearest' });
      }
    }

    _moveAgentHighlight(delta) {
      const { dom } = this;
      const options = Array.from(dom.agentOptions.querySelectorAll('.option-item'));
      if (options.length === 0) return;

      const currentIndex = options.findIndex(opt => opt.classList.contains('highlighted'));
      let nextIndex;
      if (currentIndex === -1) {
        nextIndex = delta > 0 ? 0 : options.length - 1;
      } else {
        nextIndex = (currentIndex + delta + options.length) % options.length;
      }
      this._highlightAgentOption(options[nextIndex]);
    }

    _renderWelcomeScreen() {
      const agent = AGENT_CATALOG[this.activeAgent] || AGENT_CATALOG.portfolio;
      this.dom.welcomeAvatar.textContent = agent.icon;
      this.dom.welcomeTitle.textContent = agent.welcome;
      this.dom.welcomeSubtitle.textContent = agent.welcomeSubtitle;

      // Render Starters
      this.dom.startersGrid.innerHTML = agent.starters.map(starter => `
        <button type="button" class="starter-chip" data-prompt="${MarkdownEngine.escapeHtml(starter)}">
          <span class="starter-chip-icon">›</span>
          <span>${starter}</span>
        </button>
      `).join('');
    }

    // --- Message History & Storage Management ---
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
      this.messages.forEach(msg => {
        this._renderMessageRow(msg);
      });
      this.scrollToBottom(false);
    }

    _renderMessageRow(msg) {
      const row = document.createElement('div');
      row.className = `message-row ${msg.role}`;
      row.id = `msg-${msg.id}`;

      if (msg.role === 'user') {
        row.innerHTML = `
          <div class="message-bubble">
            <p>${MarkdownEngine.escapeHtml(msg.content)}</p>
          </div>
          <div class="message-avatar user-avatar">You</div>
        `;
      } else if (msg.role === 'assistant') {
        const agent = AGENT_CATALOG[msg.agent_id || this.activeAgent] || AGENT_CATALOG.portfolio;
        const timeFormatted = new Date(msg.timestamp || Date.now()).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        
        row.innerHTML = `
          <div class="message-avatar">${agent.icon}</div>
          <div class="message-content-wrapper">
            <div class="message-meta-header">
              <span class="agent-badge-label">${agent.name}</span>
              <span class="message-timestamp">${timeFormatted}</span>
            </div>
            <div class="message-bubble markdown-body">
              ${MarkdownEngine.render(msg.content)}
            </div>
            <div class="message-toolbar">
              <button type="button" class="btn-toolbar-action btn-copy-message" data-msg-id="${msg.id}" title="Copy response">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                  <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
                </svg>
                <span>Copy</span>
              </button>
              ${msg.metadata?.tokens_used ? `
                <span class="meta-stats">${msg.metadata.tokens_used} tokens • ${msg.metadata.latency_ms || ''}ms</span>
              ` : ''}
            </div>
          </div>
        `;
      } else {
        // System message
        row.innerHTML = `
          <div class="message-bubble">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="12" r="10"></circle>
              <line x1="12" y1="16" x2="12" y2="12"></line>
              <line x1="12" y1="8" x2="12.01" y2="8"></line>
            </svg>
            <span>${MarkdownEngine.escapeHtml(msg.content)}</span>
          </div>
        `;
      }

      this.dom.messagesContainer.appendChild(row);
    }

    // --- Health Check Service ---
    async _checkHealth() {
      const { statusDot, statusLabel } = this.dom;
      statusDot.className = 'status-dot status-checking';
      statusLabel.textContent = 'Verifying...';

      try {
        const response = await fetch(`${this.apiBaseUrl}/health`, {
          method: 'GET',
          headers: { 'Accept': 'application/json' },
          mode: 'cors'
        });

        if (response.ok) {
          const data = await response.json();
          this.isConnected = true;
          statusDot.className = 'status-dot status-online';
          statusLabel.textContent = 'Online';
          this.dom.statusBadge.title = `Connected to ${data.app_name || 'AI Gateway'} (v${data.version || '0.1.0'}) [${data.environment || 'dev'}]`;
          this._updateMetricsUI();
        } else {
          throw new Error(`HTTP ${response.status}`);
        }
      } catch (err) {
        this.isConnected = false;
        statusDot.className = 'status-dot status-offline';
        statusLabel.textContent = 'Offline';
        this.dom.statusBadge.title = `No connection to ${this.apiBaseUrl}. Ensure FastAPI is running on localhost:8000`;
        this._updateMetricsUI();
      }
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

    // --- Send & Streaming Pipeline ---
    // `options.isRetry` + `options.retryUserMsg` let the retry flow resend an
    // already-recorded user message without appending/rendering/persisting a
    // duplicate of it (see the .btn-retry-message handler in _bindEvents).
    async handleSendMessage(options = {}) {
      const { isRetry = false, retryUserMsg = null } = options;
      const text = isRetry ? (retryUserMsg ? retryUserMsg.content : '') : this.dom.messageInput.value.trim();
      if (!text || this.isStreaming) return;

      // 1. Reset input UI (skip on retry: nothing new was typed into the input)
      if (!isRetry) {
        this.dom.messageInput.value = '';
        this.dom.charCounter.textContent = '0/4000';
        this._autoResizeInput();
      }
      this.dom.btnSend.disabled = true;

      // 2. Hide welcome screen
      this.dom.welcomeScreen.classList.add('hidden');

      // 3. Reuse the existing user message on retry; otherwise append a new one.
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
        this.scrollToBottom();
        this._saveStoredMessages();
      }

      // 4. Prepare Placeholder Assistant Message
      const assistantMsg = {
        id: 'msg_ai_' + Date.now(),
        role: 'assistant',
        agent_id: this.activeAgent,
        content: '',
        timestamp: Date.now(),
        metadata: {}
      };
      this.messages.push(assistantMsg);

      // Create streaming row in DOM
      const row = document.createElement('div');
      row.className = 'message-row assistant';
      row.id = `msg-${assistantMsg.id}`;
      const agent = AGENT_CATALOG[this.activeAgent] || AGENT_CATALOG.portfolio;
      const timeFormatted = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

      row.innerHTML = `
        <div class="message-avatar">${agent.icon}</div>
        <div class="message-content-wrapper">
          <div class="message-meta-header">
            <span class="agent-badge-label">${agent.name}</span>
            <span class="message-timestamp">${timeFormatted}</span>
          </div>
          <div class="message-bubble markdown-body">
            <span class="streaming-cursor"></span>
          </div>
          <div class="message-toolbar hidden" id="toolbar-${assistantMsg.id}">
            <button type="button" class="btn-toolbar-action btn-copy-message" data-msg-id="${assistantMsg.id}" title="Copy response">
              <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2">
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
      this.scrollToBottom();

      // Hide the global typing indicator immediately: the streaming row's own
      // in-bubble cursor (".streaming-cursor" above) is the only loading
      // affordance shown from this point until the first byte arrives, so we
      // never show both at once.
      this.dom.typingIndicator.classList.add('hidden');

      const bubble = row.querySelector('.message-bubble');
      const toolbar = row.querySelector(`#toolbar-${assistantMsg.id}`);
      const stats = row.querySelector(`#stats-${assistantMsg.id}`);

      // 5. Update streaming state & Live Metrics Tracking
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

      this.metrics.latencyMs = 0;
      this.metrics.tokensCount = 0;
      this.metrics.speedTokensPerSec = 0;
      this._updateMetricsUI();

      try {
        const endpoint = this.streamMode === 'sse' 
          ? `${this.apiBaseUrl}/api/v1/chat/stream` 
          : `${this.apiBaseUrl}/api/v1/chat`;

        const response = await fetch(endpoint, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Accept': 'text/event-stream, application/json'
          },
          body: JSON.stringify(requestPayload),
          signal: this.abortController.signal,
          mode: 'cors',
          credentials: 'include' // sends/receives the chat_session_owner cookie (history IDOR fix)
        });

        // Hide typing indicator wave once response starts
        this.dom.typingIndicator.classList.add('hidden');

        if (!response.ok) {
          const errDetail = await response.text();
          throw new Error(`HTTP ${response.status}: ${errDetail || response.statusText}`);
        }

        // 6. Handle Streaming vs Synchronous Response
        const isSseResponse = response.headers.get('content-type')?.includes('text/event-stream');

        if (isSseResponse && response.body) {
          const reader = response.body.getReader();
          const decoder = new TextDecoder('utf-8');
          let accumulatedText = '';
          let buffer = '';

          while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            if (firstTokenTime === null) {
              firstTokenTime = performance.now();
              this.metrics.latencyMs = Math.round(firstTokenTime - requestStartTime);
            }

            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop(); // save incomplete trailing line

            for (const line of lines) {
              const trimmed = line.trim();
              if (!trimmed || trimmed.startsWith(':')) continue; // Skip SSE comments

              if (trimmed.startsWith('data:')) {
                const rawData = trimmed.slice(5).trim();
                if (rawData === '[DONE]') break;

                try {
                  const parsed = JSON.parse(rawData);
                  const chunk = parsed.token || parsed.message || parsed.content || '';
                  accumulatedText += chunk;
                  tokenCount++;
                } catch {
                  // Fallback for raw string token streams
                  accumulatedText += rawData;
                  tokenCount++;
                }
              } else {
                accumulatedText += line;
                tokenCount++;
              }

              // Update Live Metrics
              const elapsedSec = (performance.now() - (firstTokenTime || requestStartTime)) / 1000;
              this.metrics.tokensCount = tokenCount;
              if (elapsedSec > 0) {
                this.metrics.speedTokensPerSec = tokenCount / elapsedSec;
              }
              this._updateMetricsUI();

              assistantMsg.content = accumulatedText;
              bubble.innerHTML = MarkdownEngine.render(accumulatedText) + '<span class="streaming-cursor"></span>';
              this.scrollToBottom();
            }
          }

          // Final flush
          assistantMsg.content = accumulatedText || 'Response completed.';
          bubble.innerHTML = MarkdownEngine.render(assistantMsg.content);

        } else {
          // Standard JSON Synchronous payload
          const data = await response.json();
          const replyText = data.message || 'Response completed.';
          assistantMsg.content = replyText;
          assistantMsg.metadata = data.metadata || {};
          bubble.innerHTML = MarkdownEngine.render(replyText);
          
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
        this.dom.typingIndicator.classList.add('hidden');
        
        if (err.name === 'AbortError') {
          assistantMsg.content = assistantMsg.content || '*Generation stopped by user.*';
          bubble.innerHTML = MarkdownEngine.render(assistantMsg.content);
        } else {
          const errorMsg = `⚠️ **Connection error with AI Gateway**:\n\`${err.message}\`\n\nVerify that the service is running at \`${this.apiBaseUrl}\` or check settings via the ⚙️ icon.`;
          assistantMsg.content = errorMsg;
          bubble.innerHTML = MarkdownEngine.render(errorMsg);
          // Distinguish connection-error bubbles from normal assistant replies
          // (distinct background/border via --status-error tokens, see styles.css).
          bubble.classList.add('message-bubble-error');

          // Swap the agent avatar for a warning icon so the row doesn't read
          // as a normal reply from the agent.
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
        this.isStreaming = false;
        this.abortController = null;
        this.dom.btnAbortStream.classList.add('hidden');
        this.dom.btnSend.disabled = !this.dom.messageInput.value.trim();
        this._saveStoredMessages();
        this._updateMetricsUI();
        this.scrollToBottom();
      }
    }

    // --- Conversation Actions ---
    clearConversation() {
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

      const agent = AGENT_CATALOG[this.activeAgent] || AGENT_CATALOG.portfolio;
      let mdContent = `# Chat Transcript - AI Agent Gateway\n\n`;
      mdContent += `- **Date:** ${new Date().toLocaleString()}\n`;
      mdContent += `- **Agent:** ${agent.name} (${this.activeAgent})\n`;
      mdContent += `- **Session ID:** \`${this.sessionId}\`\n\n---\n\n`;

      this.messages.forEach(msg => {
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

    // --- Settings Modal Actions ---
    _openSettingsModal() {
      const { dom } = this;
      dom.inputApiUrl.value = this.apiBaseUrl;
      dom.inputSessionId.value = this.sessionId;

      dom.radioStreamModes.forEach(radio => {
        radio.checked = radio.value === this.streamMode;
      });

      dom.settingsModal.classList.remove('hidden');
    }

    _saveSettings() {
      const { dom } = this;
      const newUrl = dom.inputApiUrl.value.trim().replace(/\/$/, '') || 'http://localhost:8000';
      this.apiBaseUrl = newUrl;
      localStorage.setItem('ai_gateway_api_url', newUrl);

      dom.radioStreamModes.forEach(radio => {
        if (radio.checked) {
          this.streamMode = radio.value;
          localStorage.setItem('ai_gateway_stream_mode', radio.value);
        }
      });

      dom.settingsModal.classList.add('hidden');
      this._checkHealth();
      this.showToast('Settings saved successfully', 'success');
    }

    // --- Toast Notification Manager ---
    showToast(message, type = 'info') {
      const toast = document.createElement('div');
      toast.className = `toast ${type}`;
      
      const icons = {
        success: '✓',
        error: '✕',
        info: 'ℹ'
      };

      toast.innerHTML = `
        <span style="font-weight: 700;">${icons[type] || '•'}</span>
        <span>${MarkdownEngine.escapeHtml(message)}</span>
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

  // --- 4. Bootstrap on DOM Ready ---
  document.addEventListener('DOMContentLoaded', () => {
    window.App = new ChatbotApp();
  });

})();
