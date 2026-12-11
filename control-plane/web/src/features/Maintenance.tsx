// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from 'react';
import { mutate, request } from '../api/client';
import type { Backup } from '../api/types';
import { useInterface } from '../app/InterfaceContext';
import { formatBytes, formatDate } from '../app/format';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Feedback, Loading } from '../components/Feedback';
import { useOperation } from '../hooks/useOperation';

export function Maintenance() {
  const { t, locale } = useInterface();
  const [backups, setBackups] = useState<Backup[]>([]);
  const [includeTTS, setIncludeTTS] = useState(false);
  const [selected, setSelected] = useState<Backup>();
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<unknown>(null);
  const [result, setResult] = useState<'created' | 'restored'>();
  const controller = useRef<AbortController | null>(null);
  const operation = useOperation();
  const refresh = useCallback(async () => {
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    try {
      const body = await request<{ backups: Backup[] }>('/api/v1/backups', {
        signal: current.signal,
      });
      if (!current.signal.aborted) {
        setBackups(body.backups ?? []);
        setListError(null);
      }
    } catch (error) {
      if (!current.signal.aborted) setListError(error);
    } finally {
      if (!current.signal.aborted) setLoading(false);
    }
  }, []);
  useEffect(() => {
    const initial = setTimeout(() => void refresh(), 0);
    return () => {
      clearTimeout(initial);
      controller.current?.abort();
    };
  }, [refresh]);
  async function create() {
    setResult(undefined);
    if (
      await operation.run('create', () =>
        mutate('/api/v1/backups', { include_tts_cache: includeTTS }),
      )
    ) {
      setResult('created');
      await refresh();
    }
  }
  async function restore(backup: Backup) {
    setResult(undefined);
    if (
      await operation.run('restore', () =>
        mutate(`/api/v1/backups/${encodeURIComponent(backup.name)}/restore`),
      )
    ) {
      setSelected(undefined);
      setResult('restored');
      await refresh();
    }
  }
  return (
    <>
      <div className="section-heading">
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={includeTTS}
            disabled={operation.pending !== null}
            onChange={(event) => setIncludeTTS(event.target.checked)}
          />
          {t.includeTTS}
        </label>
        <Button
          icon="maintenance"
          variant="primary"
          busy={operation.pending === 'create'}
          disabled={operation.pending !== null}
          onClick={() => void create()}
        >
          {t.createBackup}
        </Button>
      </div>
      <p className="meta">{t.backupPrivacy}</p>
      <section className="oa-surface panel">
        <div className="section-heading">
          <h2>{t.recoveryPoints}</h2>
          <Button
            icon="refresh"
            disabled={operation.pending !== null}
            onClick={() => void refresh()}
          >
            {t.refresh}
          </Button>
        </div>
        {loading && <Loading />}
        <Feedback error={listError} />
        {!loading && !listError && backups.length === 0 && (
          <p className="empty-state">{t.noBackups}</p>
        )}
        {backups.map((backup) => (
          <article className="backup-row" key={backup.name}>
            <div>
              <h3 className="oa-number">{backup.name}</h3>
              <p className="meta">
                {formatDate(backup.created_at, locale)} · {formatBytes(backup.size, locale)}
              </p>
              <p className={backup.includes_secrets ? 'warning' : 'meta'}>
                {backup.includes_secrets ? t.containsSecrets : t.noSecrets}
                {backup.includes_tts_cache ? ` · ${t.hasTTS}` : ''}
              </p>
            </div>
            <Button
              icon="restore"
              aria-label={`${t.restore} ${backup.name}`}
              variant="danger"
              disabled={operation.pending !== null}
              onClick={() => setSelected(backup)}
            >
              {t.restore}
              <span className="sr-only"> {backup.name}</span>
            </Button>
          </article>
        ))}
      </section>
      {!selected && (
        <Feedback
          error={operation.error}
          message={
            result === 'created' ? t.backupCreated : result === 'restored' ? t.restored : undefined
          }
        />
      )}
      {selected && (
        <Dialog
          title={t.restoreTitle}
          busy={operation.pending !== null}
          onClose={() => setSelected(undefined)}
        >
          <p className="target-name oa-number">{selected.name}</p>
          <p>{t.restoreImpact}</p>
          <Feedback error={operation.error} />
          <div className="dialog-actions">
            <Button
              icon="restore"
              variant="danger-confirm"
              busy={operation.pending === 'restore'}
              onClick={() => void restore(selected)}
            >
              {t.restore}
            </Button>
          </div>
        </Dialog>
      )}
    </>
  );
}
