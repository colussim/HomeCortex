// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useRef, useState } from 'react';
import type { Page } from '../api/types';
import { useInterface } from './InterfaceContext';
import { themes, type Locale, type Theme } from './preferences';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Feedback, Loading } from '../components/Feedback';
import { Overview } from '../features/Overview';
import { Services } from '../features/Services';
import { Resources } from '../features/Resources';
import { Chat } from '../features/Chat';
import { Logs } from '../features/Logs';
import { Configuration } from '../features/Configuration';
import { Maintenance } from '../features/Maintenance';
import { useOverview } from '../hooks/useOverview';
import type { IconName } from '../components/Icon';

const navigation: { page: Page; icon: IconName; group: 'daily' | 'operations' }[] = [
  { page: 'overview', icon: 'overview', group: 'daily' },
  { page: 'chat', icon: 'chat', group: 'daily' },
  { page: 'services', icon: 'services', group: 'operations' },
  { page: 'resources', icon: 'resources', group: 'operations' },
  { page: 'logs', icon: 'logs', group: 'operations' },
  { page: 'config', icon: 'settings', group: 'operations' },
  { page: 'maintenance', icon: 'maintenance', group: 'operations' },
];

function Appearance({ onClose }: { onClose: () => void }) {
  const { t, theme, setTheme } = useInterface();
  return (
    <Dialog title={t.appearance} onClose={onClose}>
      <p className="secondary">{t.appearanceIntro}</p>
      <fieldset className="theme-options">
        <legend className="sr-only">{t.appearance}</legend>
        {themes.map((item) => (
          <label className="theme-option" key={item.id}>
            <input
              type="radio"
              name="appearance"
              value={item.id}
              checked={theme === item.id}
              onChange={() => setTheme(item.id as Theme)}
            />
            <span>
              <strong>{item.id === 'dark' ? 'Obsidian Aurora' : item.name}</strong>
              <span className="theme-fonts">{item.fonts}</span>
              <span className="theme-swatches" aria-hidden="true">
                {item.swatches.map((color) => (
                  <span key={color} style={{ background: color }} />
                ))}
              </span>
            </span>
          </label>
        ))}
      </fieldset>
    </Dialog>
  );
}

export function App() {
  const { t, locale, setLocale } = useInterface();
  const [page, setPage] = useState<Page>('overview');
  const [menuOpen, setMenuOpen] = useState(false);
  const [appearanceOpen, setAppearanceOpen] = useState(false);
  const content = useRef<HTMLElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const state = useOverview();
  const intros: Record<Page, string> = {
    overview: t.overviewIntro,
    chat: t.chatIntro,
    services: t.servicesIntro,
    resources: t.monitoringIntro,
    logs: t.logsIntro,
    config: t.configIntro,
    maintenance: t.maintenanceIntro,
  };
  function navigate(next: Page) {
    setPage(next);
    setMenuOpen(false);
    requestAnimationFrame(() => content.current?.focus());
  }
  return (
    <div className="application" data-oa-context="admin">
      <a className="skip-link" href="#main-content">
        {t.skipContent}
      </a>
      <aside
        className="sidebar"
        data-open={menuOpen}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            setMenuOpen(false);
            menuButton.current?.focus();
          }
        }}
      >
        <div className="sidebar-heading">
          <div className="brand">
            <img src="/homecortex-logo.png" alt="" />
            <div>
              <strong>HomeCortex</strong>
              <span>Control Plane</span>
            </div>
          </div>
          <Button
            ref={menuButton}
            className="menu-button"
            icon={menuOpen ? 'close' : 'menu'}
            aria-controls="main-navigation"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((value) => !value)}
          >
            {menuOpen ? t.closeMenu : t.menu}
          </Button>
        </div>
        <nav id="main-navigation" className="navigation" aria-label={t.navigation}>
          {(['daily', 'operations'] as const).map((group) => (
            <div key={group} className="nav-group">
              <p className="nav-group-label">{t[group]}</p>
              {navigation
                .filter((item) => item.group === group)
                .map((item) => (
                  <Button
                    key={item.page}
                    icon={item.icon}
                    variant="ghost"
                    aria-current={page === item.page ? 'page' : undefined}
                    onClick={() => navigate(item.page)}
                  >
                    {t.tabs[item.page]}
                  </Button>
                ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot">
          <p>
            {t.local} · {state.system?.version ?? '…'}
          </p>
          <p className="oa-number">{state.system?.hostname ?? 'HomeCortex'}</p>
        </div>
      </aside>
      <div className="workspace">
        <div className="topbar">
          <p className="breadcrumb">
            HomeCortex <span aria-hidden="true">/</span> {t.tabs[page]}
          </p>
          <div className="topbar-controls">
            <label className="locale-field">
              {t.language}
              <select
                className="oa-field"
                value={locale}
                onChange={(event) => setLocale(event.target.value as Locale)}
              >
                <option value="fr">FR</option>
                <option value="en">EN</option>
              </select>
            </label>
            <Button icon="settings" onClick={() => setAppearanceOpen(true)}>
              {t.appearance}
            </Button>
          </div>
        </div>
        <main ref={content} id="main-content" className="content" tabIndex={-1}>
          {page !== 'overview' && (
            <header className="page-header">
              <p className="oa-kicker">{page === 'chat' ? t.directTest : t.operations}</p>
              <h1 className="oa-editorial-title">{t.tabs[page]}</h1>
              <p className="lead">{intros[page]}</p>
            </header>
          )}
          <Feedback error={state.error} />
          {state.stream === 'reconnecting' && page !== 'services' && (
            <p className="feedback warning" role="status">
              {t.streamReconnecting}
            </p>
          )}
          {state.loading && page === 'overview' && <Loading />}
          <section hidden={page !== 'overview'} aria-label={t.tabs.overview}>
            <Overview state={state} navigate={navigate} />
          </section>
          <section hidden={page !== 'services'} aria-label={t.tabs.services}>
            <Services state={state} />
          </section>
          <section hidden={page !== 'resources'} aria-label={t.tabs.resources}>
            <Resources active={page === 'resources'} />
          </section>
          <section hidden={page !== 'chat'} aria-label={t.tabs.chat}>
            <Chat />
          </section>
          <section hidden={page !== 'logs'} aria-label={t.tabs.logs}>
            <Logs active={page === 'logs'} services={state.services} />
          </section>
          <section hidden={page !== 'config'} aria-label={t.tabs.config}>
            <Configuration />
          </section>
          <section hidden={page !== 'maintenance'} aria-label={t.tabs.maintenance}>
            <Maintenance />
          </section>
        </main>
      </div>
      {appearanceOpen && <Appearance onClose={() => setAppearanceOpen(false)} />}
    </div>
  );
}
