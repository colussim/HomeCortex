// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useState } from 'react';
import { useInterface } from '../app/InterfaceContext';
import { formatBytes, formatDate, formatNumber } from '../app/format';
import { mutate } from '../api/client';
import type { Service } from '../api/types';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Feedback } from '../components/Feedback';
import { ServiceStatus } from '../components/ServiceStatus';
import { useOperation } from '../hooks/useOperation';
import type { OverviewState } from '../hooks/useOverview';

type Action = {
  service: Service;
  action: 'start' | 'restart' | 'stop' | 'load' | 'unload';
  model: boolean;
};

export function Services({ state }: { state: OverviewState }) {
  const { t, locale } = useInterface();
  const [selected, setSelected] = useState<string>();
  const [confirmation, setConfirmation] = useState<Action>();
  const [accepted, setAccepted] = useState(false);
  const operation = useOperation();
  const service = state.services.find((item) => item.id === selected);
  async function execute(action: Action) {
    setAccepted(false);
    const path = action.model
      ? `/api/v1/ollama/model/${action.action}`
      : `/api/v1/services/${encodeURIComponent(action.service.id)}/${action.action}`;
    if (await operation.run(action.action, () => mutate(path))) {
      setAccepted(true);
      setConfirmation(undefined);
      await state.refresh();
    }
  }
  function choose(action: Action) {
    if (!action.model && action.action !== 'start') setConfirmation(action);
    else void execute(action);
  }
  const modelActions = [
    { action: 'load', icon: 'play', label: t.loadModel },
    { action: 'restart', icon: 'refresh', label: t.restartModel },
    { action: 'unload', icon: 'unload', label: t.unloadModel },
  ] as const;
  const serviceActions = [
    { action: 'start', icon: 'play', label: t.start },
    { action: 'restart', icon: 'refresh', label: t.restart },
    { action: 'stop', icon: 'stop', label: t.stop },
  ] as const;
  return (
    <>
      <div className="section-heading">
        <p className={`stream-state ${state.stream === 'reconnecting' ? 'warning' : ''}`}>
          {state.stream === 'live'
            ? t.streamLive
            : state.stream === 'connecting'
              ? t.streamConnecting
              : t.streamReconnecting}
        </p>
        <Button icon="refresh" onClick={() => void state.refresh()}>
          {t.refresh}
        </Button>
      </div>
      <p className="meta">
        {t.lastObserved}:{' '}
        {state.observedAt !== undefined
          ? formatDate(new Date(state.observedAt).toISOString(), locale)
          : t.notObserved}
      </p>
      <div className={`services-layout ${service ? 'has-inspector' : ''}`}>
        <section className="oa-surface panel">
          {state.services.length === 0 && <p>{t.noServices}</p>}
          {state.services.map((item) => (
            <article className="service-row" key={item.id}>
              <div>
                <h2>{item.name}</h2>
                <p className="meta">{item.managed ? t.managed : t.observedOnly}</p>
                <ServiceStatus service={item} />
              </div>
              <Button
                icon="eye"
                aria-label={`${t.inspect} ${item.name}`}
                disabled={operation.pending !== null}
                onClick={() => setSelected(item.id)}
                aria-pressed={item.id === selected}
              >
                {t.inspect}
                <span className="sr-only"> {item.name}</span>
              </Button>
            </article>
          ))}
        </section>
        {service && (
          <section className="oa-surface panel inspector" aria-label={service.name}>
            <div className="section-heading">
              <h2>{service.name}</h2>
              <Button icon="close" variant="ghost" onClick={() => setSelected(undefined)}>
                {t.cancel}
              </Button>
            </div>
            <ServiceStatus service={service} />
            <p className="secondary">
              {t.descriptions[service.id as keyof typeof t.descriptions] ?? service.description}
            </p>
            <dl className="detail-grid">
              <div>
                <dt>{t.coreLatency}</dt>
                <dd>{formatNumber(service.latency_ms, locale, 'ms')}</dd>
              </div>
              {service.id === 'ollama' && (
                <>
                  <div>
                    <dt>{t.modelReady}</dt>
                    <dd>{state.model?.model ?? '…'}</dd>
                  </div>
                  <div>
                    <dt>{t.modelMemory}</dt>
                    <dd>{formatBytes(state.model?.vram_bytes, locale)}</dd>
                  </div>
                  <div>
                    <dt>{t.contextLength}</dt>
                    <dd>{formatNumber(state.model?.context_length, locale)}</dd>
                  </div>
                </>
              )}
            </dl>
            {service.id === 'ollama' && <p className="meta">{t.modelManaged}</p>}
            <div className="actions">
              {(service.managed ? serviceActions : service.id === 'ollama' ? modelActions : []).map(
                (item) => (
                  <Button
                    key={item.action}
                    icon={item.icon}
                    variant={
                      item.action === 'stop' || item.action === 'unload' ? 'danger' : 'secondary'
                    }
                    busy={operation.pending === item.action && !confirmation}
                    disabled={operation.pending !== null}
                    onClick={() =>
                      choose({ service, action: item.action, model: !service.managed })
                    }
                  >
                    {item.label}
                  </Button>
                ),
              )}
            </div>
            {service.error && (
              <details>
                <summary>{t.sourceEvidence}</summary>
                <pre className="technical-text">{service.error}</pre>
              </details>
            )}
          </section>
        )}
      </div>
      {!confirmation && (
        <Feedback error={operation.error} message={accepted ? t.requestAccepted : undefined} />
      )}
      {confirmation && (
        <Dialog
          title={t.confirmAction}
          busy={operation.pending !== null}
          onClose={() => setConfirmation(undefined)}
        >
          <p className="target-name">{confirmation.service.name}</p>
          <p>{confirmation.action === 'stop' ? t.stopImpact : t.restartImpact}</p>
          <Feedback error={operation.error} />
          <div className="dialog-actions">
            <Button
              icon={confirmation.action === 'stop' ? 'stop' : 'refresh'}
              variant="danger-confirm"
              busy={operation.pending !== null}
              onClick={() => void execute(confirmation)}
            >
              {t.confirm}
            </Button>
          </div>
        </Dialog>
      )}
    </>
  );
}
