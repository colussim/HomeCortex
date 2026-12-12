// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useInterface } from '../app/InterfaceContext';
import { formatBytes } from '../app/format';
import { mutate } from '../api/client';
import type { ModelJob } from '../api/types';
import { Button } from '../components/Button';
import { Busy } from '../components/Busy';
import { Feedback } from '../components/Feedback';
import { useOperation } from '../hooks/useOperation';

export function ModelOperation({ job, refresh }: { job: ModelJob; refresh: () => void }) {
  const { t, locale } = useInterface();
  const copy = t.modelLibrary;
  const operation = useOperation();
  const running = job.state === 'running';
  async function cancel() {
    if (await operation.run('cancel', () => mutate('/api/v1/ollama/models/cancel'))) refresh();
  }
  return (
    <section className="oa-surface panel model-operation" aria-label={copy.operation}>
      <div className="section-heading">
        <h2>{copy.operations[job.kind]}</h2>
        {running && job.kind === 'pull' && (
          <Button
            icon="close"
            disabled={operation.pending !== null || job.phase === 'cancelling'}
            onClick={() => void cancel()}
          >
            {copy.cancelDownload}
          </Button>
        )}
      </div>
      <p className="target-name">{job.model}</p>
      <p role="status" className="model-operation-state">
        {running && <Busy />}
        {job.state === 'running' ? copy.phases[job.phase] : copy.states[job.state]}
      </p>
      {running && job.total_bytes > 0 && (
        <div>
          <progress
            className="model-progress"
            value={job.completed_bytes}
            max={job.total_bytes}
            aria-label={copy.downloadProgress}
          />
          <p className="meta">
            {formatBytes(job.completed_bytes, locale)} / {formatBytes(job.total_bytes, locale)}
          </p>
        </div>
      )}
      {job.state === 'failed' && (
        <p role="alert" className="feedback feedback--error">
          {copy.errors[job.error_code as keyof typeof copy.errors] ?? copy.errors.generic}
        </p>
      )}
      {job.rollback && <p className="feedback">{copy.rollback[job.rollback]}</p>}
      <Feedback error={operation.error} />
    </section>
  );
}
