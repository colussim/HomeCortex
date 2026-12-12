// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { spawnSync } from 'node:child_process';
import { mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { qualifySast } from './check-web-sast.mjs';

const directory = resolve('.local/reports/go-sast');
mkdirSync(directory, { recursive: true });
const env = { ...process.env, SEMGREP_LOG_FILE: resolve(directory, 'scanner.log'), SEMGREP_SETTINGS_FILE: resolve(directory, 'settings.yml'), SEMGREP_SEND_METRICS: 'off', SEMGREP_ENABLE_VERSION_CHECK: '0', OPENGREP_ENABLE_VERSION_CHECK: '0' };
try {
  const version = spawnSync('opengrep', ['--version'], { env, encoding: 'utf8' });
  if (version.status !== 0 || version.stdout.trim() !== '1.33.1') throw new Error('OpenGrep 1.33.1 is required.');
  const testing = process.argv.includes('--test');
  const scope = readdirSync('control-plane').filter((name) => name.endsWith('.go')).map((name) => `control-plane/${name}`);
  const args = testing ? ['test', '--strict', '--config', '.opengrep/go', 'tests/opengrep/go'] : ['scan', '--strict', '--json', '--disable-nosem', '--config', '.opengrep/go', '--disable-version-check', ...scope];
  const result = spawnSync('opengrep', args, { env, encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
  writeFileSync(resolve(directory, testing ? 'fixtures.txt' : 'scanner.json'), result.stdout ?? '');
  writeFileSync(resolve(directory, testing ? 'fixtures.stderr.txt' : 'scanner.stderr.txt'), result.stderr ?? '');
  if (result.error) throw result.error;
  if (testing) {
    if (result.status !== 0) throw new Error('Go security rule fixtures failed.');
  } else qualifySast(JSON.parse(result.stdout), result.status);
  console.log(testing ? 'Go security rule fixtures passed.' : 'Go security scope contains no findings or scanner errors.');
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
