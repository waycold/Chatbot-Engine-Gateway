/**
 * Markdown parsing and DOM enhancement powered by `marked` + `DOMPurify`.
 */
import { Marked } from 'marked';
import { escapeHtml, isSafeUrl, sanitizeHtml, safeSetHTML } from './sanitizer.js';

const LANG_TOKEN_REGEX = /^[a-zA-Z0-9_+-]+$/;
const NUMERIC_CELL_REGEX = /^[$€£]?\s*[\d,.]+%?$/;
const POSITIVE_PCT_REGEX = /^\+[\d,.]+%/;
const NEGATIVE_PCT_REGEX = /^-[\d,.]+%/;
const POSITIVE_WORD_REGEX = /^(Exceeded|Excellent|High|Positive|Superado|Excelente|Alto|Positivo)\b/i;
const NEGATIVE_WORD_REGEX = /^(Low|Negative|Critical|Alert|Bajo|Negativo|Crítico|Alerta)\b/i;
const NEUTRAL_WORD_REGEX = /\b(OK|Stable|Normal|Target|Meta|Estable)\b/i;

const DEFAULT_KPI_CLASSES = {
  base: 'kpi-tag',
  up: 'kpi-up',
  down: 'kpi-down',
  neutral: 'kpi-neutral'
};

function createMarkedInstance() {
  return new Marked({
    gfm: true,
    breaks: true,
    pedantic: false,
    renderer: {
      // Escape raw HTML so literal tag mentions (e.g. <ai-chat-widget>) stay
      // readable and untrusted HTML is neutralized before DOMPurify runs.
      html(token) {
        const text = typeof token === 'string' ? token : token?.text || '';
        return escapeHtml(text);
      },

      link(token) {
        const href = token?.href || '';
        const title = token?.title || '';
        const label =
          token?.tokens && this?.parser
            ? this.parser.parseInline(token.tokens)
            : escapeHtml(token?.text || href);

        if (!isSafeUrl(href)) {
          return label;
        }
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
        return `<a href="${escapeHtml(href)}"${titleAttr} target="_blank" rel="noopener noreferrer">${label}</a>`;
      },

      image(token) {
        const href = token?.href || '';
        const title = token?.title || '';
        const alt = token?.text || '';
        if (!isSafeUrl(href)) {
          return escapeHtml(alt);
        }
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : '';
        return `<img src="${escapeHtml(href)}" alt="${escapeHtml(alt)}"${titleAttr} loading="lazy" referrerpolicy="no-referrer">`;
      },

      code(token) {
        const text = token?.text || '';
        const rawLang = (token?.lang || '').trim().split(/\s+/)[0] || '';
        const safeLang = LANG_TOKEN_REGEX.test(rawLang) ? rawLang.toLowerCase() : 'plaintext';
        return `<pre><code class="language-${safeLang}">${escapeHtml(text)}</code></pre>\n`;
      }
    }
  });
}

const markedInstance = createMarkedInstance();

/**
 * Parses GFM Markdown into sanitized HTML.
 */
export function renderMarkdown(markdownText, explicitWindow) {
  if (!markdownText) return '';
  const normalized = String(markdownText).replace(/\r\n/g, '\n');
  const rawHtml = markedInstance.parse(normalized);
  return sanitizeHtml(rawHtml, explicitWindow);
}

function createCopyIconSvg(doc, size) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = doc.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');

  const rect = doc.createElementNS(ns, 'rect');
  rect.setAttribute('x', '9');
  rect.setAttribute('y', '9');
  rect.setAttribute('width', '13');
  rect.setAttribute('height', '13');
  rect.setAttribute('rx', '2');
  rect.setAttribute('ry', '2');

  const path = doc.createElementNS(ns, 'path');
  path.setAttribute('d', 'M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1');

  svg.appendChild(rect);
  svg.appendChild(path);
  return svg;
}

function extractLanguage(codeEl) {
  if (!codeEl || !codeEl.className) return 'plaintext';
  const match = String(codeEl.className).match(/\blanguage-([a-zA-Z0-9_+-]+)\b/);
  return match ? match[1] : 'plaintext';
}

function enhanceCodeBlocks(container, doc, options) {
  const copyLabelClass = options.copyLabelClass || 'copy-text';
  const copyLabelText = options.copyLabelText || 'Copy';

  const pres = Array.from(container.querySelectorAll('pre'));
  pres.forEach((pre, idx) => {
    if (pre.closest?.('.code-block-container')) return;

    const codeEl = pre.querySelector('code');
    const lang = extractLanguage(codeEl);

    const wrapper = doc.createElement('div');
    wrapper.className = 'code-block-container';
    wrapper.setAttribute('data-code-index', String(idx));

    const header = doc.createElement('div');
    header.className = 'code-header';

    const langSpan = doc.createElement('span');
    langSpan.className = 'code-language';
    langSpan.textContent = lang;

    const copyBtn = doc.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn-copy-code';
    copyBtn.setAttribute('aria-label', `Copy ${lang} code`);
    copyBtn.appendChild(createCopyIconSvg(doc, 13));

    const labelSpan = doc.createElement('span');
    labelSpan.className = copyLabelClass;
    labelSpan.textContent = copyLabelText;
    copyBtn.appendChild(labelSpan);

    header.appendChild(langSpan);
    header.appendChild(copyBtn);

    pre.parentNode?.insertBefore(wrapper, pre);
    wrapper.appendChild(header);
    wrapper.appendChild(pre);
  });
}

function enhanceTables(container, doc, options) {
  const includeToolbar = Boolean(options.includeTableToolbar);
  const kpiKeywords = Boolean(options.kpiKeywords);
  const kpiClasses = { ...DEFAULT_KPI_CLASSES, ...(options.kpiClasses || {}) };

  const tables = Array.from(container.querySelectorAll('table'));
  tables.forEach((table) => {
    if (table.closest?.('.table-wrapper')) return;

    const wrapper = doc.createElement('div');
    wrapper.className = 'table-wrapper';

    table.parentNode?.insertBefore(wrapper, table);

    if (includeToolbar) {
      const toolbar = doc.createElement('div');
      toolbar.className = 'table-toolbar';

      const tag = doc.createElement('span');
      tag.className = 'table-tag';
      tag.textContent = '📊 Data / Metrics';

      const copyBtn = doc.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'btn-copy-table';
      copyBtn.setAttribute('aria-label', 'Copy table as Markdown');
      copyBtn.appendChild(createCopyIconSvg(doc, 12));

      const span = doc.createElement('span');
      span.textContent = 'Copy Table';
      copyBtn.appendChild(span);

      toolbar.appendChild(tag);
      toolbar.appendChild(copyBtn);
      wrapper.appendChild(toolbar);

      const scroller = doc.createElement('div');
      scroller.className = 'table-scroll-container';
      scroller.appendChild(table);
      wrapper.appendChild(scroller);
    } else {
      wrapper.appendChild(table);
    }

    // Auto-align numeric cells and decorate KPI delta cells safely
    table.querySelectorAll('tbody td').forEach((td) => {
      const text = (td.textContent || '').trim();
      const hasAlign = td.getAttribute('align') || td.style?.textAlign;
      if (!hasAlign && NUMERIC_CELL_REGEX.test(text)) {
        td.style.textAlign = 'right';
      }

      if (td.children.length > 0) return;

      let variant = null;
      let prefix = '';
      if (POSITIVE_PCT_REGEX.test(text) || (kpiKeywords && POSITIVE_WORD_REGEX.test(text))) {
        variant = kpiClasses.up;
        prefix = '▲ ';
      } else if (NEGATIVE_PCT_REGEX.test(text) || (kpiKeywords && NEGATIVE_WORD_REGEX.test(text))) {
        variant = kpiClasses.down;
        prefix = '▼ ';
      } else if (kpiKeywords && NEUTRAL_WORD_REGEX.test(text)) {
        variant = kpiClasses.neutral;
        prefix = '● ';
      }

      if (variant) {
        const badge = doc.createElement('span');
        badge.className = `${kpiClasses.base} ${variant}`;
        badge.textContent = `${prefix}${text}`;
        td.textContent = '';
        td.appendChild(badge);
      }
    });
  });
}

/**
 * Post-processes sanitized DOM nodes to add code-block copy headers,
 * scrollable table wrappers, numeric alignment, and KPI trend tags.
 */
export function enhanceMarkdownDOM(container, options = {}) {
  if (!container || typeof container.querySelectorAll !== 'function') return;
  const doc = container.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc || typeof doc.createElement !== 'function') return;

  enhanceCodeBlocks(container, doc, options);
  enhanceTables(container, doc, options);
}

/**
 * Renders sanitized Markdown into a target element and optionally appends a
 * streaming caret. Safe on plain mock objects lacking full DOM APIs.
 */
export function renderMarkdownInto(container, markdownText, options = {}) {
  if (!container) return;
  const sanitized = renderMarkdown(markdownText, options.window);
  const cursorClass = options.cursorClass || '';

  const isRealElement =
    typeof container.querySelectorAll === 'function' &&
    typeof container.appendChild === 'function' &&
    container.ownerDocument;

  if (isRealElement) {
    safeSetHTML(container, sanitized);
    enhanceMarkdownDOM(container, options);
    if (cursorClass) {
      const caret = container.ownerDocument.createElement('span');
      caret.className = cursorClass;
      caret.setAttribute('aria-hidden', 'true');
      container.appendChild(caret);
    }
    return;
  }

  // Plain mock fallback (used by lightweight Node vm contract tests)
  container.innerHTML = cursorClass
    ? `${sanitized}<span class="${escapeHtml(cursorClass)}"></span>`
    : sanitized;
}

/**
 * Converts a rendered HTML <table> back into a GFM Markdown string for copying.
 */
export function tableToMarkdown(tableEl) {
  if (!tableEl || typeof tableEl.querySelectorAll !== 'function') return '';
  const rows = Array.from(tableEl.querySelectorAll('tr'));
  if (rows.length === 0) return '';

  const escapeCell = (text) => String(text || '').trim().replace(/\s+/g, ' ').replace(/\|/g, '\\|');
  const formatRow = (tr) => {
    const cells = Array.from(tr.querySelectorAll('th, td')).map((cell) => escapeCell(cell.textContent));
    return `| ${cells.join(' | ')} |`;
  };

  const lines = [];
  const headerCells = rows[0].querySelectorAll('th, td');
  if (headerCells.length === 0) return '';

  lines.push(formatRow(rows[0]));
  lines.push(`| ${Array.from(headerCells).map(() => '---').join(' | ')} |`);

  for (let i = 1; i < rows.length; i += 1) {
    lines.push(formatRow(rows[i]));
  }
  return lines.join('\n');
}
