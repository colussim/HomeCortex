// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useId, useState } from 'react';
import { useInterface } from '../app/InterfaceContext';
import { formatBytes, formatNumber } from '../app/format';
import { mutate } from '../api/client';
import type { LibraryModel } from '../api/types';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Feedback, Loading } from '../components/Feedback';
import { useModels } from '../hooks/useModels';
import { useOperation } from '../hooks/useOperation';
import { ModelOperation } from './ModelOperation';

type Selection = { model: LibraryModel; action: 'activate' | 'delete' };

export function Models({ active }: { active: boolean }) {
  const { t, locale } = useInterface();
  const copy = t.modelLibrary;
  const fieldId = useId();
  const [name, setName] = useState('');
  const [selection, setSelection] = useState<Selection>();
  const state = useModels(active);
  const operation = useOperation();
  const data = state.data;
  const busy = operation.pending !== null || Boolean(data?.busy) || Boolean(state.error);
  async function submit(action: 'pull' | 'activate' | 'delete', model: string) {
    if (
      await operation.run(action, () =>
        mutate(
          `/api/v1/ollama/models/${action}`,
          { model },
          'POST',
          action === 'pull' ? undefined : state.revision,
        ),
      )
    ) {
      setSelection(undefined);
      if (action === 'pull') setName('');
      state.refresh();
    }
  }
  return (
    <div className="models-page">
      <div className="section-heading">
        <p className="secondary">{copy.localOnly}</p>
        <Button icon="refresh" onClick={state.refresh}>
          {t.refresh}
        </Button>
      </div>
      <Feedback error={state.error} />
      {!data && !state.error && <Loading />}
      {data && (
        <>
          <section className="oa-surface panel" aria-label={copy.runtime}>
            <h2>{copy.runtime}</h2>
            <dl className="detail-grid">
              <div>
                <dt>{copy.active}</dt>
                <dd className="target-name">{data.active?.model ?? copy.runtimeUnavailable}</dd>
              </div>
              <div>
                <dt>{copy.context}</dt>
                <dd>{formatNumber(data.active?.context_size, locale)}</dd>
              </div>
              <div>
                <dt>{copy.configured}</dt>
                <dd className="target-name">{data.configured_model}</dd>
              </div>
            </dl>
            {!data.activation_supported && (
              <p className="feedback warning">{copy.activationUnavailable}</p>
            )}
            {data.backend !== 'ollama' && (
              <p className="feedback warning">{copy.backendUnsupported}</p>
            )}
          </section>
          {data.operation && <ModelOperation job={data.operation} refresh={state.refresh} />}
          <section className="oa-surface panel" aria-label={copy.add}>
            <h2>{copy.add}</h2>
            <form
              className="model-download-form"
              onSubmit={(event) => {
                event.preventDefault();
                void submit('pull', name.trim());
              }}
            >
              <div className="model-download-field">
                <label htmlFor={fieldId}>{copy.modelName}</label>
                <input
                  id={fieldId}
                  className="oa-field"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder={copy.nameExample}
                  required
                  maxLength={160}
                  disabled={busy}
                  aria-describedby={`${fieldId}-help`}
                />
                <p className="meta" id={`${fieldId}-help`}>
                  {copy.nameHelp}
                </p>
              </div>
              <Button
                icon="download"
                variant="primary"
                type="submit"
                disabled={busy || !name.trim()}
                busy={operation.pending === 'pull' && !data.busy}
              >
                {copy.download}
              </Button>
            </form>
          </section>
          <section className="oa-surface panel" aria-label={copy.installed}>
            <div className="section-heading">
              <h2>{copy.installed}</h2>
              <span className="meta">{formatNumber(data.models.length, locale)}</span>
            </div>
            {data.models.length === 0 && <p>{copy.empty}</p>}
            <ul className="model-list">
              {data.models.map((model) => (
                <li className="model-row" key={model.name}>
                  <div className="model-description">
                    <h3 className="target-name">{model.name}</h3>
                    <p className="meta">
                      {formatBytes(model.size, locale)} · {model.details.format}
                      {model.details.quantization_level
                        ? ` · ${model.details.quantization_level}`
                        : ''}
                    </p>
                    <p className="secondary">
                      {model.active
                        ? copy.active
                        : model.configured
                          ? copy.configured
                          : model.loaded
                            ? copy.loaded
                            : copy.available}
                    </p>
                    {model.loaded && (
                      <p className="meta">
                        {copy.context}: {formatNumber(model.context_length, locale)} · {copy.memory}
                        : {formatBytes(model.memory_bytes, locale)}
                      </p>
                    )}
                    {(model.active || model.configured || model.loaded) && (
                      <p className="meta">{copy.protected}</p>
                    )}
                  </div>
                  <div className="actions">
                    <Button
                      icon="check"
                      disabled={
                        busy ||
                        !data.activation_supported ||
                        !data.active ||
                        data.backend !== 'ollama' ||
                        (model.active &&
                          model.configured &&
                          model.loaded &&
                          model.context_length === data.context_size)
                      }
                      onClick={() => setSelection({ model, action: 'activate' })}
                      aria-label={`${copy.use} ${model.name}`}
                    >
                      {copy.use}
                    </Button>
                    <Button
                      icon="trash"
                      variant="danger"
                      disabled={
                        busy || !data.active || model.active || model.configured || model.loaded
                      }
                      onClick={() => setSelection({ model, action: 'delete' })}
                      aria-label={`${copy.remove} ${model.name}`}
                    >
                      {copy.remove}
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
      {!selection && <Feedback error={operation.error} />}
      {selection && (
        <Dialog
          title={selection.action === 'activate' ? copy.confirmUse : copy.confirmDelete}
          busy={operation.pending !== null}
          onClose={() => setSelection(undefined)}
        >
          <p className="target-name">{selection.model.name}</p>
          <p>{selection.action === 'activate' ? copy.activationImpact : copy.deleteImpact}</p>
          <Feedback error={operation.error} />
          <div className="dialog-actions">
            <Button
              icon={selection.action === 'activate' ? 'check' : 'trash'}
              variant={selection.action === 'activate' ? 'primary' : 'danger-confirm'}
              busy={operation.pending !== null}
              onClick={() => void submit(selection.action, selection.model.name)}
            >
              {t.confirm}
            </Button>
          </div>
        </Dialog>
      )}
    </div>
  );
}
