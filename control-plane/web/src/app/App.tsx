// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useRef, useState } from 'react';
import type { Page } from '../api/types';
import { useInterface } from './InterfaceContext';
import { Button } from '../components/Button';
import { InterfaceControls } from '../components/InterfaceControls';
import { SignOut } from '../components/SessionGate';
import { Feedback, Loading } from '../components/Feedback';
import { Overview } from '../features/Overview';
import { Services } from '../features/Services';
import { Models } from '../features/Models';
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
  { page: 'models', icon: 'models', group: 'operations' },
  { page: 'resources', icon: 'resources', group: 'operations' },
  { page: 'logs', icon: 'logs', group: 'operations' },
  { page: 'config', icon: 'settings', group: 'operations' },
  { page: 'maintenance', icon: 'maintenance', group: 'operations' },
];

export function App() {
  const { t } = useInterface();
  const [page, setPage] = useState<Page>('overview');
  const [menuOpen, setMenuOpen] = useState(false);
  const content = useRef<HTMLElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const state = useOverview();
  const intros: Record<Page, string> = {
    overview: t.overviewIntro,
    chat: t.chatIntro,
    services: t.servicesIntro,
    models: t.modelsIntro,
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
          <SignOut />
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
          <InterfaceControls />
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
          <section hidden={page !== 'models'} aria-label={t.tabs.models}>
            <Models active={page === 'models'} />
          </section>
          <section hidden={page !== 'resources'} aria-label={t.tabs.resources}>
            <Resources active={page === 'resources'} />
          </section>
          <section hidden={page !== 'chat'} aria-label={t.tabs.chat}>
            <Chat active={page === 'chat'} />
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
    </div>
  );
}
