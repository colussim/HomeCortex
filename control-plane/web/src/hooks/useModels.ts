// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useState } from 'react';
import { requestWithMetadata } from '../api/client';
import type { ModelLibrary } from '../api/types';

export function useModels(active: boolean) {
  const [data, setData] = useState<ModelLibrary>();
  const [revision, setRevision] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [generation, setGeneration] = useState(0);
  const refresh = useCallback(() => setGeneration((value) => value + 1), []);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      let delay = 5000;
      try {
        const result = await requestWithMetadata<ModelLibrary>('/api/v1/ollama/models', {
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setData(result.body);
        setRevision(result.revision);
        setError(null);
        if (result.body.busy) delay = 1000;
      } catch (reason) {
        if (controller.signal.aborted) return;
        setError(reason);
      }
      if (!controller.signal.aborted) timer = setTimeout(() => void poll(), delay);
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [active, generation]);
  return { data, revision, error, refresh };
}
