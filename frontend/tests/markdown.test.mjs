import { test } from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';

import { renderMarkdown, enhanceMarkdownDOM, renderMarkdownInto, tableToMarkdown } from '../src/shared/markdown.js';
import { sanitizeHtml, isSafeUrl, escapeHtml } from '../src/shared/sanitizer.js';

function createDom(html = '<div id="root"></div>') {
  const dom = new JSDOM(`<!doctype html><html><body>${html}</body></html>`);
  globalThis.window = dom.window;
  globalThis.document = dom.window.document;
  globalThis.Element = dom.window.Element;
  globalThis.Node = dom.window.Node;
  return dom;
}

test('image 2 regression: multiple inline codes inside numbered list never leak INLINECODE placeholders or runaway italics', () => {
  createDom();
  const input = [
    '1. Procesador de Imagenes BMP en C',
    '',
    'Que es: Herramienta CLI desarrollada en `C99` puro sin dependencias externas.',
    'Destacados: Validacion estricta de cabeceras, manejo de `padding` y `malloc`/`free`.',
    '',
    '2. Portfolio Personal (`portfolio_app`)',
    '',
    'Que es: Aplicacion SPA interactiva desarrollada en `React 19`, `Vite 8` y `Tailwind CSS v4`.',
    'Destacados: Diseno modular de casos de estudio, diagramas interactivos (`mermaid_graph`),',
    'localizacion bilingue (`EN`/`ES`), soporte de temas (`light_mode`/`dark_mode`),',
    'y un widget de chat (`chat_widget_js`) integrado con el Gateway (`ai_gateway`).',
    '',
    '3. Otro proyecto con `a`, `b`, `c`, `d`, `e`, `f`, `g`, `h`, `i`.',
    '',
    'Si te interesa conocer mas detalles tecnicos, solo dimelo!',
  ].join('\n');

  const html = renderMarkdown(input);
  assert.doesNotMatch(html, /INLINECODE/i);
  assert.doesNotMatch(html, /__INLINE_CODE/i);
  assert.doesNotMatch(html, /CODE_BLOCK/i);

  const dom = createDom(`<div id="out">${html}</div>`);
  const out = dom.window.document.getElementById('out');
  const codes = Array.from(out.querySelectorAll('code')).map((c) => c.textContent);
  assert.ok(codes.includes('portfolio_app'));
  assert.ok(codes.includes('mermaid_graph'));
  assert.ok(codes.includes('chat_widget_js'));
  assert.ok(codes.includes('ai_gateway'));
  // No runaway italics covering whole paragraphs
  assert.equal(out.querySelectorAll('em').length, 0);
});

test('image 1 regression: headings H3 and H4 render as real heading tags without literal # characters', () => {
  createDom();
  const input = [
    '### 4. Cancelaciones, Cambios y Devoluciones',
    '**Todas las ventas son definitivas.** No aceptamos devoluciones.',
    '',
    '### 5. Atencion al Cliente',
    '- Este asistente virtual es nuestro unico canal de soporte.',
    '',
    '#### 5.1 Horarios',
    'Disponible 24/7.',
    '',
    '##### 5.1.1 Notas',
    '###### Detalle final',
  ].join('\n');

  const html = renderMarkdown(input);
  const dom = createDom(`<div id="out">${html}</div>`);
  const out = dom.window.document.getElementById('out');

  assert.equal(out.querySelector('h3')?.textContent?.trim(), '4. Cancelaciones, Cambios y Devoluciones');
  assert.equal(out.querySelectorAll('h3')[1]?.textContent?.trim(), '5. Atencion al Cliente');
  assert.equal(out.querySelector('h4')?.textContent?.trim(), '5.1 Horarios');
  assert.equal(out.querySelector('h5')?.textContent?.trim(), '5.1.1 Notas');
  assert.equal(out.querySelector('h6')?.textContent?.trim(), 'Detalle final');
  assert.doesNotMatch(out.textContent, /###/);
  assert.equal(out.querySelector('strong')?.textContent, 'Todas las ventas son definitivas.');
  assert.equal(out.querySelector('ul > li')?.textContent?.trim(), 'Este asistente virtual es nuestro unico canal de soporte.');
});

test('loose ordered lists preserve numbering and nested lists render properly', () => {
  createDom();
  const input = [
    '1. First item',
    '',
    'Paragraph between items.',
    '',
    '2. Second item',
    '   - Nested bullet A',
    '   - Nested bullet B',
    '',
    '3. Third item',
  ].join('\n');

  const html = renderMarkdown(input);
  const dom = createDom(`<div id="out">${html}</div>`);
  const out = dom.window.document.getElementById('out');
  const ols = out.querySelectorAll('ol');
  assert.ok(ols.length >= 1);

  if (ols.length === 1) {
    assert.equal(ols[0].querySelectorAll(':scope > li').length, 3);
  } else {
    assert.equal(ols[1].getAttribute('start'), '2');
  }
  const nestedItems = out.querySelectorAll('ol li ul li');
  assert.equal(nestedItems.length, 2);
});

test('snake_case identifiers do not trigger italics', () => {
  createDom();
  const html = renderMarkdown('Cookie name is chat_session_owner and var is my_var_name.');
  const dom = createDom(`<div id="out">${html}</div>`);
  const out = dom.window.document.getElementById('out');
  assert.equal(out.querySelectorAll('em').length, 0);
  assert.match(out.textContent, /chat_session_owner/);
  assert.match(out.textContent, /my_var_name/);
});

test('renders GFM tables (with and without trailing newline), fenced code blocks, blockquotes, strikethrough, and task lists', () => {
  createDom();
  const input = [
    '> Quoted note',
    '',
    '~~deprecated~~',
    '',
    '- [x] Done task',
    '- [ ] Open task',
    '',
    '```python',
    'print("hello")',
    '```',
    '',
    '```',
    'plain block',
    '```',
    '',
    '| Metric | Value | Delta |',
    '| :--- | ---: | :---: |',
    '| Revenue | $1,200 | +12.4% |',
    '| Churn | 2.1% | -3.2% |',
  ].join('\n');

  const html = renderMarkdown(input);
  const dom = createDom(`<div id="out">${html}</div>`);
  const out = dom.window.document.getElementById('out');

  assert.ok(out.querySelector('blockquote'));
  assert.equal(out.querySelector('del')?.textContent, 'deprecated');
  const checkboxes = out.querySelectorAll('input[type="checkbox"]');
  assert.equal(checkboxes.length, 2);
  assert.equal(checkboxes[0].disabled, true);
  assert.equal(checkboxes[0].checked, true);
  assert.equal(checkboxes[1].checked, false);

  const codeBlocks = out.querySelectorAll('pre > code');
  assert.equal(codeBlocks.length, 2);
  assert.equal(codeBlocks[0].className, 'language-python');
  assert.equal(codeBlocks[1].className, 'language-plaintext');

  const table = out.querySelector('table');
  assert.ok(table);
  assert.equal(table.querySelectorAll('tbody tr').length, 2);

  // Unclosed mid-stream fenced code block does not crash or leak placeholders
  const partialHtml = renderMarkdown('```js\nconst x = 1;');
  assert.doesNotMatch(partialHtml, /CODE_BLOCK/);
  assert.match(partialHtml, /const x = 1;/);
});

test('XSS security suite: sanitizeHtml and renderMarkdown neutralize dangerous tags, attributes, and URLs', () => {
  createDom();
  const dirty = [
    '<script>alert(1)</script>',
    '<img src="x" onerror="alert(1)">',
    '<svg onload="alert(1)"><script>alert(2)</script></svg>',
    '<button class="btn-copy-code">spoof</button>',
    '<iframe src="https://evil.example"></iframe>',
    '<a href="javascript:alert(1)">bad js link</a>',
    '<a href="data:text/html,<script>alert(1)</script>">bad data link</a>',
    '<p onclick="alert(1)">safe text</p>',
  ].join('\n');

  const clean = sanitizeHtml(dirty);
  assert.doesNotMatch(clean, /<script/i);
  assert.doesNotMatch(clean, /onerror/i);
  assert.doesNotMatch(clean, /<svg/i);
  assert.doesNotMatch(clean, /<button/i);
  assert.doesNotMatch(clean, /<iframe/i);
  assert.doesNotMatch(clean, /javascript:/i);
  assert.doesNotMatch(clean, /data:text\/html/i);
  assert.doesNotMatch(clean, /onclick/i);

  const mdAttack = [
    '[click](javascript:alert(1))',
    '[data](data:text/html,<script>alert(1)</script>)',
    '[ok](https://example.com)',
    '```js" onclick="alert(1)',
    'const a = 1;',
    '```',
    'Mention <ai-chat-widget> tag literally.',
  ].join('\n');

  const mdClean = renderMarkdown(mdAttack);
  const dom = createDom(`<div id="out">${mdClean}</div>`);
  const out = dom.window.document.getElementById('out');

  assert.equal(out.querySelectorAll('script').length, 0);
  assert.equal(out.querySelectorAll('button').length, 0);
  assert.equal(out.querySelectorAll('svg').length, 0);

  const links = Array.from(out.querySelectorAll('a'));
  assert.equal(links.length, 1);
  assert.equal(links[0].getAttribute('href'), 'https://example.com');
  assert.equal(links[0].getAttribute('target'), '_blank');
  assert.equal(links[0].getAttribute('rel'), 'noopener noreferrer');

  assert.match(out.textContent, /click/);
  assert.match(out.textContent, /<ai-chat-widget>/);

  const codeEl = out.querySelector('pre > code');
  assert.ok(codeEl);
  assert.equal(codeEl.getAttribute('onclick'), null);
});

test('isSafeUrl and escapeHtml edge cases', () => {
  assert.equal(isSafeUrl('https://example.com/path'), true);
  assert.equal(isSafeUrl('http://localhost:8000'), true);
  assert.equal(isSafeUrl('mailto:test@example.com'), true);
  assert.equal(isSafeUrl('/product/abc'), true);
  assert.equal(isSafeUrl('./relative'), true);
  assert.equal(isSafeUrl('../up'), true);
  assert.equal(isSafeUrl('#section'), true);
  assert.equal(isSafeUrl('javascript:alert(1)'), false);
  assert.equal(isSafeUrl('  JaVaScRiPt:alert(1)'), false);
  assert.equal(isSafeUrl('java\tscript:alert(1)'), false);
  assert.equal(isSafeUrl('vbscript:msgbox(1)'), false);
  assert.equal(isSafeUrl('data:text/html,hi'), false);
  assert.equal(escapeHtml('<>"&\''), '&lt;&gt;&quot;&amp;&#039;');
});

test('enhanceMarkdownDOM wraps code blocks and tables cleanly in jsdom', () => {
  const dom = createDom('<div id="bubble"></div>');
  const bubble = dom.window.document.getElementById('bubble');

  const md = [
    '```python',
    'x = 42',
    'print(x)',
    '```',
    '',
    '| Metric | Value | Change |',
    '| --- | --- | --- |',
    '| Sales | $990 | +15.2% |',
    '| Returns | $20 | -4.1% |',
  ].join('\n');

  renderMarkdownInto(bubble, md, { includeTableToolbar: true, kpiKeywords: true });

  const codeWrap = bubble.querySelector('.code-block-container');
  assert.ok(codeWrap);
  assert.equal(codeWrap.querySelector('.code-language')?.textContent, 'python');
  assert.ok(codeWrap.querySelector('.btn-copy-code'));
  assert.equal(codeWrap.querySelector('pre > code')?.textContent?.trim(), 'x = 42\nprint(x)');

  const tableWrap = bubble.querySelector('.table-wrapper');
  assert.ok(tableWrap);
  assert.ok(tableWrap.querySelector('.table-toolbar'));
  assert.ok(tableWrap.querySelector('.btn-copy-table'));
  assert.ok(tableWrap.querySelector('.kpi-up'));
  assert.ok(tableWrap.querySelector('.kpi-down'));

  const table = tableWrap.querySelector('table');
  const exported = tableToMarkdown(table);
  assert.match(exported, /\| Metric \| Value \| Change \|/);
  assert.match(exported, /\| Sales \| \$990 \|/);
});

test('renderMarkdown works safely in plain mock bubble object without DOM APIs', () => {
  const origWindow = globalThis.window;
  const origDocument = globalThis.document;
  const origElement = globalThis.Element;
  try {
    delete globalThis.window;
    delete globalThis.document;
    delete globalThis.Element;

    const mockBubble = { innerHTML: '' };
    renderMarkdownInto(mockBubble, '### Hello **world** [bad](javascript:alert(1)) <script>x()</script>', {
      cursorClass: 'cursor-caret',
    });

    assert.match(mockBubble.innerHTML, /<h3>Hello <strong>world<\/strong>/);
    assert.doesNotMatch(mockBubble.innerHTML, /<script/i);
    assert.doesNotMatch(mockBubble.innerHTML, /javascript:/i);
    assert.match(mockBubble.innerHTML, /cursor-caret/);
  } finally {
    globalThis.window = origWindow;
    globalThis.document = origDocument;
    globalThis.Element = origElement;
  }
});
