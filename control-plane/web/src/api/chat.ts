// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { ApiError, parseStreamData } from './client';

export type ChatPhase = 'thinking' | 'searching' | 'tool' | 'responding';
export type ChatEvent =
  | { type: 'status'; phase: ChatPhase }
  | { type: 'delta'; text: string }
  | { type: 'reset' };

function parseEvent(line: string): ChatEvent | { type: 'done'; reply: string } {
  const event = parseStreamData(line);
  if (event?.type === 'reset') return { type: 'reset' };
  if (event?.type === 'delta' && typeof event.text === 'string' && event.text.length <= 65536)
    return { type: 'delta', text: event.text };
  if (
    event?.type === 'status' &&
    (event.phase === 'thinking' || event.phase === 'searching' || event.phase === 'tool')
  )
    return { type: 'status', phase: event.phase };
  if (event?.type === 'done') {
    const result = event.result;
    if (
      result &&
      typeof result === 'object' &&
      'reply' in result &&
      typeof result.reply === 'string' &&
      result.reply.trim() &&
      result.reply.length <= 65536
    )
      return { type: 'done', reply: result.reply };
  }
  throw new ApiError(502);
}

export async function streamChat(
  input: { text: string; room: string },
  signal: AbortSignal,
  onEvent: (event: ChatEvent) => void,
): Promise<string> {
  const lifetime = AbortSignal.any([signal, AbortSignal.timeout(120_000)]);
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    const response = await fetch('/api/v1/chat/stream', {
      method: 'POST',
      credentials: 'same-origin',
      signal: lifetime,
      headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
      body: JSON.stringify(input),
    });
    if (response.status === 401) window.dispatchEvent(new Event('homecortex:unauthorized'));
    if (
      !response.ok ||
      response.headers.get('Content-Type')?.split(';')[0] !== 'application/x-ndjson'
    )
      throw new ApiError(response.ok ? 502 : response.status);
    reader = response.body?.getReader();
    if (!reader) throw new ApiError(502);
    const decoder = new TextDecoder('utf-8', { fatal: true });
    let buffer = '';
    let size = 0;
    let textSize = 0;
    while (true) {
      lifetime.throwIfAborted();
      const chunk = await reader.read();
      if (chunk.done) throw new ApiError(502);
      size += chunk.value.byteLength;
      if (size > 2 * 1024 * 1024) throw new ApiError(502);
      buffer += decoder.decode(chunk.value, { stream: true });
      let end: number;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, end).trim();
        buffer = buffer.slice(end + 1);
        if (!line) continue;
        const event = parseEvent(line);
        if (event.type === 'done') return event.reply;
        if (event.type === 'delta') textSize += event.text.length;
        if (event.type === 'reset') textSize = 0;
        if (textSize > 65536) throw new ApiError(502);
        onEvent(event);
      }
      if (buffer.length > 512 * 1024) throw new ApiError(502);
    }
  } catch (error) {
    if (signal.aborted || error instanceof ApiError) throw error;
    throw new ApiError(0);
  } finally {
    await reader?.cancel().catch(() => undefined);
    reader?.releaseLock();
  }
}
