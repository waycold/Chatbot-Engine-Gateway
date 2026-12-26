import { test } from 'node:test';
import assert from 'node:assert/strict';

import { consumeSseStream } from '../src/shared/sse.js';

function createMockSseResponse(chunks) {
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
    response: { body },
    getReadCount: () => reads,
  };
}

test('dispatches tool_start, tool_end, token, and done callbacks without leaking tool frames', async () => {
  const payload = [
    'event: tool_start',
    'data: {"tool":"semantic_catalog_search","label":"Searching catalog...","agent_id":"ecommerce","session_id":"s1"}',
    '',
    'event: tool_end',
    'data: {"tool":"semantic_catalog_search","ok":true,"agent_id":"ecommerce","session_id":"s1"}',
    '',
    'data: {"token":"Hello ","done":false}',
    '',
    'data: {"token":"world","done":false}',
    '',
    'data: {"token":"","done":true,"metadata":{"latency_ms":120}}',
    '',
    'data: [DONE]',
    '',
  ].join('\n');

  const { response } = createMockSseResponse([payload]);
  const tokens = [];
  const toolStarts = [];
  const toolEnds = [];
  let doneCalled = false;

  await consumeSseStream(response, {
    onToken: (chunk) => tokens.push(chunk),
    onToolStart: (data) => toolStarts.push(data),
    onToolEnd: (data) => toolEnds.push(data),
    onDone: () => {
      doneCalled = true;
    },
  });

  assert.equal(tokens.join(''), 'Hello world');
  assert.equal(toolStarts.length, 1);
  assert.equal(toolStarts[0].label, 'Searching catalog...');
  assert.equal(toolEnds.length, 1);
  assert.equal(toolEnds[0].ok, true);
  assert.equal(doneCalled, true);
});

test('handles CRLF, chunk boundary splits, comments, id, retry, and stops immediately on [DONE]', async () => {
  const chunks = [
    ': keep-alive\r\n',
    'id: 7\r\nretry: 5000\r\n',
    'event: tool_',
    'start\r\ndata: {"tool":"lookup","label":"Looking up"}\r\n\r\n',
    'data: {"tok',
    'en":"Split "}\r\n\r\n',
    'data: {"token":"reply"}\r\n\r\n',
    'data: [DONE]\r\n\r\n',
    'data: {"token":"AFTER_DONE"}\r\n\r\n',
  ];

  const { response, getReadCount } = createMockSseResponse(chunks);
  const tokens = [];
  const toolStarts = [];

  await consumeSseStream(response, {
    onToken: (chunk) => tokens.push(chunk),
    onToolStart: (data) => toolStarts.push(data),
  });

  assert.equal(tokens.join(''), 'Split reply');
  assert.equal(toolStarts.length, 1);
  assert.equal(getReadCount(), 8);
});

test('throws clean error on JSON and plain-text SSE error events', async () => {
  const jsonErr = createMockSseResponse([
    'event: error\ndata: {"error":"Rate limit exceeded","status_code":429,"done":true}\n\n',
  ]);
  await assert.rejects(
    () => consumeSseStream(jsonErr.response, { onToken: () => {} }),
    /Rate limit exceeded/
  );

  const textErr = createMockSseResponse([
    'event: error\ndata: Upstream gateway timeout\n\n',
  ]);
  await assert.rejects(
    () => consumeSseStream(textErr.response, { onToken: () => {} }),
    /Upstream gateway timeout/
  );
});

test('does not execute extra reader.read() after [DONE] arrives in earlier chunk', async () => {
  const { response, getReadCount } = createMockSseResponse([
    'data: {"token":"First"}\n\n',
    'data: [DONE]\n\n',
    'data: {"token":"Second"}\n\n',
  ]);

  const tokens = [];
  await consumeSseStream(response, {
    onToken: (chunk) => tokens.push(chunk),
  });

  assert.equal(tokens.join(''), 'First');
  assert.equal(getReadCount(), 2);
});
