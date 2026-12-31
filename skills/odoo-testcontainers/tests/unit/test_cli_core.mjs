import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import test from 'node:test';

import { dependencyArchive } from '../../lib/archive.mjs';
import { loadConfig } from '../../lib/config.mjs';
import { odooCommand, targetEvidence } from '../../lib/runner.mjs';
import { defaultPostgres } from '../../lib/versions.mjs';

async function withRepo(callback) {
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), 'odoo-testcontainers-core-'));
  try { await callback(repo); }
  finally { fs.rmSync(repo, { recursive: true, force: true }); }
}

function writeConfig(repo, content) {
  fs.writeFileSync(path.join(repo, '.odoo-testcontainers.yaml'), content);
}

test('loads Odoo 20, PostgreSQL 15, and the Docker daemon worktree source', async () => {
  await withRepo((repo) => {
    writeConfig(repo, [
      'odoo:', '  version: "20"', 'postgres:', '  version: "15"',
      'docker:', "  host_repo_path: '/daemon/worktrees/demo'", '',
    ].join('\n'));
    const config = loadConfig(repo);
    assert.equal(config.odoo_version, '20');
    assert.equal(config.postgres_version, '15');
    assert.equal(config.host_repo_path, '/daemon/worktrees/demo');
  });
});

test('defaults PostgreSQL to two major versions below Odoo', () => {
  for (const version of ['13', '14', '15', '16', '17', '18', '19', '20']) {
    assert.equal(defaultPostgres(version), String(Number(version) - 2));
  }
});

test('uses the Odoo-derived PostgreSQL default when config omits postgres.version', async () => {
  await withRepo((repo) => {
    writeConfig(repo, 'odoo:\n  version: "20"\n');
    assert.equal(loadConfig(repo).postgres_version, '18');
  });
});

test('rejects invalid Docker paths and report paths that traverse symlinks', async () => {
  await withRepo((repo) => {
    for (const hostPath of ['relative/worktree', '/', '/bad,path']) {
      writeConfig(repo, `docker:\n  host_repo_path: '${hostPath}'\n`);
      assert.throws(() => loadConfig(repo), /Docker host repository path/);
    }
    writeConfig(repo, 'reports:\n  directory: .runtime/test-results/escape\n');
    fs.mkdirSync(path.join(repo, '.runtime'), { recursive: true });
    fs.symlinkSync(os.tmpdir(), path.join(repo, '.runtime', 'test-results'));
    assert.throws(() => loadConfig(repo), /report directory outside allowed roots/);
  });
});

test('archives the target and local transitive dependencies once', async () => {
  await withRepo((repo) => {
    for (const [name, depends] of [['target', ['local_dep', 'base']], ['local_dep', ['base']], ['unused', []]]) {
      const directory = path.join(repo, name);
      fs.mkdirSync(directory);
      fs.writeFileSync(path.join(directory, '__manifest__.py'), `{'depends': ${JSON.stringify(depends)}}\n`);
      fs.writeFileSync(path.join(directory, 'model.py'), 'pass\n');
    }
    const archive = dependencyArchive(repo, 'target', [], new Set(['base']));
    const listed = spawnSync('tar', ['-tf', '-'], { input: archive, encoding: 'utf8' });
    assert.equal(listed.status, 0);
    assert.deepEqual([...new Set(listed.stdout.split(/\r?\n/).filter(Boolean).map((entry) => entry.split('/')[0]))].sort(), ['local_dep', 'target']);
  });
});

test('preserves native Odoo commands and conservative result evidence', () => {
  assert.deepEqual(odooCommand('test_odoo20_demo', 'demo', 'integration', '/demo'), [
    'odoo', '--database=test_odoo20_demo', '--db_host=db', '--db_user=odoo',
    '--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons', '--init=demo',
    '--without-demo=all', '--stop-after-init', '--no-http', '--test-enable', '--test-tags=/demo',
  ]);
  assert.deepEqual(targetEvidence(0, 'Modules loaded.', 'install', 'installed', 'demo', false, true),
    ['UNKNOWN_ERROR', 'NOT_VERIFIED', null]);
});
