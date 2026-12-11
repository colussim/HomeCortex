// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useInterface } from '../app/InterfaceContext';
import { ApiError } from '../api/client';
import { Busy } from './Busy';

export function Feedback({ error, message }: { error?: unknown; message?: string }) {
  const { t } = useInterface();
  if (error)
    return (
      <div className="feedback feedback--error" role="alert">
        <p>{t.requestFailed}</p>
        {error instanceof ApiError && error.detail && (
          <details>
            <summary>{t.technicalDetails}</summary>
            <pre>{error.detail}</pre>
          </details>
        )}
      </div>
    );
  return message ? (
    <p className="feedback" role="status">
      {message}
    </p>
  ) : null;
}

export function Loading() {
  const { t } = useInterface();
  return (
    <p className="loading" role="status">
      <Busy />
      {t.loading}
    </p>
  );
}
