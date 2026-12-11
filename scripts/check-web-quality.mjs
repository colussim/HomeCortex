// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { createHash, randomUUID } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

process.chdir(fileURLToPath(new URL('..', import.meta.url)));

const directory = resolve(
  '.local/reports/web-redesign/runs',
  `${new Date().toISOString().replaceAll(':', '-')}-${randomUUID().slice(0, 8)}`,
);
mkdirSync(directory, { recursive: true });
try {
  const policy = JSON.parse(readFileSync('quality-gate.json', 'utf8'));
  const base = process.argv[2];
  const reference =
    base && spawnSync('git', ['rev-parse', '--verify', `${base}^{commit}`], { encoding: 'utf8' });
  if (!reference || reference.status !== 0) {
    throw new Error('Provide a valid explicit QUALITY_BASE_REF comparison revision.');
  }
  function files(directory) {
    return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
      if (['node_modules', 'dist'].includes(entry.name)) return [];
      const path = join(directory, entry.name);
      return entry.isDirectory() ? files(path) : [path];
    });
  }
  function snapshot() {
    const paths = [
      ...files('control-plane/web'),
      ...files('.opengrep'),
      'quality-gate.json',
      'Makefile',
      'scripts/check-web-sast.mjs',
      'scripts/check-web-quality.mjs',
      'tests/web-sast.test.mjs',
      ...files('tests/opengrep'),
    ].sort();
    return Object.fromEntries(
      paths.map((path) => [path, createHash('sha256').update(readFileSync(path)).digest('hex')]),
    );
  }
  const identity = snapshot();
  const aggregate = createHash('sha256').update(JSON.stringify(identity)).digest('hex');
  const commands = [
    ['typecheck', 'npm', ['--prefix', 'control-plane/web', 'run', 'typecheck']],
    ['eslint', 'make', ['lint-web']],
    ['styles', 'make', ['lint-styles']],
    ['locales', 'make', ['check-locales']],
    ['coverage', 'make', ['test-web']],
    ['duplication', 'npm', ['--prefix', 'control-plane/web', 'run', 'check:duplication']],
    ['sast-fixtures', 'make', ['test-sast']],
    ['sast', 'make', ['sast']],
    ['build', 'npm', ['--prefix', 'control-plane/web', 'run', 'build']],
  ];
  const results = commands.map(([name, command, args]) => {
    const startedAt = Date.now();
    const result = spawnSync(command, args, { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
    writeFileSync(join(directory, `${name}.stdout.txt`), result.stdout ?? '');
    writeFileSync(join(directory, `${name}.stderr.txt`), result.stderr ?? '');
    console.log(`${name}: ${result.status === 0 ? 'passed' : 'failed or incomplete'}`);
    return {
      name,
      command,
      args,
      startedAt,
      finishedAt: Date.now(),
      exitCode: result.status,
      error: result.error?.message,
    };
  });
  for (const artifact of ['web-coverage', 'web-duplication', 'web-sast']) {
    const source = resolve('.local/reports', artifact);
    if (existsSync(source)) cpSync(source, join(directory, artifact), { recursive: true });
  }
  let measurements;
  let measurementError;
  try {
    for (const [command, artifact] of [
      ['coverage', 'web-coverage/coverage-summary.json'],
      ['duplication', 'web-duplication/jscpd-report.json'],
    ]) {
      const execution = results.find((result) => result.name === command);
      const updatedAt = statSync(resolve('.local/reports', artifact)).mtimeMs;
      if (
        execution.exitCode !== 0 ||
        updatedAt < execution.startedAt ||
        updatedAt > execution.finishedAt
      )
        throw new Error('Required measurement evidence is missing or stale.');
    }
    const coverage = JSON.parse(
      readFileSync(join(directory, 'web-coverage/coverage-summary.json'), 'utf8'),
    ).total;
    const duplication = JSON.parse(
      readFileSync(join(directory, 'web-duplication/jscpd-report.json'), 'utf8'),
    ).statistics.total;
    measurements = { coverage, duplication };
    if (
      policy.applicationCoverage.measurements.some(
        (key) =>
          !Number.isFinite(coverage[key]?.pct) ||
          coverage[key].pct < policy.applicationCoverage.minimumPercent,
      )
    )
      throw new Error('Coverage evidence does not satisfy the policy.');
    if (
      !Number.isFinite(duplication.percentage) ||
      !Number.isFinite(duplication.percentageTokens) ||
      duplication.percentage > policy.duplication.maximumPercent ||
      duplication.percentageTokens > policy.duplication.maximumPercent
    )
      throw new Error('Duplication evidence does not satisfy the policy.');
  } catch (error) {
    measurementError = error.message;
  }
  const unchanged = JSON.stringify(identity) === JSON.stringify(snapshot());
  const versions = Object.fromEntries(
    [
      'typescript',
      'eslint',
      'vitest',
      '@vitest/coverage-v8',
      '@biomejs/biome',
      'jscpd',
      'vite',
    ].map((name) => [
      name,
      JSON.parse(readFileSync(`control-plane/web/node_modules/${name}/package.json`, 'utf8'))
        .version,
    ]),
  );
  const compilerQualified = versions.typescript === policy.compilers.typescript;
  const success =
    results.every((result) => result.exitCode === 0) &&
    unchanged &&
    !measurementError &&
    compilerQualified;
  const report = {
    profile: policy.profile,
    status: success ? 'passed' : 'incomplete',
    source: {
      head: spawnSync('git', ['rev-parse', 'HEAD'], { encoding: 'utf8' }).stdout.trim(),
      comparisonRevision: reference.stdout.trim(),
      state: 'working tree, not a clean commit analysis',
      aggregateSha256: aggregate,
      sha256: identity,
      unchangedDuringValidation: unchanged,
    },
    tools: {
      node: process.version,
      versions,
      compilerQualified,
      packages: JSON.parse(readFileSync('control-plane/web/package.json', 'utf8')),
      lockfileSha256: identity['control-plane/web/package-lock.json'],
    },
    policy,
    results,
    measurements,
    measurementError,
    buildArtifacts: Object.fromEntries(
      files('control-plane/web/dist').map((path) => [
        path,
        createHash('sha256').update(readFileSync(path)).digest('hex'),
      ]),
    ),
    publication: 'disabled',
    projectGate: 'not established by this frontend profile',
  };
  writeFileSync(join(directory, 'gate.json'), JSON.stringify(report, null, 2) + '\n');
  writeFileSync(
    resolve('.local/reports/web-redesign/latest.json'),
    JSON.stringify({ directory, status: report.status }, null, 2) + '\n',
  );
  console.log(`Frontend evidence: ${directory}`);
  if (!success) process.exitCode = 1;
} catch (error) {
  const incomplete = {
    profile: 'homecortex-web',
    status: 'incomplete',
    error: error.message,
    publication: 'disabled',
    source: 'Not qualified. Inspect the retained command output for any completed checks.',
  };
  writeFileSync(join(directory, 'gate.json'), JSON.stringify(incomplete, null, 2) + '\n');
  writeFileSync(
    resolve('.local/reports/web-redesign/latest.json'),
    JSON.stringify({ directory, status: 'incomplete' }, null, 2) + '\n',
  );
  console.error(error.message);
  process.exitCode = 1;
}
