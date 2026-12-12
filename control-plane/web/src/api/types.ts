// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

export type Service = {
  id: string;
  name: string;
  description: string;
  state: string;
  healthy: boolean;
  managed: boolean;
  latency_ms?: number;
  error?: string;
};

export type SystemInfo = { hostname: string; os: string; arch: string; version: string };
export type Diagnostics = {
  model?: string;
  memory_bytes?: number;
  cpu_cores?: number;
  metal_compatible?: boolean;
  profile?: string;
  recommendation?: string;
};
export type OllamaModel = {
  model?: string;
  loaded?: boolean;
  engine_online?: boolean;
  vram_bytes?: number;
  context_length?: number;
};
export type ModelJob = {
  id: string;
  kind: 'pull' | 'activate' | 'delete';
  model: string;
  state: 'running' | 'succeeded' | 'failed' | 'cancelled';
  phase:
    | 'queued'
    | 'downloading'
    | 'loading'
    | 'restarting'
    | 'verifying'
    | 'rolling_back'
    | 'deleting'
    | 'cancelling'
    | 'complete';
  completed_bytes: number;
  total_bytes: number;
  error_code?: string;
  rollback?: 'succeeded' | 'failed';
};
export type LibraryModel = {
  name: string;
  digest: string;
  size: number;
  loaded: boolean;
  active: boolean;
  configured: boolean;
  context_length?: number;
  memory_bytes?: number;
  details: { format: string; parameter_size: string; quantization_level: string };
};
export type ModelLibrary = {
  models: LibraryModel[];
  configured_model: string;
  context_size: number;
  backend: string;
  active: { model: string; context_size: number; backend: string; pid: number } | null;
  activation_supported: boolean;
  busy: boolean;
  operation: ModelJob | null;
};
export type ResourceSample = {
  time: string;
  cpu_percent: number;
  memory_bytes: number;
  memory_total_bytes: number;
  model_memory_bytes: number;
  storage_used_bytes: number;
  storage_total_bytes: number;
  homecortex_storage_bytes: number;
  network_receive_bps: number;
  network_transmit_bps: number;
};
export type Backup = {
  name: string;
  size: number;
  created_at: string;
  includes_tts_cache: boolean;
  includes_secrets: boolean;
};
export type Page =
  | 'overview'
  | 'chat'
  | 'services'
  | 'models'
  | 'resources'
  | 'logs'
  | 'config'
  | 'maintenance';
