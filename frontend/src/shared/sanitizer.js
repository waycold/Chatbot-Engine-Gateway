/**
 * HTML sanitization utilities using DOMPurify with native Sanitizer API support
 * and a fail-closed fallback for non-DOM sandboxes (e.g., Node vm contract tests).
 */
import createDOMPurify from 'dompurify';

export const ALLOWED_TAGS = [
  'p',
  'br',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'strong',
  'b',
  'em',
  'i',
  'del',
  's',
  'code',
  'pre',
  'blockquote',
  'ul',
  'ol',
  'li',
  'a',
  'hr',
  'table',
  'thead',
  'tbody',
  'tr',
  'th',
  'td',
  'span',
  'div',
  'img',
  'input'
];

export const ALLOWED_ATTR = [
  'href',
  'target',
  'rel',
  'title',
  'class',
  'start',
  'align',
  'src',
  'alt',
  'loading',
  'referrerpolicy',
  'type',
  'checked',
  'disabled'
];

const ALLOWED_TAGS_SET = new Set(ALLOWED_TAGS);
const ALLOWED_ATTR_SET = new Set(ALLOWED_ATTR);
const VOID_TAGS_SET = new Set(['br', 'hr', 'img', 'input']);
const SAFE_URI_REGEX = /^(?:(?:https?|mailto):|\/(?!\/)|\.\/|\.\.\/|#)/i;

const purifierCache = new WeakMap();

export function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

export function isSafeUrl(url) {
  if (typeof url !== 'string') return false;
  // Strip ASCII control characters and whitespace before scheme inspection
  const cleaned = url.replace(/[\u0000-\u001F\u007F\s]+/g, '');
  if (!cleaned) return false;
  if (/^(?:javascript|vbscript|data):/i.test(cleaned)) return false;
  return SAFE_URI_REGEX.test(cleaned);
}

function getTargetWindow(explicitWindow) {
  if (explicitWindow) return explicitWindow;
  if (typeof globalThis !== 'undefined' && globalThis.window) return globalThis.window;
  return null;
}

function configurePurifier(purify) {
  purify.addHook('afterSanitizeAttributes', (node) => {
    const tag = node.tagName ? node.tagName.toLowerCase() : '';

    if (tag === 'a') {
      const href = node.getAttribute('href');
      if (!href || !isSafeUrl(href)) {
        node.removeAttribute('href');
        node.removeAttribute('target');
        node.removeAttribute('rel');
      } else {
        node.setAttribute('target', '_blank');
        node.setAttribute('rel', 'noopener noreferrer');
      }
      return;
    }

    if (tag === 'img') {
      const src = node.getAttribute('src');
      if (!src || !isSafeUrl(src)) {
        node.parentNode?.removeChild(node);
        return;
      }
      node.setAttribute('loading', 'lazy');
      node.setAttribute('referrerpolicy', 'no-referrer');
      return;
    }

    if (tag === 'input') {
      const type = (node.getAttribute('type') || '').toLowerCase();
      if (type !== 'checkbox') {
        node.parentNode?.removeChild(node);
        return;
      }
      node.setAttribute('type', 'checkbox');
      node.setAttribute('disabled', '');
    }
  });
}

export function createSanitizer(explicitWindow) {
  const win = getTargetWindow(explicitWindow);
  if (!win || typeof win !== 'object' || typeof win.DOMParser !== 'function') {
    return null;
  }

  let purify = purifierCache.get(win);
  if (!purify) {
    try {
      purify = createDOMPurify(win);
    } catch {
      return null;
    }
    if (!purify || !purify.isSupported) {
      return null;
    }
    configurePurifier(purify);
    purifierCache.set(win, purify);
  }
  return purify;
}

/**
 * Strict fail-closed sanitizer used ONLY when DOMPurify lacks a DOM environment
 * (for example, inside lightweight Node `vm` contract tests without DOMParser).
 */
function fallbackSanitizeHtml(dirtyHtml) {
  let html = String(dirtyHtml || '');

  // Strip high-risk container elements together with their contents
  html = html.replace(
    /<(script|style|iframe|object|embed|svg|math|button|form|textarea|select|noscript)\b[\s\S]*?<\/\1>/gi,
    ''
  );
  html = html.replace(
    /<(script|style|iframe|object|embed|svg|math|button|form|textarea|select|noscript)\b[^>]*\/?>/gi,
    ''
  );

  // Rebuild only allowlisted tags and safe attributes
  return html.replace(/<\/?([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>/g, (full, rawTag, rawAttrs) => {
    const tag = rawTag.toLowerCase();
    if (!ALLOWED_TAGS_SET.has(tag)) return '';
    if (full.startsWith('</')) {
      return VOID_TAGS_SET.has(tag) ? '' : `</${tag}>`;
    }

    const attrs = new Map();
    const attrPattern = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
    let match;
    while ((match = attrPattern.exec(rawAttrs)) !== null) {
      const name = match[1].toLowerCase();
      if (name.startsWith('on') || name.startsWith('aria-') || name.startsWith('data-')) continue;
      if (!ALLOWED_ATTR_SET.has(name)) continue;

      const value = match[2] ?? match[3] ?? match[4] ?? '';
      if ((name === 'href' || name === 'src') && !isSafeUrl(value)) continue;
      attrs.set(name, value);
    }

    if (tag === 'a') {
      if (attrs.has('href')) {
        attrs.set('target', '_blank');
        attrs.set('rel', 'noopener noreferrer');
      } else {
        attrs.delete('target');
        attrs.delete('rel');
      }
    } else if (tag === 'img') {
      if (!attrs.has('src')) return '';
      attrs.set('loading', 'lazy');
      attrs.set('referrerpolicy', 'no-referrer');
    } else if (tag === 'input') {
      if ((attrs.get('type') || '').toLowerCase() !== 'checkbox') return '';
      attrs.set('type', 'checkbox');
      attrs.set('disabled', '');
    }

    const serialized = Array.from(attrs.entries())
      .map(([k, v]) => (v === '' && (k === 'checked' || k === 'disabled') ? k : `${k}="${escapeHtml(v)}"`))
      .join(' ');
    return serialized ? `<${tag} ${serialized}>` : `<${tag}>`;
  });
}

export function sanitizeHtml(dirtyHtml, explicitWindow) {
  if (!dirtyHtml) return '';
  const purify = createSanitizer(explicitWindow);
  if (!purify) {
    return fallbackSanitizeHtml(dirtyHtml);
  }

  return purify.sanitize(String(dirtyHtml), {
    ALLOWED_TAGS,
    ALLOWED_ATTR,
    ALLOW_ARIA_ATTR: false,
    ALLOW_DATA_ATTR: false
  });
}

/**
 * Inserts already-sanitized HTML into an element, preferring the native
 * Sanitizer API (`Element.prototype.setHTML`) when available.
 */
export function safeSetHTML(element, sanitizedHtml) {
  if (!element) return;
  const html = sanitizedHtml || '';

  if (
    typeof Element !== 'undefined' &&
    Element.prototype &&
    'setHTML' in Element.prototype &&
    typeof element.setHTML === 'function'
  ) {
    element.setHTML(html, {
      sanitizer: {
        elements: ALLOWED_TAGS,
        attributes: ALLOWED_ATTR
      }
    });
    return;
  }

  element.innerHTML = html;
}
