// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { spawnSync } from 'node:child_process';
import { mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function qualifySast(report, status) {
  if (status !== 0) throw new Error('The scanner did not complete successfully.');
  if (!report || !Array.isArray(report.results) || !Array.isArray(report.errors))
    throw new Error('The scanner report is invalid.');
  if (report.errors.length > 0) throw new Error('The scanner reported errors.');
  if (!Array.isArray(report.paths?.scanned) || report.paths.scanned.length === 0)
    throw new Error('The applicable scan scope is empty.');
  if (report.results.length > 0)
    throw new Error('Security findings require review, including ignored findings.');
}

function main() {
  const directory = resolve('.local/reports/web-sast');
  mkdirSync(directory, { recursive: true });
  const env = {
    ...process.env,
    SEMGREP_LOG_FILE: resolve(directory, 'scanner.log'),
    SEMGREP_SETTINGS_FILE: resolve(directory, 'settings.yml'),
    SEMGREP_SEND_METRICS: 'off',
    SEMGREP_ENABLE_VERSION_CHECK: '0',
    OPENGREP_ENABLE_VERSION_CHECK: '0',
  };
  const version = spawnSync('opengrep', ['--version'], { env, encoding: 'utf8' });
  if (version.status !== 0 || version.stdout.trim() !== '1.33.1')
    throw new Error('OpenGrep 1.33.1 is required.');
  const testing = process.argv.includes('--test');
  const tests = readdirSync('control-plane/web/src/test')
    .filter((name) => /\.(ts|tsx)$/.test(name))
    .map((name) => `control-plane/web/src/test/${name}`);
  const args = testing
    ? ['test', '--strict', '--config', '.opengrep/rules', 'tests/opengrep/web']
    : [
        'scan',
        '--strict',
        '--json',
        '--disable-nosem',
        '--config',
        '.opengrep/rules',
        '--disable-version-check',
        'control-plane/web/src',
        'control-plane/web/scripts',
        'control-plane/web/eslint.config.mjs',
        'control-plane/web/vite.config.ts',
        'control-plane/web/vitest.config.ts',
        'scripts/check-web-sast.mjs',
        'scripts/check-web-quality.mjs',
        'tests/web-sast.test.mjs',
        ...tests,
      ];
  const result = spawnSync('opengrep', args, {
    env,
    encoding: 'utf8',
    maxBuffer: 16 * 1024 * 1024,
  });
  writeFileSync(
    resolve(directory, testing ? 'rule-tests.txt' : 'scanner.json'),
    result.stdout ?? '',
  );
  writeFileSync(
    resolve(directory, testing ? 'rule-tests.stderr.txt' : 'scanner.stderr.txt'),
    result.stderr ?? '',
  );
  if (result.error) throw result.error;
  if (testing) {
    if (result.status !== 0)
      throw new Error('OpenGrep rule tests did not pass. Inspect the local evidence.');
    console.log(result.stdout.trim());
  } else {
    qualifySast(JSON.parse(result.stdout), result.status);
    console.log('OpenGrep completed without findings or scanner errors in the declared web scope.');
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main();
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
