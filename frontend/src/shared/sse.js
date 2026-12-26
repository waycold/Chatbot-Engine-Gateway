/**
 * Shared SSE (Server-Sent Events) stream consumer for AI Gateway responses.
 * Handles CRLF/LF splits, chunk boundaries, comments/id/retry metadata,
 * tool_start/tool_end progress frames, mid-stream error events, and immediate
 * termination on `[DONE]` without issuing extra reader.read() calls.
 */

export async function consumeSseStream(response, callbacks = {}) {
  const { onToken, onToolStart, onToolEnd, onDone } = callbacks;
  if (!response || !response.body || typeof response.body.getReader !== 'function') {
    throw new Error('Response body is not readable as an SSE stream');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let currentEvent = null;
  let streamDone = false;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';

    for (const rawLine of lines) {
      const trimmed = rawLine.replace(/\r$/, '').trim();
      if (!trimmed) {
        currentEvent = null;
        continue;
      }

      if (trimmed.startsWith(':') || trimmed.startsWith('id:') || trimmed.startsWith('retry:')) {
        continue;
      }

      if (trimmed.startsWith('event:')) {
        currentEvent = trimmed.slice(6).trim();
        continue;
      }

      if (!trimmed.startsWith('data:')) {
        continue;
      }

      const dataStr = trimmed.slice(5).trim();
      if (dataStr === '[DONE]') {
        streamDone = true;
        if (typeof onDone === 'function') onDone();
        break;
      }

      let parsed;
      let isJson = true;
      try {
        parsed = JSON.parse(dataStr);
      } catch {
        isJson = false;
      }

      if (currentEvent === 'tool_start') {
        if (typeof onToolStart === 'function') {
          onToolStart(isJson ? parsed : { label: dataStr });
        }
        continue;
      }

      if (currentEvent === 'tool_end') {
        if (typeof onToolEnd === 'function') {
          onToolEnd(isJson ? parsed : { ok: true });
        }
        continue;
      }

      if (isJson) {
        if (currentEvent === 'error' || (parsed && parsed.error)) {
          throw new Error((parsed && parsed.error) || 'Streaming error');
        }
        const chunk = (parsed && (parsed.token || parsed.message || parsed.content)) || '';
        if (chunk && typeof onToken === 'function') {
          onToken(chunk, parsed);
        }
      } else {
        if (currentEvent === 'error') {
          throw new Error(dataStr || 'Streaming error');
        }
        if (dataStr && typeof onToken === 'function') {
          onToken(dataStr, null);
        }
      }
    }

    if (streamDone) break;
  }

  // Ensure any trailing line without newline is processed only if stream did not hit [DONE]
  if (!streamDone && buffer) {
    const trimmed = buffer.replace(/\r$/, '').trim();
    if (trimmed.startsWith('data:')) {
      const dataStr = trimmed.slice(5).trim();
      if (dataStr === '[DONE]') {
        if (typeof onDone === 'function') onDone();
      } else if (currentEvent !== 'tool_start' && currentEvent !== 'tool_end') {
        try {
          const parsed = JSON.parse(dataStr);
          if (currentEvent === 'error' || (parsed && parsed.error)) {
            throw new Error((parsed && parsed.error) || 'Streaming error');
          }
          const chunk = (parsed && (parsed.token || parsed.message || parsed.content)) || '';
          if (chunk && typeof onToken === 'function') {
            onToken(chunk, parsed);
          }
        } catch (err) {
          if (currentEvent === 'error') throw err instanceof Error ? err : new Error(dataStr);
        }
      }
    }
  }
}
