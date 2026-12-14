// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { render } from '@testing-library/react';
import { vi } from 'vitest';
import type { ReactNode } from 'react';
import { InterfaceProvider } from '../app/InterfaceContext';
import type { Backup, ModelLibrary, ResourceSample, Service } from '../api/types';

export class MockEventSource extends EventTarget {
  static instances: MockEventSource[] = [];
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  close = vi.fn();
  constructor(readonly url: string) {
    super();
    MockEventSource.instances.push(this);
  }
  message(value: unknown, type = 'message') {
    const event = new MessageEvent(type, {
      data: typeof value === 'string' ? value : JSON.stringify(value),
    });
    if (type === 'message') this.onmessage?.(event);
    this.dispatchEvent(event);
  }
}

export const services: Service[] = [
  {
    id: 'homecortex-core',
    name: 'Kira Core',
    description: '',
    state: 'healthy',
    healthy: true,
    managed: true,
    latency_ms: 0,
  },
  {
    id: 'ollama',
    name: 'Ollama',
    description: '',
    state: 'healthy',
    healthy: true,
    managed: false,
  },
  {
    id: 'home-assistant',
    name: 'Home Assistant',
    description: '',
    state: 'offline',
    healthy: false,
    managed: false,
  },
];
export const sample: ResourceSample = {
  time: '2026-11-27T12:00:00Z',
  cpu_percent: 0,
  memory_bytes: 1024,
  memory_total_bytes: 8192,
  model_memory_bytes: 0,
  storage_used_bytes: 4096,
  storage_total_bytes: 8192,
  homecortex_storage_bytes: 0,
  network_receive_bps: 0,
  network_transmit_bps: 1024,
};
export const backup: Backup = {
  name: 'backup sample.zip',
  size: 0,
  created_at: '2026-11-27T12:00:00Z',
  includes_secrets: true,
  includes_tts_cache: true,
};

export function fixtureResponse(path: string): unknown {
  if (path === '/api/v1/ollama/models') return modelLibrary;
  if (path === '/api/v1/services') return { services };
  if (path === '/api/v1/system')
    return { hostname: 'Test host', os: 'darwin', arch: 'arm64', version: '1.2.1' };
  if (path === '/api/v1/diagnostics')
    return {
      model: 'Test CPU',
      cpu_cores: 8,
      metal_compatible: false,
      memory_bytes: 8192,
      profile: 'test',
      recommendation: 'Original service evidence',
    };
  if (path === '/api/v1/ollama/model')
    return { model: 'configured-model', loaded: true, vram_bytes: 0, context_length: 4096 };
  if (path.startsWith('/api/v1/files/')) return { content: 'llm:\n  model: configured-model\n' };
  if (path === '/api/v1/backups') return { backups: [backup] };
  if (path === '/api/v1/resources') return sample;
  if (path === '/api/v1/chat/stream') return { reply: 'Original assistant answer' };
  return { status: 'accepted' };
}

export const modelLibrary: ModelLibrary = {
  models: [
    {
      name: 'active:latest',
      digest: 'active-digest',
      size: 8192,
      loaded: true,
      active: true,
      configured: true,
      context_length: 32768,
      memory_bytes: 16384,
      details: { format: 'safetensors', parameter_size: '', quantization_level: 'nvfp4' },
    },
    {
      name: 'other:latest',
      digest: 'other-digest',
      size: 4096,
      loaded: false,
      active: false,
      configured: false,
      details: { format: 'gguf', parameter_size: '9B', quantization_level: '' },
    },
  ],
  configured_model: 'active:latest',
  context_size: 32768,
  backend: 'ollama',
  active: { backend: 'ollama', model: 'active:latest', context_size: 32768, pid: 100 },
  activation_supported: true,
  busy: false,
  operation: null,
};

export function response(body: unknown, status = 200): Response {
  if (body && typeof body === 'object' && 'reply' in body)
    return new Response(JSON.stringify({ type: 'done', result: body }) + '\n', {
      status,
      headers: { 'Content-Type': 'application/x-ndjson' },
    });
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ ETag: '"fixture-revision"' }),
    json: async () => body,
  } as Response;
}
export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
export function renderInterface(ui: ReactNode) {
  return render(<InterfaceProvider>{ui}</InterfaceProvider>);
}
