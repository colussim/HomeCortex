// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useState } from 'react';
import { requestWithMetadata } from '../api/client';
import { useInterface } from '../app/InterfaceContext';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Feedback, Loading } from '../components/Feedback';
import { useOperation } from '../hooks/useOperation';

const files = [
  { id: 'config', name: 'config/kira.yaml' },
  { id: 'prompt_fr', name: 'prompt_fr.txt' },
  { id: 'prompt_suffix_fr', name: 'prompt_suffix_fr.txt' },
  { id: 'prompt_en', name: 'prompt_en.txt' },
  { id: 'prompt_suffix_en', name: 'prompt_suffix_en.txt' },
];
const emptyFile = { content: '', baseline: '', etag: '', loading: true, error: null as unknown };

export function Configuration() {
  const { t } = useInterface();
  const [selected, setSelected] = useState('config');
  const [editor, setEditor] = useState(emptyFile);
  const [pendingFile, setPendingFile] = useState<string>();
  const [saved, setSaved] = useState(false);
  const [revision, setRevision] = useState(0);
  const operation = useOperation();
  const dirty = editor.content !== editor.baseline;
  useEffect(() => {
    const controller = new AbortController();
    requestWithMetadata<{ content: string }>(`/api/v1/files/${selected}`, {
      signal: controller.signal,
    })
      .then(({ body, revision: etag }) => {
        if (!controller.signal.aborted)
          setEditor({
            content: body.content,
            baseline: body.content,
            etag,
            loading: false,
            error: null,
          });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setEditor((current) => ({ ...current, loading: false, error }));
      });
    return () => controller.abort();
  }, [selected, revision]);
  useEffect(() => {
    if (!dirty) return;
    const protect = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', protect);
    return () => window.removeEventListener('beforeunload', protect);
  }, [dirty]);
  function selectFile(next: string) {
    if (next === selected) return;
    if (dirty) {
      setPendingFile(next);
      return;
    }
    openFile(next);
  }
  function openFile(next: string) {
    setSelected(next);
    setEditor(emptyFile);
    setSaved(false);
    setPendingFile(undefined);
  }
  async function save() {
    setSaved(false);
    const content = editor.content;
    let etag = editor.etag;
    if (
      await operation.run('save', async () => {
        const result = await requestWithMetadata(`/api/v1/files/${selected}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', 'If-Match': editor.etag },
          body: JSON.stringify({ content }),
        });
        etag = result.revision;
      })
    ) {
      setEditor((current) => ({ ...current, baseline: content, etag }));
      setSaved(true);
    }
  }
  return (
    <>
      <div className="section-heading">
        <label className="field-label">
          {t.editFile}
          <select
            className="oa-field"
            value={selected}
            disabled={operation.pending !== null}
            onChange={(event) => selectFile(event.target.value)}
          >
            {files.map((file) => (
              <option key={file.id} value={file.id}>
                {file.name}
              </option>
            ))}
          </select>
        </label>
        <Button
          icon="save"
          variant="primary"
          busy={operation.pending !== null}
          disabled={editor.loading || Boolean(editor.error) || !dirty}
          onClick={() => void save()}
        >
          {t.save}
        </Button>
      </div>
      {editor.loading && <Loading />}
      <Feedback error={editor.error} />
      {Boolean(editor.error) && (
        <Button
          icon="refresh"
          onClick={() => {
            setEditor(emptyFile);
            setRevision((value) => value + 1);
          }}
        >
          {t.retry}
        </Button>
      )}
      <label className="field-label">
        {t.fileContents}
        <textarea
          className="oa-field code-editor"
          value={editor.content}
          disabled={editor.loading || Boolean(editor.error)}
          readOnly={operation.pending !== null}
          onChange={(event) => {
            setEditor((current) => ({ ...current, content: event.target.value }));
            setSaved(false);
          }}
          spellCheck={false}
        />
      </label>
      <p className={dirty ? 'warning' : 'meta'}>{dirty ? t.unsaved : t.restartSeparate}</p>
      <Feedback error={operation.error} message={saved ? t.saved : undefined} />
      {pendingFile && (
        <Dialog title={t.discardTitle} onClose={() => setPendingFile(undefined)}>
          <p>{t.discardBody}</p>
          <div className="dialog-actions">
            <Button icon="clear" variant="danger-confirm" onClick={() => openFile(pendingFile)}>
              {t.discard}
            </Button>
          </div>
        </Dialog>
      )}
    </>
  );
}
