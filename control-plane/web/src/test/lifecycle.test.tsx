// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { App } from '../app/App';
import { useOverview } from '../hooks/useOverview';
import { Resources } from '../features/Resources';
import {
  deferred,
  fixtureResponse,
  MockEventSource,
  renderInterface,
  response,
  sample,
  services,
} from './support';

describe('service observation lifecycle', () => {
  it('loads the current API snapshot and closes subscriptions on unmount', async () => {
    const { result, unmount } = renderHook(useOverview);
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.services).toEqual(services);
    expect(result.current.model?.model).toBe('configured-model');
    expect(result.current.observedAt).toBeGreaterThan(0);
    act(() => MockEventSource.instances[0].onopen?.());
    expect(result.current.stream).toBe('live');
    act(() => MockEventSource.instances[0].onerror?.());
    expect(result.current.stream).toBe('reconnecting');
    unmount();
    expect(MockEventSource.instances[0].close).toHaveBeenCalled();
    expect(vi.mocked(fetch).mock.calls[0][1]?.signal?.aborted).toBe(true);
  });
  it('does not replace a newer event with a late initial API response', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/services')
        ? pending.promise
        : response(fixtureResponse(String(input))),
    );
    const { result } = renderHook(useOverview);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    const latest = [{ ...services[0], state: 'offline', healthy: false }];
    act(() => MockEventSource.instances[0].message({ services: latest }, 'services'));
    await act(async () => {
      pending.resolve(response({ services }));
    });
    expect(result.current.services).toEqual(latest);
    expect(result.current.stream).toBe('live');
  });
  it('keeps malformed events neutral and retains verified evidence', async () => {
    const { result } = renderHook(useOverview);
    await waitFor(() => expect(result.current.loading).toBe(false));
    for (const value of [
      'bad JSON',
      { services: [null] },
      { services: [{ id: 1 }] },
      { services: {} },
    ]) {
      act(() => MockEventSource.instances[0].message(value, 'services'));
      expect(result.current.stream).toBe('reconnecting');
      expect(result.current.services).toEqual(services);
    }
  });
  it('preserves available fields when an optional or required endpoint fails', async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      [
        '/api/v1/services',
        '/api/v1/system',
        '/api/v1/diagnostics',
        '/api/v1/ollama/model',
      ].includes(String(input))
        ? response({}, 500)
        : response({}),
    );
    const { result } = renderHook(useOverview);
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.error).toBeTruthy();
    expect(result.current.system).toBeUndefined();
    expect(result.current.diagnostics).toBeUndefined();
    expect(result.current.model).toBeUndefined();
  });
  it('ignores an explicitly aborted refresh after unmount', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockReturnValue(pending.promise);
    const { unmount } = renderHook(useOverview);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    unmount();
    await act(async () => {
      pending.resolve(response({ services }));
    });
    expect(vi.mocked(fetch).mock.calls.every(([, options]) => options?.signal?.aborted)).toBe(true);
  });
});

describe('resource sampling', () => {
  it('starts only when active, shows exact zero and stops on navigation', async () => {
    const { rerender, unmount } = renderInterface(<Resources active={false} />);
    expect(fetch).not.toHaveBeenCalled();
    rerender(<></>);
    unmount();
    const view = renderInterface(<Resources active />);
    await screen.findByText('0 B/s');
    expect(screen.getByText('1 KB/s')).toBeInTheDocument();
    expect(screen.getByText(/whole host/)).toBeInTheDocument();
    const paths = [...document.querySelectorAll('.trend path')].map((path) =>
      path.getAttribute('d'),
    );
    expect(paths.every((path) => !path?.includes('NaN'))).toBe(true);
    view.unmount();
    expect(vi.mocked(fetch).mock.calls[0][1]?.signal?.aborted).toBe(true);
  });
  it('retries failed measurements and bounds history to sixty samples', async () => {
    vi.useFakeTimers();
    let count = 0;
    vi.mocked(fetch).mockImplementation(async () => {
      count += 1;
      return count === 1
        ? response({}, 503)
        : response({
            ...sample,
            time: new Date(Date.parse(sample.time) + count * 2000).toISOString(),
            cpu_percent: count === 4 ? null : count,
          });
    });
    renderInterface(<Resources active />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('Measurements unavailable');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(124000);
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(count).toBe(63);
    const path = document.querySelector('.trend path')!.getAttribute('d')!;
    expect((path.match(/[ML]/g) ?? []).length).toBe(59);
    expect(path).not.toMatch(/NaN|Infinity/);
  });
  it('handles a failed request after disposal without scheduling more work', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockReturnValue(pending.promise);
    const view = renderInterface(<Resources active />);
    view.unmount();
    await act(async () => {
      pending.reject(new Error('Cancelled'));
    });
    expect(fetch).toHaveBeenCalledOnce();
  });
  it('prunes old samples when slow responses extend the sampling interval', async () => {
    vi.useFakeTimers();
    let count = 0;
    vi.mocked(fetch).mockImplementation(() => {
      count += 1;
      const result = response({ ...sample, time: new Date().toISOString() });
      return count === 1
        ? Promise.resolve(result)
        : new Promise((resolve) => setTimeout(() => resolve(result), 45_000));
    });
    renderInterface(<Resources active />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(141_000);
    });
    const path = document.querySelector('.trend path')!.getAttribute('d')!;
    expect((path.match(/[ML]/g) ?? []).length).toBe(3);
  });
  it('labels stale measurements explicitly after a subsequent sample fails', async () => {
    vi.useFakeTimers();
    vi.mocked(fetch)
      .mockResolvedValueOnce(response(sample))
      .mockRejectedValue(new Error('Lost connection'));
    renderInterface(<Resources active />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('latest sample may be outdated');
  });
});

describe('application shell', () => {
  it('preserves drafts and chat results when navigating between existing pages', async () => {
    renderInterface(<App />);
    await screen.findByText('configured-model');
    const navigation = screen.getByRole('navigation');
    fireEvent.click(within(navigation).getByRole('button', { name: 'Conversation' }));
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: 'Draft message' } });
    fireEvent.click(within(navigation).getByRole('button', { name: 'Configuration' }));
    const editor = screen.getByLabelText('File contents');
    await waitFor(() => expect(editor).not.toBeDisabled());
    fireEvent.change(editor, { target: { value: 'Unsaved YAML' } });
    fireEvent.click(within(navigation).getByRole('button', { name: 'Conversation' }));
    expect(screen.getByLabelText('Your message')).toHaveValue('Draft message');
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('Original assistant answer');
    fireEvent.click(within(navigation).getByRole('button', { name: 'Configuration' }));
    expect(screen.getByLabelText('File contents')).toHaveValue('Unsaved YAML');
    for (const page of ['Services', 'Resources', 'Logs', 'Maintenance', 'Overview'])
      fireEvent.click(within(navigation).getByRole('button', { name: page }));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('A home that listens.');
  });
  it('changes all five official themes and preserves language switching', async () => {
    renderInterface(<App />);
    await screen.findByText('configured-model');
    const trigger = screen.getByRole('button', { name: 'Appearance' });
    trigger.focus();
    fireEvent.click(trigger);
    for (const radio of screen.getAllByRole('radio')) {
      fireEvent.click(radio);
      expect(document.documentElement.dataset.oaTheme).toBe((radio as HTMLInputElement).value);
      expect(localStorage.getItem('homecortex-theme')).toBe((radio as HTMLInputElement).value);
    }
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(trigger).toHaveFocus();
    fireEvent.change(screen.getByLabelText('Language'), { target: { value: 'fr' } });
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Une maison à l’écoute.');
    expect(document.documentElement.lang).toBe('fr');
  });
  it('restores migrated light preferences when storage is read only', async () => {
    localStorage.setItem('homecortex-theme', 'light');
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Blocked');
    });
    renderInterface(<App />);
    expect(document.documentElement.dataset.oaTheme).toBe('lagon-electrique');
    fireEvent.click(screen.getByRole('button', { name: 'Appearance' }));
    fireEvent.click(screen.getByRole('radio', { name: /Cobalt éditorial/ }));
    expect(document.documentElement.dataset.oaTheme).toBe('cobalt-editorial');
  });
  it('provides expanded menu semantics and Escape focus restoration', () => {
    renderInterface(<App />);
    const menu = screen.getByRole('button', { name: 'Menu' });
    fireEvent.click(menu);
    expect(menu).toHaveAttribute('aria-expanded', 'true');
    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(menu).toHaveAttribute('aria-expanded', 'false');
    expect(menu).toHaveFocus();
  });
  it('announces disconnected observations without claiming freshness', async () => {
    renderInterface(<App />);
    await screen.findByText('configured-model');
    act(() => MockEventSource.instances[0].onerror?.());
    expect(screen.getByRole('status')).toHaveTextContent('displayed states may be outdated');
  });
});
