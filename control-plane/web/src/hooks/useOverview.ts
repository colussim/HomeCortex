// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from 'react';
import { parseStreamData, request } from '../api/client';
import type { Diagnostics, OllamaModel, Service, SystemInfo } from '../api/types';

export function useOverview() {
  const [services, setServices] = useState<Service[]>([]);
  const [system, setSystem] = useState<SystemInfo>();
  const [diagnostics, setDiagnostics] = useState<Diagnostics>();
  const [model, setModel] = useState<OllamaModel>();
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [observedAt, setObservedAt] = useState<number>();
  const [stream, setStream] = useState<'connecting' | 'live' | 'reconnecting'>('connecting');
  const current = useRef<AbortController | null>(null);
  const serviceRevision = useRef(0);

  const refresh = useCallback(async () => {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    const revision = serviceRevision.current;
    const options = { signal: controller.signal };
    const results = await Promise.allSettled([
      request<{ services: Service[] }>('/api/v1/services', options),
      request<SystemInfo>('/api/v1/system', options),
      request<Diagnostics>('/api/v1/diagnostics', options),
      request<OllamaModel>('/api/v1/ollama/model', options),
    ]);
    if (controller.signal.aborted) return;
    const [serviceResult, systemResult, diagnosticsResult, modelResult] = results;
    if (serviceResult.status === 'fulfilled' && revision === serviceRevision.current) {
      setServices(serviceResult.value.services);
      setObservedAt(Date.now());
    }
    if (systemResult.status === 'fulfilled') setSystem(systemResult.value);
    if (diagnosticsResult.status === 'fulfilled') setDiagnostics(diagnosticsResult.value);
    if (modelResult.status === 'fulfilled') setModel(modelResult.value);
    const failure = results.find((result) => result.status === 'rejected');
    setError(failure?.status === 'rejected' ? failure.reason : null);
    setLoading(false);
  }, []);

  useEffect(() => {
    const initial = setTimeout(() => void refresh(), 0);
    const source = new EventSource('/api/v1/events');
    source.onopen = () => setStream('live');
    source.onerror = () => setStream('reconnecting');
    source.addEventListener('services', (event) => {
      const value = parseStreamData((event as MessageEvent<string>).data);
      if (!Array.isArray(value?.services)) {
        setStream('reconnecting');
        return;
      }
      const updates = value.services;
      if (
        !updates.every(
          (item) =>
            item &&
            typeof item.id === 'string' &&
            typeof item.state === 'string' &&
            typeof item.healthy === 'boolean',
        )
      ) {
        setStream('reconnecting');
        return;
      }
      serviceRevision.current += 1;
      setServices(updates as Service[]);
      setObservedAt(Date.now());
      setStream('live');
    });
    return () => {
      clearTimeout(initial);
      current.current?.abort();
      source.close();
    };
  }, [refresh]);
  return { services, system, diagnostics, model, error, loading, observedAt, stream, refresh };
}

export type OverviewState = ReturnType<typeof useOverview>;
