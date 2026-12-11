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
  | 'resources'
  | 'logs'
  | 'config'
  | 'maintenance';
