// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SessionGate, SignOut } from '../components/SessionGate';
import { request } from '../api/client';
import { renderInterface, response } from './support';

function openGate() {
  return renderInterface(
    <SessionGate>
      <p>Protected dashboard</p>
    </SessionGate>,
  );
}

describe('secure session presentation', () => {
  it('checks authentication before mounting protected screens and signs in without storing the token', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response({ authenticated: false }));
    openGate();
    expect(screen.queryByText('Protected dashboard')).not.toBeInTheDocument();
    const field = await screen.findByLabelText('Administrator token');
    const token = 'synthetic-administrator-token-for-testing';
    fireEvent.change(field, { target: { value: token } });
    let resolve!: (value: Response) => void;
    vi.mocked(fetch).mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
    fireEvent.submit(field.closest('form')!);
    fireEvent.submit(field.closest('form')!);
    expect(field).toHaveValue('');
    expect(field).toBeDisabled();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch).toHaveBeenLastCalledWith(
      '/auth/session',
      expect.objectContaining({ method: 'POST', headers: { Authorization: `Bearer ${token}` } }),
    );
    await act(async () => resolve(response({ authenticated: true })));
    expect(await screen.findByText('Protected dashboard')).toBeVisible();
    expect(JSON.stringify(localStorage)).not.toContain(token);
    expect(JSON.stringify(sessionStorage)).not.toContain(token);
    act(() => window.dispatchEvent(new Event('homecortex:unauthorized')));
    expect(screen.queryByText('Protected dashboard')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Your session has expired');
  });

  it.each([[response({}, 503)], [response({ authenticated: 'invalid' })], [response(null)]])(
    'handles unavailable or invalid session checks',
    async (reply) => {
      vi.mocked(fetch).mockResolvedValueOnce(reply);
      openGate();
      expect(await screen.findByRole('alert')).toHaveTextContent('secure session is unavailable');
    },
  );

  it.each([
    [response({}, 401), 'Invalid token'],
    [response({}, 429), 'Too many attempts'],
    [response({ authenticated: false }), 'Invalid token'],
    [response(null), 'Invalid token'],
  ])('presents safe localized sign in failures', async (reply, message) => {
    vi.mocked(fetch).mockResolvedValueOnce(response({ authenticated: false }));
    openGate();
    const field = await screen.findByLabelText('Administrator token');
    fireEvent.change(field, { target: { value: 'synthetic-administrator-token-for-testing' } });
    vi.mocked(fetch).mockResolvedValueOnce(reply);
    fireEvent.submit(field.closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    fireEvent.change(screen.getByLabelText('Language'), { target: { value: 'fr' } });
    expect(screen.getByLabelText('Jeton administrateur')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Apparence' }));
    expect(screen.getByRole('dialog')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }));
  });

  it('handles network failures and aborts late sign in results when the session expires', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response({ authenticated: false }));
    openGate();
    const field = await screen.findByLabelText('Administrator token');
    fireEvent.change(field, { target: { value: 'synthetic-administrator-token-for-testing' } });
    vi.mocked(fetch).mockRejectedValueOnce(new Error('private connection error'));
    fireEvent.submit(field.closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid token');
    let resolve!: (value: Response) => void;
    vi.mocked(fetch).mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
    fireEvent.submit(field.closest('form')!);
    act(() => window.dispatchEvent(new Event('homecortex:unauthorized')));
    await act(async () => resolve(response({ authenticated: true })));
    expect(screen.queryByText('Protected dashboard')).not.toBeInTheDocument();
  });

  it('uses an existing session and reacts to API authentication rejection', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response({ authenticated: true }));
    openGate();
    expect(await screen.findByText('Protected dashboard')).toBeVisible();
    vi.mocked(fetch).mockResolvedValueOnce(response({ error: 'authentication required' }, 401));
    await act(async () => {
      await expect(request('/api/v1/system')).rejects.toThrow();
    });
    expect(screen.getByLabelText('Administrator token')).toBeVisible();
  });

  it('cancels pending session checks and sign in during unmount', async () => {
    let resolve!: (value: Response) => void;
    vi.mocked(fetch).mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
    const view = openGate();
    const options = vi.mocked(fetch).mock.calls[0][1];
    view.unmount();
    expect(options?.signal?.aborted).toBe(true);
    await act(async () => resolve(response({ authenticated: true })));
  });
});

describe('sign out', () => {
  it('revokes the server session and reports connection failures', async () => {
    const expired = vi.fn();
    window.addEventListener('homecortex:signed-out', expired);
    renderInterface(<SignOut />);
    vi.mocked(fetch).mockResolvedValueOnce(response(null, 204));
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(expired).toHaveBeenCalledOnce());
    vi.mocked(fetch).mockResolvedValueOnce(response(null, 503));
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Sign out failed');
    window.removeEventListener('homecortex:signed-out', expired);
  });
});
