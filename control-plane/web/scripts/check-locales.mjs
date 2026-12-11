// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';

function flatten(value, prefix = '') {
  return Object.entries(value).flatMap(([key, item]) =>
    typeof item === 'string' ? [[prefix + key, item]] : flatten(item, `${prefix}${key}.`),
  );
}
const messages = await Promise.all(
  ['en', 'fr'].map(async (locale) =>
    Object.fromEntries(
      flatten(
        JSON.parse(
          await readFile(new URL(`../src/locales/${locale}.json`, import.meta.url), 'utf8'),
        ),
      ),
    ),
  ),
);
assert.deepEqual(
  Object.keys(messages[0]).sort(),
  Object.keys(messages[1]).sort(),
  'Locale keys must match.',
);
for (const key of Object.keys(messages[0])) {
  const fields = (value) =>
    [...value.matchAll(/\{([a-zA-Z_][\w]*)\}/g)].map((match) => match[1]).sort();
  assert.deepEqual(
    fields(messages[0][key]),
    fields(messages[1][key]),
    `Interpolation mismatch: ${key}`,
  );
}
console.log(
  `Validated ${Object.keys(messages[0]).length} matching locale keys and interpolation fields.`,
);
