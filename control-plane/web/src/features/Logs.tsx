// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useState } from 'react';
import { parseStreamData } from '../api/client';
import type { Service } from '../api/types';
import { useInterface } from '../app/InterfaceContext';
import { Button } from '../components/Button';

export function Logs({ services, active }: { services: Service[]; active: boolean }) {
  const { t } = useInterface();
  const [selected, setSelected] = useState('homecortex-core');
  const [paused, setPaused] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [filter, setFilter] = useState('');
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    if (!active || paused) return;
    const source = new EventSource(`/api/v1/logs/stream?service=${encodeURIComponent(selected)}`);
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    source.onmessage = (event) => {
      const value = parseStreamData(event.data);
      if (typeof value?.line === 'string') {
        const line = value.line;
        setLines((current) => [...current.slice(-499), line]);
      }
    };
    return () => source.close();
  }, [active, paused, selected]);
  const available = services.filter((service) => service.id === 'homecortex-core');
  const filtered = lines.filter((line) =>
    line.toLocaleLowerCase().includes(filter.toLocaleLowerCase()),
  );
  return (
    <>
      <div className="section-heading">
        <label className="field-label">
          {t.logService}
          <select
            className="oa-field"
            value={selected}
            onChange={(event) => {
              setSelected(event.target.value);
              setLines([]);
              setConnected(false);
            }}
          >
            <option value="homecortex-core">{available[0]?.name ?? 'Kira Core'}</option>
          </select>
        </label>
        <div className="actions">
          <Button
            icon={paused ? 'play' : 'pause'}
            onClick={() => {
              setPaused((value) => !value);
              setConnected(false);
            }}
            aria-pressed={paused}
          >
            {paused ? t.resume : t.pause}
          </Button>
          <Button icon="clear" onClick={() => setLines([])}>
            {t.clearDisplay}
          </Button>
        </div>
      </div>
      <p className={`stream-state ${!connected && !paused ? 'warning' : ''}`} role="status">
        {paused ? t.logsPaused : connected ? t.logsConnected : t.logsUnavailable}
      </p>
      <label className="field-label log-filter">
        {t.filterLogs}
        <input
          type="search"
          className="oa-field"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </label>
      <pre className="terminal" aria-label={t.serviceLogs}>
        {filtered.length ? filtered.join('\n') : filter ? t.logsNoMatch : t.waitingLogs}
      </pre>
    </>
  );
}
