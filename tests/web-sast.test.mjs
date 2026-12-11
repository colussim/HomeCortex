// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';
import { qualifySast } from '../scripts/check-web-sast.mjs';

const clean = { errors: [], results: [], paths: { scanned: ['control-plane/web/src/main.tsx'] } };
test('accepts a completed nonempty scan', () => assert.doesNotThrow(() => qualifySast(clean, 0)));
for (const [name, report, status] of [
  ['failed execution', clean, 2],
  ['missing evidence', null, 0],
  ['invalid schema', {}, 0],
  ['scanner errors', { ...clean, errors: [{ message: 'Parse error' }] }, 0],
  ['empty scope', { ...clean, paths: { scanned: [] } }, 0],
  ['missing scope', { ...clean, paths: {} }, 0],
  ['unreviewed findings', { ...clean, results: [{ check_id: 'web.no-dom-html' }] }, 0],
  ['ignored findings', { ...clean, results: [{ extra: { is_ignored: true } }] }, 0],
]) {
  test(`rejects ${name}`, () => assert.throws(() => qualifySast(report, status)));
}
