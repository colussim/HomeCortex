// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useState } from 'react';
import { request } from '../api/client';
import type { ResourceSample } from '../api/types';
import { useInterface } from '../app/InterfaceContext';
import { formatBytes, formatDate, formatNumber } from '../app/format';
import { Loading } from '../components/Feedback';

function Trend({
  samples,
  field,
  label,
}: {
  samples: ResourceSample[];
  field: 'cpu_percent' | 'memory_bytes';
  label: string;
}) {
  const { locale, t } = useInterface();
  const values = samples.map((sample) => sample[field]);
  const maximum = Math.max(1, ...values.filter(Number.isFinite));
  const start = Date.parse(samples[0].time);
  const duration = Date.parse(samples.at(-1)!.time) - start;
  const path = samples
    .map((sample, index) => {
      const value = values[index];
      if (!Number.isFinite(value)) return '';
      const elapsed = Date.parse(sample.time) - start;
      const ratio =
        duration > 0 && Number.isFinite(elapsed)
          ? elapsed / duration
          : samples.length > 1
            ? index / (samples.length - 1)
            : 0;
      return `${index === 0 || !Number.isFinite(values[index - 1]) ? 'M' : 'L'}${(ratio * 600).toFixed(1)} ${(116 - (Math.max(0, value) / maximum) * 112).toFixed(1)}`;
    })
    .join(' ');
  return (
    <div className="trend">
      <div className="trend-axis">
        <span>{field === 'cpu_percent' ? '0 %' : formatBytes(0, locale)}</span>
        <span>
          {field === 'cpu_percent'
            ? formatNumber(maximum, locale, '%')
            : formatBytes(maximum, locale)}
        </span>
      </div>
      <svg
        viewBox="0 0 600 120"
        preserveAspectRatio="none"
        role="img"
        aria-label={`${label} · ${t.resourcesTrend}`}
      >
        <path
          d={path}
          fill="none"
          stroke="var(--oa-mint)"
          strokeWidth="2"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <div className="trend-axis">
        <span>{formatDate(samples[0].time, locale)}</span>
        <span>{formatDate(samples.at(-1)!.time, locale)}</span>
      </div>
    </div>
  );
}

export function Resources({ active }: { active: boolean }) {
  const { t, locale } = useInterface();
  const [samples, setSamples] = useState<(ResourceSample & { observedAt: number })[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function collect() {
      try {
        const sample = await request<ResourceSample>('/api/v1/resources', {
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          const observedAt = Date.now();
          setSamples((current) => [
            ...current.filter((item) => observedAt - item.observedAt < 120_000).slice(-59),
            { ...sample, observedAt },
          ]);
          setFailed(false);
        }
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void collect(), 2000);
      }
    }
    void collect();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [active]);
  const current = samples.at(-1);
  const usage = [
    {
      field: 'cpu_percent',
      label: t.cpu,
      value: formatNumber(current?.cpu_percent, locale, '%'),
      detail: t.processScope,
    },
    {
      field: 'memory_bytes',
      label: t.memory,
      value: formatBytes(current?.memory_bytes, locale),
      detail: t.processScope,
    },
  ] as const;
  return (
    <>
      {failed && (
        <p role="alert" className="feedback feedback--error">
          {t.resourceUnavailable}
        </p>
      )}
      {!current && !failed && <Loading />}
      <div className="resource-grid">
        {usage.map((metric) => (
          <section key={metric.field} className="oa-surface panel metric-panel">
            <div className="section-heading">
              <h2>{metric.label}</h2>
              <span className="meta">{metric.detail}</span>
            </div>
            <strong className="metric-value oa-number">{metric.value}</strong>
            {samples.length > 0 ? (
              <Trend samples={samples} field={metric.field} label={metric.label} />
            ) : (
              <p className="secondary">{t.noSamples}</p>
            )}
            {metric.field === 'memory_bytes' && (
              <dl className="detail-grid">
                <div>
                  <dt>{t.modelMemory}</dt>
                  <dd>{formatBytes(current?.model_memory_bytes, locale)}</dd>
                </div>
                <div>
                  <dt>{t.hostMemory}</dt>
                  <dd>{formatBytes(current?.memory_total_bytes, locale)}</dd>
                </div>
              </dl>
            )}
          </section>
        ))}
      </div>
      <div className="resource-grid">
        <section className="oa-surface panel">
          <h2>{t.storage}</h2>
          <dl className="detail-grid">
            <div>
              <dt>{t.hostStorage}</dt>
              <dd>
                {formatBytes(current?.storage_used_bytes, locale)} /{' '}
                {formatBytes(current?.storage_total_bytes, locale)}
              </dd>
            </div>
            <div>
              <dt>{t.appStorage}</dt>
              <dd>{formatBytes(current?.homecortex_storage_bytes, locale)}</dd>
            </div>
          </dl>
        </section>
        <section className="oa-surface panel">
          <h2>{t.network}</h2>
          <dl className="detail-grid">
            {(['received', 'transmitted'] as const).map((key, index) => (
              <div key={key}>
                <dt>{t[key]}</dt>
                <dd>
                  {formatBytes(
                    index === 0 ? current?.network_receive_bps : current?.network_transmit_bps,
                    locale,
                  )}
                  {t.unitPerSecond}
                </dd>
              </div>
            ))}
          </dl>
          <p className="meta">{t.hostNetwork}</p>
        </section>
      </div>
      <p className="page-foot">{t.sampling}</p>
    </>
  );
}
