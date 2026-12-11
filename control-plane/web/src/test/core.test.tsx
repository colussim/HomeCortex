// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, mutate, parseStreamData, request } from '../api/client';
import { formatBytes, formatDate, formatNumber } from '../app/format';
import { InterfaceProvider, useInterface } from '../app/InterfaceContext';
import {
  initialLocale,
  readPreference,
  resolveTheme,
  themeIds,
  writePreference,
} from '../app/preferences';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Feedback, Loading } from '../components/Feedback';
import { ServiceStatus } from '../components/ServiceStatus';
import { useOperation } from '../hooks/useOperation';
import { deferred, renderInterface, response, services } from './support';

describe('API boundary', () => {
  it('preserves request options and JSON payloads', async () => {
    await mutate('/api/v1/files/config', { content: 'value' }, 'PUT');
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/files/config',
      expect.objectContaining({
        method: 'PUT',
        credentials: 'same-origin',
        body: '{"content":"value"}',
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await mutate('/action');
    expect(vi.mocked(fetch).mock.calls.at(-1)?.[1]?.body).toBeUndefined();
  });
  it.each([null, {}, { error: 3 }])(
    'handles a failed response without a textual detail',
    async (body) => {
      vi.mocked(fetch).mockResolvedValue(response(body, 502));
      await expect(request('/test')).rejects.toMatchObject({ status: 502, detail: '' });
    },
  );
  it('preserves technical error evidence as text', async () => {
    vi.mocked(fetch).mockResolvedValue(response({ error: '<script>unsafe</script>' }, 422));
    await expect(request('/test')).rejects.toMatchObject({
      status: 422,
      detail: '<script>unsafe</script>',
    });
  });
  it('rejects malformed successful JSON', async () => {
    vi.mocked(fetch).mockResolvedValue({
      ...response(null),
      json: async () => {
        throw new Error('Invalid JSON');
      },
    });
    await expect(request('/test')).rejects.toBeInstanceOf(ApiError);
  });
  it('reports transport failures and preserves explicit cancellation', async () => {
    vi.mocked(fetch).mockRejectedValue(new Error('Network failure'));
    await expect(request('/test')).rejects.toMatchObject({ status: 0 });
    const controller = new AbortController();
    controller.abort();
    await expect(request('/test', { signal: controller.signal })).rejects.toThrow(
      'Network failure',
    );
  });
  it.each(['invalid', 'null', '[]', '1'])('rejects malformed stream envelopes', (value) =>
    expect(parseStreamData(value)).toBeNull(),
  );
  it('accepts a stream object', () =>
    expect(parseStreamData('{"line":"raw"}')).toEqual({ line: 'raw' }));
});

describe('presentation boundaries', () => {
  it('distinguishes missing measurements from exact zero', () => {
    expect(formatBytes(0, 'en')).toBe('0 B');
    expect(formatBytes(1024, 'fr')).toBe('1 Ko');
    expect(formatBytes(0.5, 'en')).toBe('0.5 B');
    expect(formatBytes(-1, 'en')).toBe('…');
    expect(formatBytes(NaN, 'en')).toBe('…');
    expect(formatBytes(undefined, 'en')).toBe('…');
    expect(formatNumber(0, 'fr', 'ms')).toBe('0 ms');
    expect(formatNumber(3, 'en')).toBe('3');
    expect(formatNumber(Infinity, 'en')).toBe('…');
    expect(formatDate('raw source time', 'en')).toBe('raw source time');
    expect(formatDate('2026-11-27T12:00:00Z', 'en')).toContain('2026');
  });
  it('migrates and validates theme identifiers', () => {
    expect(resolveTheme('light')).toBe('lagon-electrique');
    expect(resolveTheme('invalid')).toBe('dark');
    expect(resolveTheme(null)).toBe('dark');
    for (const theme of themeIds) expect(resolveTheme(theme)).toBe(theme);
  });
  it('handles blocked storage and browser language fallback', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Blocked storage');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Blocked storage');
    });
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('fr-CH');
    expect(readPreference('test')).toBeNull();
    expect(() => writePreference('test', 'value')).not.toThrow();
    expect(initialLocale()).toBe('fr');
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('de-CH');
    expect(initialLocale()).toBe('en');
  });
  it('preserves native button, ref and form behavior with one busy indicator', () => {
    const ref = createRef<HTMLButtonElement>();
    const submit = vi.fn((event) => event.preventDefault());
    const { rerender } = render(
      <form onSubmit={submit}>
        <Button ref={ref} type="submit" icon="send">
          Send
        </Button>
      </form>,
    );
    fireEvent.click(screen.getByRole('button'));
    expect(submit).toHaveBeenCalledOnce();
    expect(ref.current).toBe(screen.getByRole('button'));
    rerender(
      <Button icon="send" busy>
        Send
      </Button>,
    );
    expect(screen.getByRole('button')).toBeDisabled();
    expect(screen.getByRole('button')).toHaveAttribute('aria-busy', 'true');
    expect(document.querySelectorAll('.button-icon svg')).toHaveLength(1);
  });
  it('renders localizable errors with escaped technical evidence', () => {
    renderInterface(
      <>
        <Feedback error={new ApiError(500, '<script>unsafe</script>')} />
        <Feedback message="Completed" />
        <Feedback error={new Error('Internal failure')} />
        <Loading />
      </>,
    );
    expect(screen.getAllByRole('alert')).toHaveLength(2);
    expect(document.querySelectorAll('script')).toHaveLength(0);
    expect(screen.getByText('<script>unsafe</script>')).toBeInTheDocument();
  });
  it.each(['healthy', 'offline', 'degraded', 'unconfigured', 'unknown', 'future-state'])(
    'renders an explicit service state for %s',
    (state) => {
      renderInterface(<ServiceStatus service={{ ...services[0], state }} />);
      expect(document.querySelector('.status')).not.toHaveTextContent('future-state');
    },
  );
  it('handles missing service observations', () => {
    renderInterface(<ServiceStatus />);
    expect(screen.getByText('unknown')).toBeInTheDocument();
  });
  it('requires the interface provider', () => {
    function Consumer() {
      useInterface();
      return null;
    }
    expect(() => render(<Consumer />)).toThrow('InterfaceProvider is required.');
  });
  it('restores focus on dialog close and guards busy cancellation', () => {
    const close = vi.fn();
    const previous = document.createElement('button');
    document.body.append(previous);
    previous.focus();
    const { rerender, unmount } = renderInterface(
      <Dialog title="Review" onClose={close}>
        <p>Target</p>
      </Dialog>,
    );
    fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }));
    expect(close).toHaveBeenCalledOnce();
    rerender(
      <InterfaceProvider>
        <Dialog title="Review" onClose={close} busy>
          <p>Target</p>
        </Dialog>
      </InterfaceProvider>,
    );
    fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }));
    expect(close).toHaveBeenCalledOnce();
    unmount();
    expect(previous).toHaveFocus();
    previous.remove();
  });
});

describe('operation lifecycle', () => {
  it('prevents concurrent submissions and releases failures', async () => {
    const task = deferred<void>();
    const operation = vi.fn(() => task.promise);
    const { result } = renderHook(useOperation);
    let first!: Promise<boolean>;
    await act(async () => {
      first = result.current.run('one', operation);
      expect(await result.current.run('two', operation)).toBe(false);
    });
    expect(operation).toHaveBeenCalledOnce();
    expect(result.current.pending).toBe('one');
    await act(async () => {
      task.reject(new Error('Failure'));
      expect(await first).toBe(false);
    });
    expect(result.current.error).toBeInstanceOf(Error);
    await act(async () => {
      expect(await result.current.run('retry', async () => {})).toBe(true);
    });
    expect(result.current.error).toBeNull();
    await waitFor(() => expect(result.current.pending).toBeNull());
  });
  it('finishes work without updating an unmounted consumer', async () => {
    const task = deferred<void>();
    const { result, unmount } = renderHook(useOperation);
    let pending!: Promise<boolean>;
    act(() => {
      pending = result.current.run('one', () => task.promise);
    });
    unmount();
    task.resolve();
    expect(await pending).toBe(true);
  });
});
