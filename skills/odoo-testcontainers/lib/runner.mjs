import { archiveId } from './archive.mjs';
import { spawnSync } from 'node:child_process';
import { localImageId } from './docker-runtime.mjs';

export { archiveId, localImageId };

export async function runtimeIdentity(docker, image, archive, postgresVersion = '11') {
  return {
    postgres_image_id: await localImageId(docker, `postgres:${postgresVersion}`),
    odoo_image_id: await localImageId(docker, image),
    addon_archive_id: archiveId(archive),
  };
}

export async function verifyDaemon(docker, expected) {
  const actual = (await docker.info()).ID;
  if (typeof expected !== 'string' || !expected || actual !== expected) throw new Error('Docker daemon identity mismatch');
}

export async function verifyContainerImage(docker, container, expected) {
  const info = await container.inspect();
  const actual = await localImageId(docker, info.Config?.Image ?? info.Image);
  if (info.Image !== expected || actual !== expected) throw new Error('container image identity mismatch');
}

export async function imageAddonConflicts(state, container, archive, version) {
  const listed = spawnSync('tar', ['-tf', '-'], { input: archive, encoding: 'utf8', maxBuffer: 1024 * 1024 });
  if (listed.error || listed.status !== 0) throw new Error('invalid addon archive');
  const names = [...new Set(listed.stdout.split(/\r?\n/).map((entry) => /^([a-z][a-z0-9_]*)\//.exec(entry)?.[1]).filter(Boolean))];
  const conflicts = [];
  for (const name of names) {
    let found = false;
    for (const root of ['/usr/lib/python3/dist-packages/odoo/addons', `/var/lib/odoo/addons/${version}.0`, '/mnt/extra-addons']) {
      for (const suffix of ['', '.zip']) {
        try {
          const result = await container.getArchive({ path: `${root}/${name}${suffix}` });
          result?.stream?.destroy?.();
          found = true;
          break;
        } catch (error) {
          if (error.statusCode !== 404 && error.status !== 404) throw error;
        }
      }
      if (found) break;
    }
    if (found) conflicts.push(name);
  }
  return conflicts;
}

export function odooCommand(database, module, mode, testTags = null) {
  if (!/^test_odoo(?:1[3-9]|20)_[a-z0-9_]+$/.test(database) || !/^[a-z][a-z0-9_]*$/.test(module)) throw new Error('invalid database or module');
  if (testTags !== null && (mode === 'install' || !testTags.trim())) throw new Error('test selector requires integration or upgrade mode');
  if (!['install', 'integration', 'upgrade', 'browser'].includes(mode)) throw new Error('unsupported mode');
  if (mode === 'browser' && !testTags) throw new Error('browser requires explicit test selector');
  const command = ['odoo', `--database=${database}`, '--db_host=db', '--db_user=odoo',
    '--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons',
    `${mode === 'upgrade' ? '--update=' : '--init='}${module}`, '--without-demo=all', '--stop-after-init'];
  if (mode !== 'browser') command.push('--no-http');
  if (['integration', 'upgrade', 'browser'].includes(mode)) command.push('--test-enable', `--test-tags=${testTags || `/${module}`}`);
  return command;
}

export function nativeCount(log, module, allowError = false) {
  const expression = /odoo\.modules\.module: (?:odoo\.addons\.([\w]+)\.tests\.[\w.]+ running tests\.|Ran (\d+) tests? in [\d.]+s)/g;
  let match;
  let pending = null;
  let count = null;
  while ((match = expression.exec(log))) {
    if (match[1] !== undefined) {
      if (pending !== null) return null;
      pending = match[1];
    } else {
      if (pending === null) return null;
      if (pending === module) count = (count ?? 0) + Number(match[2]);
      pending = null;
    }
  }
  if (pending !== null || /: skipped |unexpected success for /.test(log) || (!allowError && / ERROR /.test(log))) return null;
  return count;
}

export function observedTestSummary(log) {
  const expression = /odoo\.tests\.result:\s*(?:(?<failures>\d+)\s+failed,\s*)?(?<errors>\d+)\s+error(?:\(s\)|s)?\s+of\s+(?<total>\d+)\s+tests?\b/g;
  const matches = [...log.matchAll(expression)];
  if (!matches.length) return null;
  const match = matches.at(-1).groups;
  const failures = Number(match.failures ?? 0);
  const errors = Number(match.errors);
  return { observed_test_count: Number(match.total), observed_failure_count: failures,
    observed_error_count: errors, observed_test_status: failures || errors ? 'FAILURES_OBSERVED' : 'SUCCESS_OBSERVED' };
}

export function evaluate(exitCode, log, mode, state = null, module = null, trusted = false, logComplete = false) {
  if (!logComplete) {
    if (trusted && state !== null && state !== 'installed') return mode === 'upgrade' ? 'MODULE_UPGRADE_FAILED' : 'MODULE_INSTALL_FAILED';
    return 'UNKNOWN_ERROR';
  }
  if (trusted && module && state !== null && ['integration', 'upgrade'].includes(mode)) {
    const summaries = [...log.matchAll(new RegExp(`odoo\\.modules\\.module: Module ${module}: (\\d+) failures, (\\d+) errors`, 'g'))];
    if (summaries.some((item) => Number(item[2]) > 0)) return 'UNKNOWN_ERROR';
    if (summaries.some((item) => Number(item[1]) > 0)) return 'TEST_ASSERTION_FAILED';
  }
  if (exitCode === 0 && trusted && state === 'installed' && log.includes('odoo.modules.loading: Modules loaded.') && !/ (?:ERROR|CRITICAL) /.test(log)) {
    if (mode === 'install') return 'PASS';
    if (!log.includes('odoo.service.server: All post-tested in ')) return 'UNKNOWN_ERROR';
    const count = nativeCount(log, module);
    if (count === 0) return 'NO_TESTS_EXECUTED';
    if (count !== null) return ['upgrade', 'browser'].includes(mode) ? 'UNKNOWN_ERROR' : 'PASS';
  }
  if (exitCode) return 'UNKNOWN_ERROR';
  if (!trusted || state === null) return 'UNKNOWN_ERROR';
  if (state !== 'installed') return mode === 'upgrade' ? 'MODULE_UPGRADE_FAILED' : 'MODULE_INSTALL_FAILED';
  if (!log.includes('odoo.modules.loading: Modules loaded.') || / (?:ERROR|CRITICAL) /.test(log)) return 'UNKNOWN_ERROR';
  return 'UNKNOWN_ERROR';
}

export function targetEvidence(exitCode, log, mode, state, module, trusted, logComplete = false) {
  const observed = trusted
    ? evaluate(exitCode, log, ['upgrade', 'browser'].includes(mode) ? 'integration' : mode, state, module, true, logComplete)
    : 'NOT_VERIFIED';
  let result = evaluate(exitCode, log, mode, state, module, false, logComplete);
  const provisional = mode === 'browser' && observed === 'PASS' ? 'UNKNOWN_ERROR' : observed;
  if (trusted && ['NO_TESTS_EXECUTED', 'TEST_ASSERTION_FAILED'].includes(provisional)) result = provisional;
  const count = trusted && logComplete && ['integration', 'upgrade', 'browser'].includes(mode) ? nativeCount(log, module, true) : null;
  return [result, provisional === 'PASS' ? 'OBSERVED_SUCCESS_NOT_VERIFIED' : provisional, count];
}
