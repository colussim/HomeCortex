// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { streamChat } from '../api/chat';
import { Chat } from '../features/Chat';
import { renderInterface } from './support';

function streamFixture() {
  let source!: ReadableStreamDefaultController<Uint8Array>;
  const cancel = vi.fn();
  const response = new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        source = controller;
      },
      cancel,
    }),
    { headers: { 'Content-Type': 'application/x-ndjson; charset=utf-8' } },
  );
  function event(value: unknown) {
    source.enqueue(new TextEncoder().encode(JSON.stringify(value) + '\n'));
  }
  return { response, source, event, cancel };
}

afterEach(() => vi.restoreAllMocks());

describe('bounded progressive chat transport', () => {
  it('decodes split UTF8 and lines, filters heartbeats and returns the authoritative answer', async () => {
    const fixture = streamFixture();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(fixture.response);
    const controller = new AbortController();
    const events = vi.fn();
    const result = streamChat({ text: 'Exact question', room: 'study' }, controller.signal, events);
    const bytes = new TextEncoder().encode('\n{"type":"delta","text":"été"}\n');
    for (const byte of bytes) fixture.source.enqueue(new Uint8Array([byte]));
    fixture.event({ type: 'status', phase: 'searching' });
    fixture.event({ type: 'reset' });
    fixture.event({ type: 'done', result: { reply: 'Verified final answer' } });
    await expect(result).resolves.toBe('Verified final answer');
    expect(events.mock.calls.map(([event]) => event.type)).toEqual(['delta', 'status', 'reset']);
    expect(events.mock.calls[0][0].text).toBe('été');
    expect(fixture.cancel).toHaveBeenCalledOnce();
    const options = vi.mocked(fetch).mock.calls[0][1];
    expect(options?.credentials).toBe('same-origin');
    expect(JSON.parse(String(options?.body))).toEqual({ text: 'Exact question', room: 'study' });
  });

  it.each([
    { type: 'done', result: { reply: '' } },
    { type: 'done', result: { reply: 3 } },
    { type: 'done' },
    { type: 'delta', text: 1 },
    { type: 'status', phase: 'private' },
    { type: 'error', code: 'processing_failed' },
    { type: 'thinking', text: 'private' },
    { type: 'delta', text: 'x'.repeat(65537) },
    null,
  ])('rejects invalid events without a retry', async (event) => {
    const fixture = streamFixture();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(fixture.response);
    const result = streamChat({ text: 'Test', room: '' }, new AbortController().signal, vi.fn());
    fixture.event(event);
    await expect(result).rejects.toMatchObject({ status: 502 });
    expect(fetch).toHaveBeenCalledOnce();
  });

  it('rejects cumulative text overflow and releases its reader', async () => {
    const fixture = streamFixture();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(fixture.response);
    const result = streamChat({ text: 'Test', room: '' }, new AbortController().signal, vi.fn());
    fixture.event({ type: 'delta', text: 'x'.repeat(40000) });
    fixture.event({ type: 'delta', text: 'x'.repeat(40000) });
    await expect(result).rejects.toMatchObject({ status: 502 });
    expect(fixture.response.body?.locked).toBe(false);
  });

  it.each(['truncated', 'oversized-line', 'oversized-body', 'invalid-utf8', 'malformed'])(
    'rejects %s streams',
    async (mode) => {
      const fixture = streamFixture();
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(fixture.response);
      const result = streamChat({ text: 'Test', room: '' }, new AbortController().signal, vi.fn());
      if (mode === 'truncated') fixture.source.close();
      if (mode === 'oversized-line')
        fixture.source.enqueue(new TextEncoder().encode('x'.repeat(512 * 1024 + 1)));
      if (mode === 'oversized-body') fixture.source.enqueue(new Uint8Array(2 * 1024 * 1024 + 1));
      if (mode === 'invalid-utf8') fixture.source.enqueue(new Uint8Array([255]));
      if (mode === 'malformed') fixture.source.enqueue(new TextEncoder().encode('{bad}\n'));
      await expect(result).rejects.toBeInstanceOf(Error);
    },
  );

  it.each([401, 502, 200])('rejects incompatible HTTP responses with status %s', async (status) => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status }));
    const unauthorized = vi.fn();
    window.addEventListener('homecortex:unauthorized', unauthorized);
    await expect(
      streamChat({ text: 'Test', room: '' }, new AbortController().signal, vi.fn()),
    ).rejects.toMatchObject({ status: status === 200 ? 502 : status });
    expect(unauthorized).toHaveBeenCalledTimes(status === 401 ? 1 : 0);
    window.removeEventListener('homecortex:unauthorized', unauthorized);
  });

  it('rejects absent bodies, network errors and explicit cancellation', async () => {
    const fetcher = vi.spyOn(globalThis, 'fetch');
    fetcher.mockResolvedValue(
      new Response(null, { headers: { 'Content-Type': 'application/x-ndjson' } }),
    );
    await expect(
      streamChat({ text: 'Test', room: '' }, new AbortController().signal, vi.fn()),
    ).rejects.toMatchObject({ status: 502 });
    fetcher.mockRejectedValue(new Error('Network unavailable'));
    await expect(
      streamChat({ text: 'Test', room: '' }, new AbortController().signal, vi.fn()),
    ).rejects.toMatchObject({ status: 0 });
    const controller = new AbortController();
    controller.abort();
    await expect(
      streamChat({ text: 'Test', room: '' }, controller.signal, vi.fn()),
    ).rejects.toThrow('Network unavailable');
  });
});

describe('interactive conversation', () => {
  it('shows drafts before completion, retracts tool preambles and only reads completed answers', async () => {
    const fixture = streamFixture();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(fixture.response);
    renderInterface(<Chat />);
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await act(async () => fixture.event({ type: 'delta', text: 'First partial sentence' }));
    expect(await screen.findByText('First partial sentence')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Read aloud' })).not.toBeInTheDocument();
    await act(async () => {
      fixture.event({ type: 'reset' });
      fixture.event({ type: 'status', phase: 'searching' });
    });
    await waitFor(() =>
      expect(screen.queryByText('First partial sentence')).not.toBeInTheDocument(),
    );
    expect(screen.getAllByText('Searching for sources').length).toBeGreaterThan(0);
    await act(async () =>
      fixture.event({ type: 'done', result: { reply: 'Final verified answer' } }),
    );
    await screen.findByText('Final verified answer');
    expect(screen.getByRole('button', { name: 'Read aloud' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop response' })).not.toBeInTheDocument();
  });

  it('stops a partial answer and accepts a correction without retrying the first request', async () => {
    const first = streamFixture();
    const second = streamFixture();
    const fetcher = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_path, options) => {
      const fixture = fetcher.mock.calls.length === 1 ? first : second;
      options?.signal?.addEventListener(
        'abort',
        () => fixture.source.error(new DOMException('Stopped', 'AbortError')),
        { once: true },
      );
      return fixture.response;
    });
    renderInterface(<Chat />);
    fireEvent.change(screen.getByLabelText('Your message'), {
      target: { value: 'First question' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await act(async () => first.event({ type: 'delta', text: 'Unfinished answer' }));
    await screen.findByText('Unfinished answer');
    fireEvent.click(screen.getByRole('button', { name: 'Stop response' }));
    await screen.findByText(/Response stopped/);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Your message'), {
      target: { value: 'No, compare Mars' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await act(async () => second.event({ type: 'done', result: { reply: 'Corrected answer' } }));
    await screen.findByText('Corrected answer');
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('preserves failed partial text and aborts when unmounted', async () => {
    const fixture = streamFixture();
    const fetcher = vi.spyOn(globalThis, 'fetch').mockResolvedValue(fixture.response);
    const view = renderInterface(<Chat />);
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await act(async () => {
      fixture.event({ type: 'delta', text: 'Partial before failure' });
      fixture.event({ type: 'error', code: 'processing_failed' });
    });
    await screen.findByText(/A home action may have executed/);
    expect(screen.getByText('Partial before failure')).toBeInTheDocument();
    const next = streamFixture();
    fetcher.mockImplementation(async (_path, options) => {
      options?.signal?.addEventListener(
        'abort',
        () => next.source.error(new DOMException('Stopped', 'AbortError')),
        { once: true },
      );
      return next.response;
    });
    fireEvent.change(screen.getByLabelText('Your message'), {
      target: { value: 'Another question' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    const signal = fetcher.mock.lastCall?.[1]?.signal;
    view.unmount();
    expect(signal?.aborted).toBe(true);
  });
});
