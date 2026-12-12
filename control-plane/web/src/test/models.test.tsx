// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Models } from '../features/Models';
import { ModelOperation } from '../features/ModelOperation';
import { useModels } from '../hooks/useModels';
import { InterfaceProvider, useInterface } from '../app/InterfaceContext';
import type { ModelJob, ModelLibrary } from '../api/types';
import { deferred, modelLibrary, renderInterface, response } from './support';

const job: ModelJob = {
  id: 'operation',
  kind: 'pull',
  model: 'new:latest',
  state: 'running',
  phase: 'downloading',
  completed_bytes: 50,
  total_bytes: 100,
};
function serve(data: ModelLibrary) {
  vi.mocked(fetch).mockImplementation(async (_input, options) =>
    response(options?.method === 'POST' ? job : data),
  );
}
function postCalls() {
  return vi.mocked(fetch).mock.calls.filter(([, options]) => options?.method === 'POST');
}
function SwitchLanguage() {
  const { setLocale } = useInterface();
  return <button onClick={() => setLocale('fr')}>French</button>;
}

describe('model library', () => {
  it('separates active and configured models and protects loaded models', async () => {
    serve(modelLibrary);
    renderInterface(<Models active />);
    await screen.findByRole('heading', { name: 'Installed models' });
    expect(screen.getByRole('button', { name: 'Use model active:latest' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Delete model active:latest' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Use model other:latest' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Delete model other:latest' })).toBeEnabled();
    expect(screen.getByText('32,768')).toBeInTheDocument();
  });
  it('downloads a trimmed model tag without changing configuration', async () => {
    serve(modelLibrary);
    renderInterface(<Models active />);
    const input = await screen.findByRole('textbox', { name: 'Ollama model name' });
    expect(screen.getByRole('button', { name: 'Download model' })).toBeDisabled();
    fireEvent.change(input, { target: { value: '  qwen3.5:4b  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Download model' }));
    await waitFor(() => expect(postCalls()).toHaveLength(1));
    expect(postCalls()[0]).toEqual([
      '/api/v1/ollama/models/pull',
      expect.objectContaining({
        body: '{"model":"qwen3.5:4b"}',
        headers: { 'Content-Type': 'application/json' },
      }),
    ]);
    await waitFor(() => expect(input).toHaveValue(''));
  });
  it.each(['activate', 'delete'] as const)(
    'confirms %s with the latest revision and prevents duplicate submissions',
    async (action) => {
      serve(modelLibrary);
      const pending = deferred<Response>();
      vi.mocked(fetch).mockImplementation(async (_input, options) =>
        options?.method === 'POST' ? pending.promise : response(modelLibrary),
      );
      renderInterface(<Models active />);
      await screen.findByRole('heading', { name: 'Installed models' });
      fireEvent.click(
        screen.getByRole('button', {
          name: `${action === 'activate' ? 'Use model' : 'Delete model'} other:latest`,
        }),
      );
      const dialog = screen.getByRole('dialog');
      expect(postCalls()).toHaveLength(0);
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      fireEvent.click(
        screen.getByRole('button', {
          name: `${action === 'activate' ? 'Use model' : 'Delete model'} other:latest`,
        }),
      );
      const confirm = within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' });
      fireEvent.click(confirm);
      fireEvent.click(confirm);
      expect(postCalls()).toHaveLength(1);
      expect(postCalls()[0]).toEqual([
        `/api/v1/ollama/models/${action}`,
        expect.objectContaining({
          headers: { 'Content-Type': 'application/json', 'If-Match': '"fixture-revision"' },
        }),
      ]);
      expect(confirm).toBeDisabled();
      await act(async () => pending.resolve(response(job, 202)));
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    },
  );
  it('keeps a rejected operation in its dialog and localizes a live language change', async () => {
    vi.mocked(fetch).mockImplementation(async (_input, options) =>
      options?.method === 'POST'
        ? response({ error: 'model_protected' }, 409)
        : response(modelLibrary),
    );
    renderInterface(
      <>
        <Models active />
        <SwitchLanguage />
      </>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Delete model other:latest' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }));
    await screen.findByRole('alert');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'French' }));
    expect(screen.getByRole('dialog', { name: 'Supprimer ce modèle ?' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirmer' })).toBeInTheDocument();
  });
  it('reports an unavailable runtime, disabled activation and an empty library', async () => {
    serve({
      ...modelLibrary,
      active: null,
      activation_supported: false,
      backend: 'openai',
      models: [],
    });
    renderInterface(<Models active />);
    await screen.findByText('Runtime not available');
    expect(
      screen.getByText('No models are installed. Add a model to get started.'),
    ).toBeInTheDocument();
    expect(screen.getByText(/Automatic activation is unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/Select the Ollama backend/)).toBeInTheDocument();
  });
  it('refreshes after a load error and displays a running operation', async () => {
    vi.mocked(fetch)
      .mockRejectedValueOnce(new Error('Synthetic transport failure'))
      .mockResolvedValue(response({ ...modelLibrary, busy: true, operation: job }));
    renderInterface(<Models active />);
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await screen.findByRole('progressbar');
    expect(screen.getByRole('button', { name: 'Download model' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Use model other:latest' })).toBeDisabled();
  });
  it('shows loading until the first observation', () => {
    vi.mocked(fetch).mockReturnValue(deferred<Response>().promise);
    renderInterface(<Models active />);
    expect(screen.getByText('Loading')).toBeInTheDocument();
  });
});

describe('model operation feedback', () => {
  it('cancels a download and refreshes its server state', async () => {
    const refresh = vi.fn();
    renderInterface(<ModelOperation job={job} refresh={refresh} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel download' }));
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
    expect(postCalls()[0][0]).toBe('/api/v1/ollama/models/cancel');
  });
  it('shows cancellation errors and disables a second cancellation', async () => {
    vi.mocked(fetch).mockResolvedValue(response({ error: 'model_operation_invalid' }, 409));
    const { rerender } = renderInterface(<ModelOperation job={job} refresh={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel download' }));
    await screen.findByRole('alert');
    rerender(
      <InterfaceProvider>
        <ModelOperation job={{ ...job, phase: 'cancelling', total_bytes: 0 }} refresh={vi.fn()} />
      </InterfaceProvider>,
    );
    expect(screen.getByRole('button', { name: 'Cancel download' })).toBeDisabled();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });
  it.each(['succeeded', 'failed', 'cancelled'] as const)(
    'renders terminal %s feedback without a busy indicator',
    (state) => {
      renderInterface(
        <ModelOperation
          job={{
            ...job,
            kind: 'activate',
            state,
            error_code: 'unknown_code',
            rollback: state === 'failed' ? 'failed' : 'succeeded',
          }}
          refresh={vi.fn()}
        />,
      );
      expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Cancel download' })).not.toBeInTheDocument();
      if (state === 'failed')
        expect(screen.getByRole('alert')).toHaveTextContent(
          'The operation could not be completed.',
        );
    },
  );
  it('uses a localized error explanation for a protected model', () => {
    renderInterface(
      <ModelOperation
        job={{ ...job, state: 'failed', error_code: 'model_protected' }}
        refresh={vi.fn()}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Select another model');
  });
});

describe('model polling lifecycle', () => {
  it('stays idle off screen and ignores an aborted observation', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockReturnValue(pending.promise);
    const { result, rerender, unmount } = renderHook(({ active }) => useModels(active), {
      initialProps: { active: false },
    });
    expect(fetch).not.toHaveBeenCalled();
    rerender({ active: true });
    expect(fetch).toHaveBeenCalledOnce();
    unmount();
    await act(async () => pending.resolve(response(modelLibrary)));
    expect(result.current.data).toBeUndefined();
  });
  it('polls busy state and cancels timers after leaving the page', async () => {
    vi.useFakeTimers();
    serve({ ...modelLibrary, busy: true, operation: job });
    const { result, rerender } = renderHook(({ active }) => useModels(active), {
      initialProps: { active: true },
    });
    await act(async () => {});
    expect(result.current.data?.busy).toBe(true);
    await act(async () => vi.advanceTimersByTime(1000));
    expect(fetch).toHaveBeenCalledTimes(2);
    rerender({ active: false });
    await act(async () => vi.advanceTimersByTime(10000));
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
