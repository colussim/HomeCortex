// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useInterface } from '../app/InterfaceContext';
import { Chat } from '../features/Chat';
import { Configuration } from '../features/Configuration';
import { Logs } from '../features/Logs';
import { Maintenance } from '../features/Maintenance';
import { Services } from '../features/Services';
import { Overview } from '../features/Overview';
import type { OverviewState } from '../hooks/useOverview';
import {
  backup,
  deferred,
  fixtureResponse,
  MockEventSource,
  renderInterface,
  response,
  services,
} from './support';

const state: OverviewState = {
  services,
  system: { hostname: 'Host', os: 'darwin', arch: 'arm64', version: '1.2.1' },
  diagnostics: {
    model: 'CPU',
    cpu_cores: 8,
    memory_bytes: 8192,
    metal_compatible: true,
    profile: 'test',
    recommendation: 'Original evidence',
  },
  model: { model: 'configured-model', loaded: true, vram_bytes: 0, context_length: 4096 },
  error: null,
  loading: false,
  observedAt: 0,
  stream: 'live',
  refresh: vi.fn(async () => {}),
};
function LanguageSwitch() {
  const { setLocale } = useInterface();
  return (
    <button type="button" onClick={() => setLocale('fr')}>
      French
    </button>
  );
}
function postCalls() {
  return vi
    .mocked(fetch)
    .mock.calls.filter(([, options]) => options?.method === 'POST' || options?.method === 'PUT');
}

describe('overview and service controls', () => {
  it('shows source evidence and exact zero health measurements', () => {
    const navigate = vi.fn();
    renderInterface(<Overview state={state} navigate={navigate} />);
    expect(screen.getByText('0 ms')).toBeInTheDocument();
    expect(screen.getByText('0 B')).toBeInTheDocument();
    expect(screen.getByText('Original evidence')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Test Kira' }));
    fireEvent.click(screen.getByRole('button', { name: 'Inspect services' }));
    expect(navigate.mock.calls).toEqual([['chat'], ['services']]);
  });
  it('keeps missing observations and optional metadata explicit', () => {
    const missing = {
      ...state,
      services: [],
      system: undefined,
      diagnostics: undefined,
      model: undefined,
    };
    const { rerender } = renderInterface(<Overview state={missing} navigate={vi.fn()} />);
    expect(screen.getByText('No services are available yet.')).toBeInTheDocument();
    rerender(<></>);
    renderInterface(
      <Overview
        state={{ ...state, diagnostics: { metal_compatible: false }, model: { loaded: false } }}
        navigate={vi.fn()}
      />,
    );
    expect(screen.getByText('Metal unavailable')).toBeInTheDocument();
    expect(screen.getByText('model unloaded')).toBeInTheDocument();
  });
  it('starts only a managed service and reports acceptance', async () => {
    renderInterface(<Services state={state} />);
    fireEvent.click(screen.getByRole('button', { name: /Inspect Kira Core/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Start' }));
    await screen.findByText(/Request accepted/);
    expect(postCalls()[0][0]).toBe('/api/v1/services/homecortex-core/start');
    expect(state.refresh).toHaveBeenCalled();
  });
  it.each(['Stop', 'Restart'])('requires explicit confirmation before %s', async (name) => {
    renderInterface(<Services state={state} />);
    fireEvent.click(screen.getByRole('button', { name: /Inspect Kira Core/ }));
    fireEvent.click(screen.getByRole('button', { name }));
    expect(postCalls()).toHaveLength(0);
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Kira Core')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(postCalls()[0][0]).toBe(`/api/v1/services/homecortex-core/${name.toLowerCase()}`);
  });
  it('allows cancellation without an operational request', () => {
    renderInterface(<Services state={state} />);
    fireEvent.click(screen.getByRole('button', { name: /Inspect Kira Core/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(postCalls()).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('button', { name: 'Start' })).not.toBeInTheDocument();
  });
  it.each([
    ['Load', 'load'],
    ['Reload', 'restart'],
    ['Unload', 'unload'],
  ])('keeps %s scoped to the configured model', async (label, action) => {
    renderInterface(<Services state={state} />);
    fireEvent.click(screen.getByRole('button', { name: /Inspect Ollama/ }));
    fireEvent.click(screen.getByRole('button', { name: label }));
    await screen.findByText(/Request accepted/);
    expect(postCalls()[0][0]).toBe(`/api/v1/ollama/model/${action}`);
  });
  it('preserves observed service boundaries and technical error evidence', () => {
    renderInterface(
      <Services
        state={{
          ...state,
          services: services.map((item) => ({ ...item, error: 'Original diagnostic' })),
        }}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /Inspect Home Assistant/ }));
    expect(screen.queryByRole('button', { name: 'Start' })).not.toBeInTheDocument();
    expect(screen.getByText('Original diagnostic')).toBeInTheDocument();
  });
  it('reports action failures without accepting them', async () => {
    vi.mocked(fetch).mockResolvedValue(response({ error: 'Start rejected' }, 502));
    renderInterface(<Services state={{ ...state, stream: 'connecting', observedAt: undefined }} />);
    fireEvent.click(screen.getByRole('button', { name: /Inspect Kira Core/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Start' }));
    await screen.findByRole('alert');
    expect(screen.queryByText(/Request accepted/)).not.toBeInTheDocument();
  });
  it('retains confirmation context when restart fails', async () => {
    vi.mocked(fetch).mockRejectedValue(new Error('Transport failure'));
    renderInterface(<Services state={{ ...state, stream: 'reconnecting' }} />);
    fireEvent.click(screen.getByRole('button', { name: /Inspect Kira Core/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Restart' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }));
    await screen.findByRole('alert');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
  it('supports refreshing an empty list', () => {
    const refresh = vi.fn(async () => {});
    renderInterface(<Services state={{ ...state, services: [], refresh }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(refresh).toHaveBeenCalledOnce();
  });
});

describe('conversation behavior', () => {
  it('sends exact room context and preserves canonical content across languages', async () => {
    renderInterface(
      <>
        <Chat />
        <LanguageSwitch />
      </>,
    );
    fireEvent.change(screen.getByLabelText('Room'), { target: { value: 'salon' } });
    fireEvent.change(screen.getByLabelText('Your message'), {
      target: { value: '  Original message  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('Original assistant answer');
    expect(JSON.parse(String(postCalls()[0][1]?.body))).toEqual({
      text: 'Original message',
      room: 'salon',
    });
    fireEvent.click(screen.getByRole('button', { name: 'French' }));
    expect(screen.getByText('Original assistant answer')).toBeInTheDocument();
    expect(screen.getByText('Original message')).toBeInTheDocument();
    expect(screen.getByLabelText('Pièce')).toHaveValue('salon');
    expect(screen.getByRole('button', { name: 'Envoyer' })).toBeInTheDocument();
  });
  it('rejects blank input without a request', () => {
    renderInterface(<Chat />);
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: '  ' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Send' }).closest('form')!);
    expect(postCalls()).toHaveLength(0);
  });
  it('prevents duplicate sends while a request is unresolved', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockReturnValue(pending.promise);
    renderInterface(<Chat />);
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: 'Test' } });
    const form = screen.getByRole('button', { name: 'Send' }).closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(postCalls()).toHaveLength(1);
    expect(screen.getByLabelText('Room')).toBeDisabled();
    await act(async () => {
      pending.resolve(response({ reply: 'Completed' }));
    });
    await screen.findByText('Completed');
  });
  it.each([
    response({ error: 'Unavailable' }, 502),
    response({}),
    response({ error: 'Logical failure' }),
  ])('keeps ambiguous command failures visible without automatic retries', async (result) => {
    vi.mocked(fetch).mockResolvedValue(result);
    renderInterface(<Chat />);
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: 'Command' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText(/A home action may have executed/);
    expect(postCalls()).toHaveLength(1);
    expect(screen.getByLabelText('Room')).not.toBeDisabled();
  });
});

describe('configuration editing', () => {
  it('saves the exact file text and preserves edits after a rejected save', async () => {
    vi.mocked(fetch).mockImplementation(async (input, options) =>
      options?.method === 'PUT'
        ? response({ error: 'Invalid YAML' }, 422)
        : response(fixtureResponse(String(input))),
    );
    renderInterface(<Configuration />);
    const editor = await screen.findByLabelText('File contents');
    await waitFor(() => expect(editor).not.toBeDisabled());
    fireEvent.change(editor, { target: { value: 'invalid: [' } });
    expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Validate and save' }));
    await screen.findByText('Invalid YAML');
    expect(editor).toHaveValue('invalid: [');
    expect(JSON.parse(String(postCalls()[0][1]?.body))).toEqual({ content: 'invalid: [' });
  });
  it('clears the dirty state only after a successful save', async () => {
    renderInterface(<Configuration />);
    const editor = screen.getByLabelText('File contents');
    await waitFor(() => expect(editor).not.toBeDisabled());
    fireEvent.change(editor, { target: { value: 'llm: {}\n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Validate and save' }));
    await screen.findByText(/Configuration saved/);
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument();
    expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(true);
    expect(postCalls()[0][0]).toBe('/api/v1/files/config');
    expect(postCalls()).toHaveLength(1);
  });
  it('requires review before abandoning edits and preserves content on cancellation', async () => {
    renderInterface(<Configuration />);
    const editor = screen.getByLabelText('File contents');
    await waitFor(() => expect(editor).not.toBeDisabled());
    fireEvent.change(editor, { target: { value: 'Unsaved business content' } });
    fireEvent.change(screen.getByLabelText('File to edit'), { target: { value: 'prompt_fr' } });
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(editor).toHaveValue('Unsaved business content');
    expect(screen.getByLabelText('File to edit')).toHaveValue('config');
    fireEvent.change(screen.getByLabelText('File to edit'), { target: { value: 'prompt_fr' } });
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    await waitFor(() => expect(screen.getByLabelText('File to edit')).toHaveValue('prompt_fr'));
    await waitFor(() => expect(editor).not.toBeDisabled());
    expect(fetch).toHaveBeenCalledWith('/api/v1/files/prompt_fr', expect.anything());
  });
  it('ignores a late read from an abandoned file', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/config')
        ? pending.promise
        : response({ content: 'New prompt content' }),
    );
    renderInterface(<Configuration />);
    fireEvent.change(screen.getByLabelText('File to edit'), { target: { value: 'prompt_en' } });
    await waitFor(() =>
      expect(screen.getByLabelText('File contents')).toHaveValue('New prompt content'),
    );
    await act(async () => {
      pending.resolve(response({ content: 'Obsolete content' }));
    });
    expect(screen.getByLabelText('File contents')).toHaveValue('New prompt content');
  });
  it('supports retrying a failed read without enabling save', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response({}, 502));
    renderInterface(<Configuration />);
    await screen.findByRole('alert');
    expect(screen.getByRole('button', { name: 'Validate and save' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getByLabelText('File contents')).not.toBeDisabled());
  });
  it('supports every existing allowed prompt file', async () => {
    renderInterface(<Configuration />);
    await waitFor(() => expect(screen.getByLabelText('File contents')).not.toBeDisabled());
    for (const file of ['prompt_fr', 'prompt_suffix_fr', 'prompt_en', 'prompt_suffix_en']) {
      fireEvent.change(screen.getByLabelText('File to edit'), { target: { value: file } });
      await waitFor(() => expect(screen.getByLabelText('File contents')).not.toBeDisabled());
      expect(fetch).toHaveBeenCalledWith(`/api/v1/files/${file}`, expect.anything());
    }
  });
});

describe('backup and restore safety', () => {
  it('creates a backup with the selected TTS option', async () => {
    renderInterface(<Maintenance />);
    await screen.findByRole('heading', { name: backup.name });
    fireEvent.click(screen.getByLabelText('Include TTS cache'));
    fireEvent.click(screen.getByRole('button', { name: 'Create backup' }));
    await screen.findByText('Backup created.');
    expect(JSON.parse(String(postCalls()[0][1]?.body))).toEqual({ include_tts_cache: true });
  });
  it('does not restore before target review and confirmation', async () => {
    renderInterface(<Maintenance />);
    await screen.findByRole('heading', { name: backup.name });
    fireEvent.click(screen.getByRole('button', { name: /Restore backup sample/ }));
    expect(postCalls()).toHaveLength(0);
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(backup.name)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore' }));
    await screen.findByText('Backup restored. Kira is restarting.');
    expect(postCalls()[0][0]).toBe('/api/v1/backups/backup%20sample.zip/restore');
  });
  it('preserves the review dialog when restoration fails', async () => {
    vi.mocked(fetch).mockImplementation(async (input, options) =>
      options?.method === 'POST'
        ? response({ error: 'Restore failed' }, 500)
        : response(fixtureResponse(String(input))),
    );
    renderInterface(<Maintenance />);
    await screen.findByRole('heading', { name: backup.name });
    fireEvent.click(screen.getByRole('button', { name: /Restore backup sample/ }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Restore' }));
    await screen.findByText('Restore failed');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
  it('recovers a failed backup operation', async () => {
    vi.mocked(fetch).mockImplementation(async (input, options) =>
      options?.method === 'POST' ? response({}, 500) : response(fixtureResponse(String(input))),
    );
    renderInterface(<Maintenance />);
    await screen.findByRole('heading', { name: backup.name });
    fireEvent.click(screen.getByRole('button', { name: 'Create backup' }));
    await screen.findByRole('alert');
    expect(screen.getByRole('button', { name: 'Create backup' })).not.toBeDisabled();
    expect(screen.queryByText('Backup created.')).not.toBeInTheDocument();
  });
  it('distinguishes unavailable backup lists from an empty list', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(response({}, 500))
      .mockResolvedValue(response({ backups: [] }));
    renderInterface(<Maintenance />);
    await screen.findByRole('alert');
    expect(screen.queryByText('No backups available.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await screen.findByText('No backups available.');
  });
  it('displays optional archive attributes without claiming secrets', async () => {
    vi.mocked(fetch).mockResolvedValue(
      response({
        backups: [
          {
            ...backup,
            includes_secrets: false,
            includes_tts_cache: false,
            created_at: 'Raw timestamp',
          },
        ],
      }),
    );
    renderInterface(<Maintenance />);
    await screen.findByText('No secrets declared');
    expect(screen.getByText(/Raw timestamp/)).toBeInTheDocument();
    expect(screen.queryByText('Voice cache included')).not.toBeInTheDocument();
  });
});

describe('masked log stream', () => {
  it('bounds displayed history, filters locally and preserves evidence', () => {
    renderInterface(<Logs services={services} active />);
    const stream = MockEventSource.instances[0];
    act(() => {
      stream.onopen?.();
      for (let index = 0; index < 503; index++) stream.message({ line: `raw line ${index}` });
      stream.message('not JSON');
    });
    const terminal = screen.getByLabelText('Service logs');
    expect(terminal.textContent?.split('\n')).toHaveLength(500);
    expect(terminal).not.toHaveTextContent('raw line 0\n');
    fireEvent.change(screen.getByLabelText('Filter display'), { target: { value: 'line 502' } });
    expect(terminal).toHaveTextContent('raw line 502');
    fireEvent.change(screen.getByLabelText('Filter display'), { target: { value: 'missing' } });
    expect(terminal).toHaveTextContent('No lines match');
    fireEvent.change(screen.getByLabelText('Filter display'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Clear display' }));
    expect(terminal).toHaveTextContent('Waiting for new log lines');
  });
  it('closes paused and inactive streams without losing existing lines', () => {
    const { rerender, unmount } = renderInterface(<Logs services={[]} active />);
    const stream = MockEventSource.instances[0];
    act(() => stream.message({ line: 'Original log evidence' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(stream.close).toHaveBeenCalled();
    expect(screen.getByText('Display paused')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    expect(MockEventSource.instances).toHaveLength(2);
    expect(screen.getByLabelText('Service logs')).toHaveTextContent('Original log evidence');
    act(() => MockEventSource.instances[1].onerror?.());
    expect(screen.getByText(/Stream disconnected/)).toBeInTheDocument();
    rerender(<></>);
    unmount();
    expect(MockEventSource.instances[1].close).toHaveBeenCalled();
  });
  it('does not open a stream for an inactive screen', () => {
    renderInterface(<Logs services={services} active={false} />);
    expect(MockEventSource.instances).toHaveLength(0);
  });
});
