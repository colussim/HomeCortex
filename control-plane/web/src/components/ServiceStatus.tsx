// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useInterface } from '../app/InterfaceContext';
import type { Service } from '../api/types';

export function ServiceStatus({ service }: { service?: Service }) {
  const { t } = useInterface();
  const state = service?.state ?? 'unknown';
  const label = t.states[state as keyof typeof t.states] ?? t.states.unknown;
  const tone =
    state === 'healthy'
      ? 'success'
      : state === 'offline'
        ? 'critical'
        : ['degraded', 'unconfigured'].includes(state)
          ? 'warning'
          : 'neutral';
  return <span className={`status status--${tone}`}>{label}</span>;
}
