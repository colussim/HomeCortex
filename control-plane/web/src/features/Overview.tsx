// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useInterface } from '../app/InterfaceContext';
import { formatBytes, formatNumber } from '../app/format';
import { Button } from '../components/Button';
import { ServiceStatus } from '../components/ServiceStatus';
import type { Page } from '../api/types';
import type { OverviewState } from '../hooks/useOverview';

export function Overview({
  state,
  navigate,
}: {
  state: OverviewState;
  navigate: (page: Page) => void;
}) {
  const { t, locale } = useInterface();
  const { services, model, diagnostics, system } = state;
  const core = services.find((service) => service.id === 'homecortex-core');
  return (
    <>
      <header className="hero">
        <p className="oa-kicker">{t.overviewKicker}</p>
        <h1 className="oa-editorial-title">{t.overviewTitle}</h1>
        <p className="lead">{t.overviewIntro}</p>
        <Button icon="chat" variant="primary" onClick={() => navigate('chat')}>
          {t.testKira}
        </Button>
      </header>
      <div className="overview-grid">
        <section className="oa-surface panel">
          <div className="section-heading">
            <h2>{t.serviceHealth}</h2>
            <span className="meta">
              {services.length
                ? `${services.filter((service) => service.healthy).length} / ${services.length}`
                : '…'}
            </span>
          </div>
          {services.length === 0 && <p className="secondary">{t.noServices}</p>}
          <div className="service-summary">
            {services.map((service) => (
              <div className="summary-row" key={service.id}>
                <div>
                  <strong>{service.name}</strong>
                  <p className="meta">
                    {t.descriptions[service.id as keyof typeof t.descriptions] ??
                      service.description}
                  </p>
                </div>
                <ServiceStatus service={service} />
              </div>
            ))}
          </div>
          <Button icon="eye" onClick={() => navigate('services')}>
            {t.inspectServices}
          </Button>
        </section>
        <section className="oa-surface panel model-panel">
          <p className="oa-kicker">{t.inference}</p>
          <h2>{t.modelReady}</h2>
          <p className="model-name oa-number">{model?.model ?? '…'}</p>
          <p className="secondary">
            {model?.loaded === undefined
              ? t.states.unknown
              : model.loaded
                ? t.modelLoaded
                : t.modelUnloaded}
          </p>
          <dl className="detail-grid">
            <div>
              <dt>{t.modelMemory}</dt>
              <dd>{formatBytes(model?.vram_bytes, locale)}</dd>
            </div>
            <div>
              <dt>{t.coreLatency}</dt>
              <dd>{formatNumber(core?.latency_ms, locale, 'ms')}</dd>
            </div>
          </dl>
          <p className="meta">{t.notVoiceLatency}</p>
        </section>
      </div>
      <details className="platform-details">
        <summary>{t.platformDetails}</summary>
        <dl className="detail-grid">
          <div>
            <dt>{t.machine}</dt>
            <dd>{system?.hostname ?? '…'}</dd>
          </div>
          <div>
            <dt>{t.platformProfile}</dt>
            <dd>{diagnostics?.model ?? '…'}</dd>
          </div>
          <div>
            <dt>{t.cpuCores}</dt>
            <dd>{formatNumber(diagnostics?.cpu_cores, locale)}</dd>
          </div>
          <div>
            <dt>{t.unifiedMemory}</dt>
            <dd>{formatBytes(diagnostics?.memory_bytes, locale)}</dd>
          </div>
          <div>
            <dt>Metal</dt>
            <dd>
              {diagnostics?.metal_compatible === undefined
                ? t.states.unknown
                : diagnostics.metal_compatible
                  ? t.metalReady
                  : t.metalUnavailable}
            </dd>
          </div>
          <div>
            <dt>HomeCortex</dt>
            <dd>{diagnostics?.profile ?? '…'}</dd>
          </div>
        </dl>
        {diagnostics?.recommendation && <p className="secondary">{diagnostics.recommendation}</p>}
      </details>
      <footer className="page-foot">
        <span className="oa-number">{system ? `${system.os} · ${system.arch}` : '…'}</span>
        <span>{t.privacyContext}</span>
      </footer>
    </>
  );
}
