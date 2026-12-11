// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from 'react';

export function useOperation() {
  const locked = useRef(false);
  const active = useRef(true);
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  async function run(id: string, operation: () => Promise<unknown>): Promise<boolean> {
    if (locked.current) return false;
    locked.current = true;
    setPending(id);
    setError(null);
    try {
      await operation();
      return true;
    } catch (reason) {
      if (active.current) setError(reason);
      return false;
    } finally {
      locked.current = false;
      if (active.current) setPending(null);
    }
  }
  return { pending, error, run };
}
