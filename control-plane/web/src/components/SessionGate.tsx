// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useInterface } from '../app/InterfaceContext';
import { Button } from './Button';
import { Busy } from './Busy';
import { Icon } from './Icon';
import { InterfaceControls } from './InterfaceControls';

const expiredEvent = 'homecortex:unauthorized';

export function SessionGate({ children }: { children: ReactNode }) {
  const { t } = useInterface();
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [token, setToken] = useState('');
  const [error, setError] = useState<
    'loginFailed' | 'loginLimited' | 'sessionExpired' | 'sessionUnavailable' | null
  >(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/auth/session', {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]),
      credentials: 'same-origin',
      cache: 'no-store',
    })
      .then(async (response) => {
        if (!response.ok) throw new Error('Session check failed.');
        const body: unknown = await response.json();
        if (
          !body ||
          typeof body !== 'object' ||
          !('authenticated' in body) ||
          typeof body.authenticated !== 'boolean'
        )
          throw new Error('Invalid session response.');
        if (!controller.signal.aborted) setAuthenticated(body.authenticated);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setError('sessionUnavailable');
          setAuthenticated(false);
        }
      });
    const expired = (event: Event) => {
      controller.abort();
      pending.current?.abort();
      pending.current = null;
      setToken('');
      setBusy(false);
      setAuthenticated(false);
      setError(event.type === 'homecortex:signed-out' ? null : 'sessionExpired');
    };
    window.addEventListener(expiredEvent, expired);
    window.addEventListener('homecortex:signed-out', expired);
    return () => {
      controller.abort();
      pending.current?.abort();
      window.removeEventListener(expiredEvent, expired);
      window.removeEventListener('homecortex:signed-out', expired);
    };
  }, []);

  async function signIn(event: FormEvent) {
    event.preventDefault();
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const credential = token;
    setToken('');
    setBusy(true);
    setError(null);
    try {
      const response = await fetch('/auth/session', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { Authorization: `Bearer ${credential}` },
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]),
      });
      const body: unknown = await response.json();
      if (!controller.signal.aborted) {
        if (
          response.ok &&
          body &&
          typeof body === 'object' &&
          'authenticated' in body &&
          body.authenticated === true
        )
          setAuthenticated(true);
        else setError(response.status === 429 ? 'loginLimited' : 'loginFailed');
      }
    } catch {
      if (!controller.signal.aborted) setError('loginFailed');
    } finally {
      if (pending.current === controller) pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (authenticated) return children;
  return (
    <main className="login-shell" data-oa-context="admin">
      <header className="login-header">
        <div className="brand">
          <img src="/homecortex-logo.png" alt="" />
          <strong>HomeCortex</strong>
        </div>
        <InterfaceControls />
      </header>
      <section className="panel login-panel">
        <p className="oa-kicker">Control Plane</p>
        <h1 className="oa-editorial-title">{t.loginTitle}</h1>
        <p className="lead">{t.loginIntro}</p>
        {authenticated === null ? (
          <div role="status">
            <Busy />
            <span>{t.sessionChecking}</span>
          </div>
        ) : (
          <form onSubmit={(event) => void signIn(event)}>
            <label className="field-label">
              {t.tokenLabel}
              <input
                className="oa-field"
                type="password"
                autoComplete="off"
                required
                minLength={32}
                maxLength={1024}
                value={token}
                disabled={busy}
                onChange={(event) => setToken(event.target.value)}
              />
            </label>
            {error && (
              <p className="feedback feedback--error" role="alert">
                {t[error]}
              </p>
            )}
            <Button type="submit" variant="primary" icon="key" busy={busy}>
              {t.signIn}
            </Button>
          </form>
        )}
        <p className="secondary">{t.loginPrivacy}</p>
        <p className="login-transport">
          <Icon name="shield" />
          {t.secureSession}
        </p>
      </section>
    </main>
  );
}

export function SignOut() {
  const { t } = useInterface();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  async function signOut() {
    setBusy(true);
    setFailed(false);
    try {
      const response = await fetch('/auth/session', {
        method: 'DELETE',
        credentials: 'same-origin',
        signal: AbortSignal.timeout(10_000),
      });
      if (!response.ok) throw new Error('Sign out failed.');
      window.dispatchEvent(new Event('homecortex:signed-out'));
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button icon="signOut" busy={busy} onClick={() => void signOut()}>
        {t.signOut}
      </Button>
      {failed && (
        <p className="feedback feedback--error" role="alert">
          {t.signOutFailed}
        </p>
      )}
    </>
  );
}
