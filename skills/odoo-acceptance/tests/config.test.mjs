import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { parseArgs, readProjectSettings } from '../scripts/run_acceptance.mjs';
import { defaultPostgres } from '../lib/versions.mjs';

async function withRepository(run) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'odoo-acceptance-config-'));
  try { await run(directory); }
  finally { await fs.rm(directory, { recursive: true, force: true }); }
}

test('acceptance settings default to case-selected PostgreSQL and bounded runtime defaults', async () => {
  await withRepository(async (repo) => {
    const settings = await readProjectSettings(repo);
    assert.deepEqual(settings, {
      postgresVersion: null,
      timeoutSeconds: 900,
      captureLogs: false,
      keepOnFailure: false,
      checkCleanup: true,
      reportDirectory: '.runtime/test-results',
      addonPaths: [],
    });
    assert.equal(defaultPostgres('20'), '18');
  });
});

test('only .odoo-acceptance.yaml is read, with explicit PostgreSQL override', async () => {
  await withRepository(async (repo) => {
    await fs.writeFile(path.join(repo, '.odoo-testcontainers.yaml'), 'postgres:\n  version: "10"\n');
    let settings = await readProjectSettings(repo);
    assert.equal(settings.postgresVersion, null);

    await fs.mkdir(path.join(repo, 'extra-addons'));
    await fs.writeFile(path.join(repo, '.odoo-acceptance.yaml'), [
      'odoo:',
      '  addons_paths:',
      '    - extra-addons',
      'postgres:',
      '  version: "18"',
      'testing:',
      '  timeout_seconds: 420',
      '  capture_logs: true',
      '  keep_on_failure: true',
      '  check_cleanup: false',
      'reports:',
      '  directory: .runtime/test-results/acceptance',
      '',
    ].join('\n'));
    settings = await readProjectSettings(repo);
    assert.equal(settings.postgresVersion, '18');
    assert.equal(settings.timeoutSeconds, 420);
    assert.equal(settings.captureLogs, true);
    assert.equal(settings.keepOnFailure, true);
    assert.equal(settings.checkCleanup, false);
    assert.equal(settings.reportDirectory, '.runtime/test-results/acceptance');
    assert.deepEqual(settings.addonPaths, [path.join(repo, 'extra-addons')]);
  });
});

test('invalid PostgreSQL and timeout values are rejected', async () => {
  await withRepository(async (repo) => {
    await fs.writeFile(path.join(repo, '.odoo-acceptance.yaml'), 'postgres:\n  version: "19"\n');
    await assert.rejects(readProjectSettings(repo), /postgres.version/);
    await fs.writeFile(path.join(repo, '.odoo-acceptance.yaml'), 'testing:\n  timeout_seconds: nope\n');
    await assert.rejects(readProjectSettings(repo), /testing.timeout_seconds/);
  });
});

test('manual browser sessions are not accepted by the standalone runner', () => {
  assert.throws(
    () => parseArgs(['--repo', '.', '--module', 'sample_addon', '--case', 'approved_flow', '--manual']),
    /Unknown option: --manual/,
  );
});
