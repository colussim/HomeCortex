// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { expect, it, vi } from 'vitest';

const root = vi.hoisted(() => ({ render: vi.fn() }));
vi.mock('react-dom/client', () => ({ createRoot: vi.fn(() => root) }));

it('mounts the application through its shared interface provider', async () => {
  const target = document.createElement('div');
  target.id = 'root';
  document.body.append(target);
  await import('../main');
  expect(root.render).toHaveBeenCalledOnce();
});
