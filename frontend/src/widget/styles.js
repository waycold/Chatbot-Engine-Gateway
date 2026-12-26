/**
 * Scoped Shadow DOM stylesheet for <ai-chat-widget>.
 * Supports dark (default), light (`theme="light"`), and system (`theme="auto"`)
 * themes via `--ai-widget-*` CSS custom properties.
 */

export const WIDGET_STYLES = `
  *, *::before, *::after {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }

  :host {
    --fab-size: 56px;
    --ai-widget-accent: #3b82f6;
    --ai-widget-accent-hover: #2563eb;
    --ai-widget-accent-glow: rgba(59, 130, 246, 0.35);
    --ai-widget-accent-subtle: rgba(59, 130, 246, 0.12);
    --ai-widget-bg-surface: #0f172a;
    --ai-widget-bg-panel: #111827;
    --ai-widget-bg-card: #1e293b;
    --ai-widget-bg-card-hover: #27354f;
    --ai-widget-bg-bubble-user: #1d4ed8;
    --ai-widget-bg-bubble-ai: #172033;
    --ai-widget-bg-code: #080c14;
    --ai-widget-bg-code-header: #0d121d;
    --ai-widget-bg-table: #0b111e;
    --ai-widget-border-subtle: #1e293b;
    --ai-widget-border-medium: #334155;
    --ai-widget-border-focus: #3b82f6;
    --ai-widget-text-primary: #f8fafc;
    --ai-widget-text-secondary: #94a3b8;
    --ai-widget-text-muted: #64748b;
    --ai-widget-text-code: #38bdf8;
    --ai-widget-text-code-block: #f1f5f9;
    --ai-widget-link: #60a5fa;
    --ai-widget-shadow-fab: 0 8px 24px rgba(0, 0, 0, 0.4), 0 2px 6px rgba(59, 130, 246, 0.3);
    --ai-widget-shadow-window: 0 16px 40px rgba(0, 0, 0, 0.6), 0 0 0 1px rgba(255, 255, 255, 0.08);
    --ai-widget-status-online: #10b981;
    --ai-widget-status-checking: #f59e0b;
    --ai-widget-status-offline: #ef4444;
    --ai-widget-font-sans: 'Inter', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    --ai-widget-font-mono: 'JetBrains Mono', Consolas, Monaco, monospace;
    --radius-sm: 6px;
    --radius-md: 10px;
    --radius-lg: 16px;
    --radius-full: 9999px;

    font-family: var(--ai-widget-font-sans);
    font-size: 14px;
    line-height: 1.5;
    color: var(--ai-widget-text-primary);
    position: fixed;
    bottom: 24px;
    right: 24px;
    z-index: 999999;
    pointer-events: none;
  }

  :host([theme="light"]) {
    --ai-widget-accent: #2563eb;
    --ai-widget-accent-hover: #1d4ed8;
    --ai-widget-accent-glow: rgba(37, 99, 235, 0.25);
    --ai-widget-accent-subtle: rgba(37, 99, 235, 0.08);
    --ai-widget-bg-surface: #ffffff;
    --ai-widget-bg-panel: #f8fafc;
    --ai-widget-bg-card: #f1f5f9;
    --ai-widget-bg-card-hover: #e2e8f0;
    --ai-widget-bg-bubble-user: #2563eb;
    --ai-widget-bg-bubble-ai: #ffffff;
    --ai-widget-bg-code: #0f172a;
    --ai-widget-bg-code-header: #1e293b;
    --ai-widget-bg-table: #ffffff;
    --ai-widget-border-subtle: #e2e8f0;
    --ai-widget-border-medium: #cbd5e1;
    --ai-widget-border-focus: #2563eb;
    --ai-widget-text-primary: #0f172a;
    --ai-widget-text-secondary: #475569;
    --ai-widget-text-muted: #64748b;
    --ai-widget-text-code: #0369a1;
    --ai-widget-text-code-block: #f1f5f9;
    --ai-widget-link: #1d4ed8;
    --ai-widget-shadow-fab: 0 8px 24px rgba(15, 23, 42, 0.18), 0 2px 6px rgba(37, 99, 235, 0.22);
    --ai-widget-shadow-window: 0 18px 44px rgba(15, 23, 42, 0.16), 0 0 0 1px rgba(15, 23, 42, 0.06);
  }

  @media (prefers-color-scheme: light) {
    :host([theme="auto"]) {
      --ai-widget-accent: #2563eb;
      --ai-widget-accent-hover: #1d4ed8;
      --ai-widget-accent-glow: rgba(37, 99, 235, 0.25);
      --ai-widget-accent-subtle: rgba(37, 99, 235, 0.08);
      --ai-widget-bg-surface: #ffffff;
      --ai-widget-bg-panel: #f8fafc;
      --ai-widget-bg-card: #f1f5f9;
      --ai-widget-bg-card-hover: #e2e8f0;
      --ai-widget-bg-bubble-user: #2563eb;
      --ai-widget-bg-bubble-ai: #ffffff;
      --ai-widget-bg-code: #0f172a;
      --ai-widget-bg-code-header: #1e293b;
      --ai-widget-bg-table: #ffffff;
      --ai-widget-border-subtle: #e2e8f0;
      --ai-widget-border-medium: #cbd5e1;
      --ai-widget-border-focus: #2563eb;
      --ai-widget-text-primary: #0f172a;
      --ai-widget-text-secondary: #475569;
      --ai-widget-text-muted: #64748b;
      --ai-widget-text-code: #0369a1;
      --ai-widget-text-code-block: #f1f5f9;
      --ai-widget-link: #1d4ed8;
      --ai-widget-shadow-fab: 0 8px 24px rgba(15, 23, 42, 0.18), 0 2px 6px rgba(37, 99, 235, 0.22);
      --ai-widget-shadow-window: 0 18px 44px rgba(15, 23, 42, 0.16), 0 0 0 1px rgba(15, 23, 42, 0.06);
    }
  }

  button {
    font-family: inherit;
  }

  button:focus-visible,
  textarea:focus-visible {
    outline: 2px solid var(--ai-widget-border-focus);
    outline-offset: 2px;
  }

  .widget-root {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    pointer-events: auto;
  }

  /* Floating Action Button (FAB Launcher) */
  .widget-fab {
    width: var(--fab-size);
    height: var(--fab-size);
    border-radius: 50%;
    background: linear-gradient(135deg, #1e3a8a 0%, var(--ai-widget-accent) 100%);
    border: 1px solid rgba(255, 255, 255, 0.2);
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    box-shadow: var(--ai-widget-shadow-fab);
    transition: transform 0.25s cubic-bezier(0.4, 0, 0.2, 1), box-shadow 0.25s cubic-bezier(0.4, 0, 0.2, 1);
    position: relative;
    user-select: none;
  }

  .widget-fab:hover {
    transform: scale(1.06) translateY(-2px);
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.35), 0 4px 12px var(--ai-widget-accent-glow);
  }

  .widget-fab:active {
    transform: scale(0.96);
  }

  .fab-icon-chat,
  .fab-icon-close {
    position: absolute;
    transition: opacity 0.25s cubic-bezier(0.4, 0, 0.2, 1), transform 0.25s cubic-bezier(0.4, 0, 0.2, 1);
  }

  .fab-icon-chat {
    opacity: 1;
    transform: scale(1) rotate(0deg);
  }

  .fab-icon-close {
    opacity: 0;
    transform: scale(0.6) rotate(-90deg);
  }

  .widget-fab.open .fab-icon-chat {
    opacity: 0;
    transform: scale(0.6) rotate(90deg);
  }

  .widget-fab.open .fab-icon-close {
    opacity: 1;
    transform: scale(1) rotate(0deg);
  }

  .fab-pulse-badge {
    position: absolute;
    top: -2px;
    right: -2px;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background-color: var(--ai-widget-status-online);
    border: 2px solid var(--ai-widget-bg-surface);
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.8);
  }

  /* Chat Floating Window */
  .widget-window {
    position: absolute;
    bottom: calc(var(--fab-size) + 16px);
    right: 0;
    width: 420px;
    height: 640px;
    max-width: calc(100vw - 32px);
    max-height: calc(100vh - 100px);
    background-color: var(--ai-widget-bg-panel);
    border: 1px solid var(--ai-widget-border-medium);
    border-radius: var(--radius-lg);
    box-shadow: var(--ai-widget-shadow-window);
    display: flex;
    flex-direction: column;
    overflow: hidden;
    opacity: 0;
    transform: scale(0.92) translateY(20px);
    pointer-events: none;
    transition: opacity 0.22s cubic-bezier(0.16, 1, 0.3, 1), transform 0.22s cubic-bezier(0.16, 1, 0.3, 1);
    transform-origin: bottom right;
  }

  .widget-window.visible {
    opacity: 1;
    transform: scale(1) translateY(0);
    pointer-events: auto;
  }

  /* Window Header */
  .window-header {
    background-color: var(--ai-widget-bg-surface);
    border-bottom: 1px solid var(--ai-widget-border-subtle);
    padding: 12px 14px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-shrink: 0;
    position: relative;
  }

  .header-agent-info {
    display: flex;
    align-items: center;
    gap: 10px;
    cursor: pointer;
    padding: 4px 8px;
    border: none;
    background: transparent;
    color: inherit;
    border-radius: var(--radius-md);
    transition: background-color 0.15s ease;
    min-width: 0;
    flex: 1;
    text-align: left;
  }

  .header-agent-info:not(:disabled):hover {
    background-color: var(--ai-widget-bg-card);
  }

  .header-agent-info:disabled {
    cursor: default;
  }

  .agent-avatar-badge {
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background-color: var(--ai-widget-accent-subtle);
    border: 1px solid rgba(59, 130, 246, 0.3);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 16px;
    flex-shrink: 0;
  }

  .agent-title-box {
    display: flex;
    flex-direction: column;
    text-align: left;
    min-width: 0;
    overflow: hidden;
  }

  .agent-title-row {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }

  .agent-title {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ai-widget-text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .agent-chevron {
    color: var(--ai-widget-text-muted);
    transition: transform 0.15s ease;
    flex-shrink: 0;
  }

  .header-agent-info.dropdown-open .agent-chevron {
    transform: rotate(180deg);
  }

  .header-agent-info:disabled .agent-chevron {
    display: none;
  }

  .agent-subrole {
    font-size: 11px;
    color: var(--ai-widget-text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .header-controls {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
  }

  .status-indicator-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-right: 4px;
    transition: background-color 0.2s ease;
  }

  .status-indicator-dot.online {
    background-color: var(--ai-widget-status-online);
    box-shadow: 0 0 6px rgba(16, 185, 129, 0.6);
  }

  .status-indicator-dot.checking {
    background-color: var(--ai-widget-status-checking);
    animation: statusPulse 1.2s infinite ease-in-out;
  }

  .status-indicator-dot.offline {
    background-color: var(--ai-widget-status-offline);
    box-shadow: 0 0 6px rgba(239, 68, 68, 0.6);
  }

  @keyframes statusPulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.3; transform: scale(0.8); }
  }

  .btn-header-action {
    background: transparent;
    border: none;
    color: var(--ai-widget-text-secondary);
    width: 28px;
    height: 28px;
    border-radius: var(--radius-sm);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background-color 0.15s ease, color 0.15s ease;
  }

  .btn-header-action:hover {
    background-color: var(--ai-widget-bg-card);
    color: var(--ai-widget-text-primary);
  }

  /* Non-blocking inline clear-chat confirmation bar */
  .confirm-bar {
    display: none;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 14px;
    background-color: var(--ai-widget-bg-card);
    border-bottom: 1px solid var(--ai-widget-border-medium);
    font-size: 12px;
    color: var(--ai-widget-text-primary);
    flex-shrink: 0;
  }

  .confirm-bar.open {
    display: flex;
  }

  .confirm-bar-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .btn-confirm-cancel,
  .btn-confirm-accept {
    border-radius: var(--radius-sm);
    padding: 4px 10px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    border: 1px solid var(--ai-widget-border-medium);
  }

  .btn-confirm-cancel {
    background: transparent;
    color: var(--ai-widget-text-secondary);
  }

  .btn-confirm-cancel:hover {
    color: var(--ai-widget-text-primary);
  }

  .btn-confirm-accept {
    background-color: var(--ai-widget-status-offline);
    border-color: var(--ai-widget-status-offline);
    color: #ffffff;
  }

  /* Agent Dropdown Menu inside Window */
  .agent-dropdown-menu {
    position: absolute;
    top: calc(100% + 4px);
    left: 12px;
    right: 12px;
    background-color: var(--ai-widget-bg-surface);
    border: 1px solid var(--ai-widget-border-medium);
    border-radius: var(--radius-md);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
    padding: 6px;
    z-index: 100;
    display: none;
    animation: menuFadeIn 0.15s ease-out;
  }

  .agent-dropdown-menu.open {
    display: block;
  }

  @keyframes menuFadeIn {
    from { opacity: 0; transform: translateY(-6px); }
    to { opacity: 1; transform: translateY(0); }
  }

  .agent-menu-item {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    border: none;
    background: transparent;
    color: inherit;
    text-align: left;
    border-radius: var(--radius-sm);
    cursor: pointer;
    transition: background-color 0.15s ease;
  }

  .agent-menu-item:hover {
    background-color: var(--ai-widget-bg-card);
  }

  .agent-menu-item.active {
    background-color: var(--ai-widget-accent-subtle);
  }

  .agent-menu-icon {
    font-size: 18px;
    flex-shrink: 0;
  }

  .agent-menu-content {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }

  .agent-menu-name {
    font-size: 13px;
    font-weight: 600;
    color: var(--ai-widget-text-primary);
  }

  .agent-menu-desc {
    font-size: 11px;
    color: var(--ai-widget-text-secondary);
  }

  /* Conversation Body Container */
  .window-body {
    flex: 1;
    overflow-y: auto;
    overflow-x: hidden;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 14px;
    scroll-behavior: smooth;
  }

  .window-body::-webkit-scrollbar {
    width: 5px;
  }
  .window-body::-webkit-scrollbar-track {
    background: transparent;
  }
  .window-body::-webkit-scrollbar-thumb {
    background: var(--ai-widget-border-medium);
    border-radius: 4px;
  }

  /* Welcome Hero inside Widget */
  .widget-welcome {
    text-align: center;
    padding: 16px 8px;
    animation: fadeIn 0.3s ease-out;
  }

  @keyframes fadeIn {
    from { opacity: 0; }
    to { opacity: 1; }
  }

  .welcome-icon-box {
    width: 50px;
    height: 50px;
    border-radius: 50%;
    background-color: var(--ai-widget-accent-subtle);
    border: 1px solid rgba(59, 130, 246, 0.3);
    font-size: 24px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 0 auto 12px;
  }

  .welcome-heading {
    font-size: 16px;
    font-weight: 700;
    color: var(--ai-widget-text-primary);
    margin-bottom: 6px;
  }

  .welcome-text {
    font-size: 12.5px;
    color: var(--ai-widget-text-secondary);
    line-height: 1.5;
    margin-bottom: 16px;
  }

  .widget-starters-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .widget-starter-btn {
    background-color: var(--ai-widget-bg-card);
    border: 1px solid var(--ai-widget-border-subtle);
    border-radius: var(--radius-md);
    padding: 8px 12px;
    color: var(--ai-widget-text-secondary);
    font-size: 12px;
    text-align: left;
    cursor: pointer;
    transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease, transform 0.15s ease;
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .widget-starter-btn:hover {
    background-color: var(--ai-widget-bg-card-hover);
    border-color: var(--ai-widget-border-focus);
    color: var(--ai-widget-text-primary);
    transform: translateX(2px);
  }

  .starter-bullet {
    color: var(--ai-widget-accent);
  }

  /* Message Rows */
  .msg-row {
    display: flex;
    gap: 8px;
    width: 100%;
    animation: msgIn 0.2s ease-out;
  }

  @keyframes msgIn {
    from { opacity: 0; transform: translateY(6px); }
    to { opacity: 1; transform: translateY(0); }
  }

  .msg-row.user {
    justify-content: flex-end;
  }

  .msg-row.user .msg-bubble {
    background-color: var(--ai-widget-bg-bubble-user);
    color: #ffffff;
    border-radius: var(--radius-md) var(--radius-md) 2px var(--radius-md);
    max-width: 82%;
    padding: 10px 14px;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
    font-size: 13.5px;
    line-height: 1.45;
    white-space: pre-wrap;
    word-break: break-word;
  }

  .msg-row.assistant {
    justify-content: flex-start;
  }

  .msg-avatar {
    width: 28px;
    height: 28px;
    border-radius: 50%;
    background-color: var(--ai-widget-bg-card);
    border: 1px solid var(--ai-widget-border-subtle);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 14px;
    flex-shrink: 0;
    margin-top: 2px;
  }

  .msg-content-wrap {
    display: flex;
    flex-direction: column;
    max-width: calc(100% - 36px);
    min-width: 0;
  }

  .msg-header-meta {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 3px;
    font-size: 11px;
    color: var(--ai-widget-text-muted);
  }

  .msg-header-meta .agent-tag {
    font-weight: 600;
    color: var(--ai-widget-text-primary);
  }

  .msg-row.assistant .msg-bubble {
    background-color: var(--ai-widget-bg-bubble-ai);
    border: 1px solid var(--ai-widget-border-subtle);
    border-radius: 2px var(--radius-md) var(--radius-md) var(--radius-md);
    padding: 12px 14px;
    color: var(--ai-widget-text-primary);
    font-size: 13px;
    line-height: 1.55;
    overflow-wrap: break-word;
    word-break: normal;
  }

  .msg-row.system {
    justify-content: center;
  }

  .msg-row.system .msg-bubble {
    background-color: var(--ai-widget-bg-card);
    border: 1px solid var(--ai-widget-border-subtle);
    border-radius: var(--radius-full);
    padding: 4px 12px;
    font-size: 11px;
    color: var(--ai-widget-text-secondary);
  }

  /* Markdown Typography inside Widget */
  .markdown-body > *:first-child { margin-top: 0; }
  .markdown-body > *:last-child { margin-bottom: 0; }
  .markdown-body p { margin-bottom: 8px; }
  .markdown-body h1,
  .markdown-body h2,
  .markdown-body h3,
  .markdown-body h4,
  .markdown-body h5,
  .markdown-body h6 {
    font-weight: 650;
    margin: 12px 0 6px;
    line-height: 1.3;
    color: var(--ai-widget-text-primary);
  }
  .markdown-body h1 { font-size: 16px; }
  .markdown-body h2 { font-size: 14.5px; }
  .markdown-body h3 { font-size: 13.5px; }
  .markdown-body h4 { font-size: 13px; }
  .markdown-body h5 { font-size: 12.5px; color: var(--ai-widget-text-secondary); }
  .markdown-body h6 { font-size: 12px; color: var(--ai-widget-text-muted); text-transform: uppercase; letter-spacing: 0.03em; }

  .markdown-body ul,
  .markdown-body ol {
    margin: 6px 0 8px 20px;
    padding-left: 4px;
  }
  .markdown-body ul ul,
  .markdown-body ol ol,
  .markdown-body ul ol,
  .markdown-body ol ul {
    margin: 4px 0 4px 16px;
  }
  .markdown-body li {
    margin-bottom: 4px;
  }
  .markdown-body li > p {
    margin-bottom: 4px;
  }
  .markdown-body li > p:last-child {
    margin-bottom: 0;
  }
  .markdown-body li input[type="checkbox"] {
    margin-right: 6px;
    vertical-align: middle;
    accent-color: var(--ai-widget-accent);
  }

  .markdown-body blockquote {
    border-left: 3px solid var(--ai-widget-accent);
    background-color: var(--ai-widget-accent-subtle);
    padding: 6px 10px;
    margin: 8px 0;
    border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
    color: var(--ai-widget-text-secondary);
  }
  .markdown-body blockquote > *:last-child {
    margin-bottom: 0;
  }

  .markdown-body hr {
    border: none;
    border-top: 1px solid var(--ai-widget-border-medium);
    margin: 12px 0;
  }

  .markdown-body del,
  .markdown-body s {
    opacity: 0.72;
  }

  .markdown-body a {
    color: var(--ai-widget-link);
    text-decoration: underline;
    text-underline-offset: 2px;
  }

  .markdown-body img {
    max-width: 100%;
    height: auto;
    border-radius: var(--radius-sm);
    margin: 6px 0;
  }

  .markdown-body code:not(pre code) {
    font-family: var(--ai-widget-font-mono);
    font-size: 11.5px;
    background-color: var(--ai-widget-accent-subtle);
    color: var(--ai-widget-text-code);
    padding: 1px 5px;
    border-radius: 4px;
  }

  /* Code block container */
  .code-block-container {
    margin: 10px 0;
    border-radius: var(--radius-sm);
    border: 1px solid var(--ai-widget-border-medium);
    background-color: var(--ai-widget-bg-code);
    overflow: hidden;
  }

  .code-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    background-color: var(--ai-widget-bg-code-header);
    padding: 4px 8px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  }

  .code-language {
    font-family: var(--ai-widget-font-mono);
    font-size: 10px;
    color: #94a3b8;
    text-transform: lowercase;
  }

  .btn-copy-code {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: transparent;
    border: none;
    color: #94a3b8;
    font-size: 10px;
    font-family: var(--ai-widget-font-sans);
    cursor: pointer;
    padding: 2px 6px;
    border-radius: 3px;
  }

  .btn-copy-code:hover {
    background-color: rgba(255, 255, 255, 0.1);
    color: #f8fafc;
  }

  .code-block-container pre {
    margin: 0;
    padding: 10px;
    overflow-x: auto;
  }

  .code-block-container code {
    font-family: var(--ai-widget-font-mono);
    font-size: 11.5px;
    color: var(--ai-widget-text-code-block);
    line-height: 1.45;
    white-space: pre;
  }

  .table-wrapper {
    overflow-x: auto;
    margin: 10px 0;
    border-radius: var(--radius-sm);
    border: 1px solid var(--ai-widget-border-medium);
    background-color: var(--ai-widget-bg-table);
    -webkit-overflow-scrolling: touch;
  }

  .markdown-body table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }

  .markdown-body th {
    background-color: var(--ai-widget-bg-card);
    color: var(--ai-widget-text-primary);
    padding: 8px 10px;
    font-weight: 600;
    border-bottom: 1px solid var(--ai-widget-border-medium);
    white-space: nowrap;
  }

  .markdown-body td {
    border-bottom: 1px solid var(--ai-widget-border-subtle);
    padding: 6px 10px;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }

  .markdown-body tr:last-child td {
    border-bottom: none;
  }

  .markdown-body tr:hover td {
    background-color: var(--ai-widget-accent-subtle);
  }

  .kpi-tag {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 1px 5px;
    border-radius: 3px;
    font-size: 10.5px;
    font-weight: 600;
    font-family: var(--ai-widget-font-mono);
  }
  .kpi-up { background: rgba(16, 185, 129, 0.15); color: #10b981; }
  .kpi-down { background: rgba(239, 68, 68, 0.15); color: #ef4444; }
  .kpi-neutral { background: rgba(148, 163, 184, 0.15); color: var(--ai-widget-text-secondary); }

  /* Streaming Cursor */
  .cursor-caret {
    display: inline-block;
    width: 5px;
    height: 12px;
    background-color: var(--ai-widget-accent);
    margin-left: 2px;
    vertical-align: middle;
    animation: caretBlink 0.8s infinite;
  }

  @keyframes caretBlink {
    0%, 100% { opacity: 1; }
    50% { opacity: 0; }
  }

  /* Tool Progress Status Strip (outside message bubble) */
  .tool-status {
    display: none;
    align-items: center;
    gap: 6px;
    margin: 0 16px 6px;
    padding: 5px 10px;
    border-radius: var(--radius-full);
    background-color: var(--ai-widget-accent-subtle);
    border: 1px solid rgba(59, 130, 246, 0.25);
    font-size: 11px;
    color: var(--ai-widget-text-secondary);
    width: fit-content;
    max-width: calc(100% - 32px);
  }

  .tool-status.visible {
    display: inline-flex;
  }

  .tool-status-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background-color: var(--ai-widget-accent);
    animation: statusPulse 1s infinite ease-in-out;
    flex-shrink: 0;
  }

  .tool-status-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* Typing Dots */
  .typing-wave {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 8px 12px;
    background-color: var(--ai-widget-bg-bubble-ai);
    border: 1px solid var(--ai-widget-border-subtle);
    border-radius: var(--radius-md);
    width: fit-content;
  }

  .typing-wave-dot {
    width: 5px;
    height: 5px;
    background-color: var(--ai-widget-accent);
    border-radius: 50%;
    animation: typingWave 1.2s infinite ease-in-out;
  }

  .typing-wave-dot:nth-child(1) { animation-delay: 0s; }
  .typing-wave-dot:nth-child(2) { animation-delay: 0.2s; }
  .typing-wave-dot:nth-child(3) { animation-delay: 0.4s; }

  @keyframes typingWave {
    0%, 80%, 100% { transform: translateY(0); opacity: 0.4; }
    40% { transform: translateY(-4px); opacity: 1; }
  }

  /* Input Footer Area */
  .window-footer {
    background-color: var(--ai-widget-bg-surface);
    border-top: 1px solid var(--ai-widget-border-subtle);
    padding: 10px 14px 12px;
    flex-shrink: 0;
  }

  .input-box {
    display: flex;
    align-items: flex-end;
    gap: 8px;
    background-color: var(--ai-widget-bg-panel);
    border: 1px solid var(--ai-widget-border-medium);
    border-radius: var(--radius-md);
    padding: 6px 8px 6px 12px;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .input-box:focus-within {
    border-color: var(--ai-widget-border-focus);
    box-shadow: 0 0 0 2px var(--ai-widget-accent-subtle);
  }

  .widget-textarea {
    flex: 1;
    min-height: 24px;
    max-height: 120px;
    background: transparent;
    border: none;
    outline: none;
    color: var(--ai-widget-text-primary);
    font-family: var(--ai-widget-font-sans);
    font-size: 13.5px;
    line-height: 1.4;
    resize: none;
  }

  .widget-textarea::placeholder {
    color: var(--ai-widget-text-muted);
  }

  .btn-send-widget {
    width: 32px;
    height: 32px;
    border-radius: var(--radius-sm);
    background-color: var(--ai-widget-accent);
    border: none;
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background-color 0.15s ease, opacity 0.15s ease;
    flex-shrink: 0;
  }

  .btn-send-widget:hover:not(:disabled) {
    background-color: var(--ai-widget-accent-hover);
  }

  .btn-send-widget:disabled {
    background-color: var(--ai-widget-border-medium);
    color: var(--ai-widget-text-muted);
    cursor: not-allowed;
    opacity: 0.5;
  }

  .btn-abort-widget {
    background-color: rgba(239, 68, 68, 0.15);
    border: 1px solid var(--ai-widget-status-offline);
    color: var(--ai-widget-status-offline);
    border-radius: var(--radius-sm);
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .footer-credits {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 10px;
    color: var(--ai-widget-text-muted);
    margin-top: 6px;
    padding: 0 2px;
  }

  .session-indicator {
    font-family: var(--ai-widget-font-mono);
  }

  /* Mobile Responsive Adaptation */
  @media (max-width: 480px) {
    :host {
      bottom: 16px;
      right: 16px;
    }
    .widget-window {
      position: fixed;
      inset: 0;
      width: 100vw;
      height: 100dvh;
      max-width: 100vw;
      max-height: 100dvh;
      border-radius: 0;
      border: none;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important;
    }
  }
`;
