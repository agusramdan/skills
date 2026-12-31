#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { randomBytes, randomUUID } from 'node:crypto';
import { parseArgs } from 'node:util';
import {
  buildImage, cleanupRuntime, containerLogs, createContainer, execContainer,
  initializeRuntime, localImageId, putArchive, stopRemove, waitContainer,
} from '../lib/docker-runtime.mjs';
import { addonArchive, archiveId, dependencyArchive, gitDependencyArchive, upgradeArchive } from '../lib/archive.mjs';
import { loadConfig, offerDefaultConfig } from '../lib/config.mjs';
import { defaultDockerfile, skillRoot, withSkillBuildContext } from '../lib/dockerfile_selection.mjs';
import { databaseName, discover } from '../lib/guard.mjs';
import { imageAddonNames } from '../lib/image_addons.mjs';
import { errorContext, logReadError, partialLogContext, runnerLocation } from '../lib/log_diagnostics.mjs';
import { CONTAINER_MEMORY_BYTES } from '../lib/resources.mjs';
import { evaluate, imageAddonConflicts, nativeCount, observedTestSummary, odooCommand, targetEvidence } from '../lib/runner.mjs';
import { safeSummary, writeReports } from '../lib/reporter.mjs';
import { doctor } from './doctor.mjs';
import { ODOO_VERSIONS, POSTGRES_VERSIONS } from '../lib/versions.mjs';

const help = `Usage: run_test --repo DIR --module NAME --mode MODE [options]
Modes: install, integration, upgrade, browser, unit`;

function argsFrom(argv) {
  const stringOptions = ['repo', 'odoo-version', 'postgres-version', 'config', 'module', 'mode', 'browser-image', 'odoo-image',
    'dockerfile', 'selenium-image', 'selenium-dockerfile', 'baseline-dir', 'baseline-git', 'test-tags', 'selector', 'timeout',
    'report-dir', 'coverage-min', 'python-version', 'pythonpath', 'base-image', 'build-context'];
  const booleanOptions = ['list-tests', 'dry-run', 'trust-addons', 'coverage'];
  const options = Object.fromEntries(stringOptions.map((name) => [name, { type: 'string' }]));
  for (const name of booleanOptions) options[name] = { type: 'boolean', default: false };
  options['keep-on-failure'] = { type: 'boolean' };
  return parseArgs({ args: argv, strict: true, allowPositionals: false, options }).values;
}

function block(reason, extra = {}) { console.log(JSON.stringify({ status: 'BLOCKED', reason, ...extra })); return 2; }
function shellQuote(value) { return `'${String(value).replaceAll("'", `'"'"'`)}'`; }
function sleep(milliseconds) { return new Promise((resolve) => setTimeout(resolve, milliseconds)); }
function nameOf(module) { return path.basename(module); }

async function waitForDatabase(state, pg, timeoutSeconds) {
  const deadline = Date.now() + Math.min(timeoutSeconds, 120) * 1000;
  while (Date.now() < deadline) {
    const ready = await execContainer(pg, ['pg_isready', '-U', 'odoo']);
    if (ready.status === 0) return;
    await sleep(1000);
  }
  throw new Error('database readiness timed out');
}

async function databaseState(pg, database, module) {
  const query = `SELECT state FROM ir_module_module WHERE name = '${module}'`;
  const result = await execContainer(pg, ['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'odoo', '-d', database, '-At', '-c', query]);
  return result.status === 0 ? result.output.trim() : null;
}

async function buildSelectedImage(state, repo, dockerfile, isDefault, source, buildArgs = {}, buildContext = null) {
  if (source === 'skill') {
    return withSkillBuildContext(repo, dockerfile, buildContext, (context, name) => buildImage(context, name, `odoo-testcontainers/build-${randomUUID()}`, buildArgs));
  }
  const context = buildContext ? fs.realpathSync(buildContext) : (isDefault ? fs.realpathSync(repo) : path.dirname(dockerfile));
  const name = path.relative(context, dockerfile);
  if (name.startsWith('..') || path.isAbsolute(name)) throw new Error('Dockerfile must be inside the build context');
  return buildImage(context, name, `odoo-testcontainers/build-${randomUUID()}`, buildArgs);
}

async function finishResult(args, summary, logs = null) {
  if (args.report_dir) {
    try { writeReports(args.report_dir, summary, logs); }
    catch { summary.report_error = true; }
  }
  const published = safeSummary(summary);
  if (summary.report_error) published.report_error = true;
  console.log(JSON.stringify(published));
  return summary.result === 'PASS' && (!args.check_cleanup || summary.cleanup === 'PASS') && !summary.report_error ? 0 : 1;
}

async function runUnit(args, module, dockerfile, isDefault, source, addonPaths) {
  const unitDir = path.join(module, 'tests', 'unit');
  if (!fs.statSync(unitDir, { throwIfNoEntry: false })?.isDirectory()) return block('UNIT_TESTS_MISSING');
  if (args['dry-run']) { console.log(JSON.stringify({ status: 'NOT_RUN' })); return 0; }
  const repo = fs.realpathSync(args.repo);
  const skill = source === 'skill' ? path.resolve(path.dirname(dockerfile), '..', '..') : skillRoot(repo);
  let runnerArchive;
  try { runnerArchive = addonArchive(path.join(skill, 'unit'), 'scripts'); }
  catch { return block('UNIT_RUNNER_MISSING'); }
  const runId = randomUUID().replaceAll('-', '');
  const start = Date.now();
  const identity = {};
  let state;
  let container;
  let result = 'UNKNOWN_ERROR';
  let evidence = null;
  let diagnostic = null;
  let testLog = null;
  let readError = null;
  let errorDetails = null;
  let failureLocation = null;
  let runtimeObservation = null;
  let coverageObservation = null;
  let cleanup = 'PASS';
  let phase = 'provisioning';
  let stage = 'IMAGE_BUILD_FAILED';
  const capture = Boolean(args.capture_logs);
  try {
    state = await initializeRuntime(runId, { repoPath: repo, ryukDisabled: args.ryuk_disabled, ryukRequired: args.check_cleanup });
    const buildArgs = { ODOO_VERSION: args.odoo_version };
    if (args['base-image']) buildArgs.ODOO_BASE_IMAGE = args['base-image'];
    const imageRef = await buildSelectedImage(state, repo, dockerfile, isDefault, source, buildArgs, args['build-context']);
    stage = 'IMAGE_RESOLUTION_FAILED';
    const image = await localImageId(state.docker, imageRef);
    const imageAddons = addonPaths.length ? await imageAddonNames(state, image, args.odoo_version) : new Set();
    stage = 'ADDON_ARCHIVE_FAILED';
    const archive = dependencyArchive(repo, nameOf(module), addonPaths, imageAddons);
    identity.addon_archive_id = archiveId(archive);
    identity.odoo_image_id = image;
    stage = 'CONTAINER_OPERATION_FAILED';
    const expectedPython = args['python-version'] || (args.odoo_version === '13' ? '3.7.3' : '');
    const runnerArgs = [];
    if (args.coverage) {
      runnerArgs.push('--coverage');
      if (args['coverage-min'] !== undefined) runnerArgs.push('--coverage-min', String(args['coverage-min']));
    }
    if (args.unit_selector) runnerArgs.push('--selector', args.unit_selector);
    if (args['list-tests']) runnerArgs.push('--list-tests');
    const pythonCode = `import importlib.util,runpy,sys; sys.path.insert(0,'/tmp/scripts'); sys.path[1:1]=[p for p in sys.argv[4].split(':') if p]; sys.exit(86) if sys.argv[3] and '.'.join(map(str,sys.version_info[:3])) != sys.argv[3] else None; sys.exit(86) if int(sys.argv[2]) >= 14 and sys.version_info < (3,8) else None; sys.exit(87) if importlib.util.find_spec('pytest') is None else None; sys.exit(88) if '--coverage' in sys.argv[5:] and importlib.util.find_spec('coverage') is None else None; print('ODOO_UNIT_PYTHON_VERSION=' + '.'.join(map(str,sys.version_info[:3]))); sys.argv=['run_tests.py']+sys.argv[5:]+['--addon',sys.argv[1]]; runpy.run_path('/tmp/scripts/run_tests.py',run_name='__main__')`;
    const command = ['-B', '-c', pythonCode, `/mnt/extra-addons/${nameOf(module)}`, args.odoo_version,
      expectedPython, args.pythonpath || '', ...runnerArgs];
    container = await createContainer(state, image, { entrypoint: 'python3', command, networkMode: 'none',
      environment: { PYTHONDONTWRITEBYTECODE: '1' }, memory: CONTAINER_MEMORY_BYTES, cpus: 2 });
    await putArchive(container, '/mnt/extra-addons', archive);
    await putArchive(container, '/tmp', runnerArchive);
    phase = 'target';
    await container.start();
    const exitCode = await waitContainer(container, args.timeout);
    stage = 'LOG_READ_FAILED';
    const log = await containerLogs(container, 4 * 1024 * 1024, { capturePartial: capture });
    testLog = log;
    if (args['list-tests']) {
      const selectors = [...new Set(log.split(/\r?\n/).map((line) => line.trim()).filter((line) => line.includes('::') && line.includes('.py::') && !/^[=<]/.test(line)))].sort();
      if (![0, 5].includes(exitCode)) return block('TEST_COLLECTION_FAILED', { mode: 'unit', module: nameOf(module) });
      console.log(JSON.stringify({ status: 'DISCOVERED', mode: 'unit', module: nameOf(module), selectors }));
      return 0;
    }
    stage = 'RESULT_EVALUATION_FAILED';
    if (capture && exitCode !== 0) errorDetails = errorContext(log, 'tests.log');
    if (args['trust-addons']) {
      evidence = new Map([[0, 'OBSERVED_SUCCESS_NOT_VERIFIED'], [5, 'NO_TESTS_EXECUTED']]).get(exitCode) ?? 'UNKNOWN_ERROR';
      if (exitCode === 1 && /^(?:=+\s*)?[^\n]*\b[1-9][0-9]* failed\b[^\n]*\bin [0-9.]+s(?:\s*=+)?$/m.test(log)) evidence = 'TEST_ASSERTION_FAILED';
      else if (exitCode === 1 && args.coverage && /^ODOO_UNIT_COVERAGE_BELOW_THRESHOLD$/m.test(log)) evidence = 'COVERAGE_BELOW_THRESHOLD';
      if (exitCode === 2 && /^_+ ERROR collecting .+ _+$/m.test(log)) diagnostic = 'TEST_COLLECTION_FAILED';
      if ([86, 87, 88].includes(exitCode)) diagnostic = exitCode === 86 ? 'INVALID_RUNTIME' : 'DEPENDENCY_MISSING';
      if (['TEST_ASSERTION_FAILED', 'NO_TESTS_EXECUTED', 'COVERAGE_BELOW_THRESHOLD'].includes(evidence)) result = evidence;
      const versions = [...log.matchAll(/^ODOO_UNIT_PYTHON_VERSION=(\d{1,3}\.\d{1,3}\.\d{1,3})\s*$/gm)];
      if (versions.length === 1) runtimeObservation = versions[0][1];
      if (args.coverage) {
        const matches = [...log.matchAll(/^TOTAL\s+(\d+)\s+(\d+)\s+(\d+(?:\.\d+)?)%\s*$/gm)];
        if (matches.length === 1) {
          const [, statementsText, missingText, percentText] = matches[0];
          const statements = Number(statementsText), missing = Number(missingText), percent = Number(percentText);
          if (missing <= statements && statements <= 1_000_000_000 && percent >= 0 && percent <= 100) {
            coverageObservation = { observed_coverage_statements: statements, observed_coverage_missing: missing, observed_coverage_percent: percent };
          }
        }
      }
    } else evidence = 'NOT_VERIFIED';
    if (!['INVALID_RUNTIME', 'DEPENDENCY_MISSING'].includes(diagnostic)) phase = 'target_evaluated';
  } catch (error) {
    result = /timed out|timeout/i.test(String(error?.message)) ? 'TIMEOUT' : 'UNKNOWN_ERROR';
    diagnostic = stage;
    failureLocation = runnerLocation(error);
    if (stage === 'LOG_READ_FAILED') {
      readError = logReadError(error, 'tests.log');
      if (capture) [testLog, errorDetails] = partialLogContext(error, 'tests.log');
    }
  } finally {
    if (state) cleanup = await cleanupRuntime(state, [container], { uncertain: false });
  }
  if (!args.check_cleanup) cleanup = null;
  const summary = { run_id: runId, result, cleanup, phase, provisional_evidence: evidence, mode: 'unit', module: nameOf(module),
    odoo_version: args.odoo_version, postgres_version: args.postgres_version, trusted_addons: Boolean(args['trust-addons']),
    capture_logs: capture, duration_seconds: Math.round((Date.now() - start) / 10) / 100,
    diagnostic, ...identity, ...(readError ? { log_read_error: readError } : {}), ...(failureLocation ? { runner_location: failureLocation } : {}),
    ...(errorDetails ? { error_context: errorDetails } : {}), ...(coverageObservation ?? {}),
    ...(runtimeObservation ? { observed_python_version: runtimeObservation } : {}) };
  return finishResult(args, summary, capture && testLog !== null ? { 'tests.log': testLog } : null);
}

async function runBrowser(args, module, dockerfile, isDefault, source, seleniumDockerfile, addonPaths) {
  if (!fs.statSync(path.join(module, 'tests', 'browser'), { throwIfNoEntry: false })?.isDirectory()) return block('BROWSER_TESTS_MISSING');
  if (args['dry-run']) { console.log(JSON.stringify({ status: 'NOT_RUN' })); return 0; }
  const runId = randomUUID().replaceAll('-', '');
  const db = databaseName(args.odoo_version, nameOf(module));
  const password = randomBytes(24).toString('hex');
  const start = Date.now();
  const resources = [];
  let state;
  let network = null;
  let pg = null;
  let app = null;
  let browser = null;
  let tests = null;
  let result = 'UNKNOWN_ERROR', evidence = null, phase = 'provisioning', diagnostic = null, cleanup = 'PASS';
  let testLog = null, readError = null, errorDetails = null, failureLocation = null;
  let stage = 'NETWORK_SETUP_FAILED';
  const capture = Boolean(args.capture_logs);
  const identity = {};
  try {
    state = await initializeRuntime(runId, { repoPath: args.repo, ryukDisabled: args.ryuk_disabled, ryukRequired: args.check_cleanup });
    network = state.network;
    let odooRef = args['browser-image'] || `odoo:${args.odoo_version}.0`;
    if (dockerfile) {
      stage = 'IMAGE_BUILD_FAILED';
      odooRef = await buildSelectedImage(state, args.repo, dockerfile, isDefault, source, {}, null);
    }
    let seleniumRef = args['selenium-image'];
    if (seleniumDockerfile) {
      stage = 'IMAGE_BUILD_FAILED';
      seleniumRef = await buildImage(path.dirname(seleniumDockerfile), path.basename(seleniumDockerfile), `odoo-testcontainers/selenium-${runId}`);
    }
    stage = 'IMAGE_RESOLUTION_FAILED';
    const pgImage = await localImageId(state.docker, `postgres:${args.postgres_version}`);
    const odooImage = await localImageId(state.docker, odooRef);
    const seleniumImage = await localImageId(state.docker, seleniumRef);
    const imageAddons = addonPaths.length ? await imageAddonNames(state, odooImage, args.odoo_version) : new Set();
    stage = 'ADDON_ARCHIVE_FAILED';
    const archive = dependencyArchive(args.repo, nameOf(module), addonPaths, imageAddons);
    identity.addon_archive_id = archiveId(archive);
    Object.assign(identity, { postgres_image_id: pgImage, odoo_image_id: odooImage, selenium_image_id: seleniumImage });
    const prepare = async (image, alias, options = {}) => {
      const container = await createContainer(state, image, { network, aliases: [alias], memory: CONTAINER_MEMORY_BYTES, cpus: 2, ...options });
      resources.unshift(container);
      return container;
    };
    stage = 'CONTAINER_OPERATION_FAILED';
    pg = await prepare(pgImage, 'db', { environment: { POSTGRES_USER: 'odoo', POSTGRES_PASSWORD: password } });
    await pg.start();
    stage = 'DATABASE_READINESS_FAILED';
    await waitForDatabase(state, pg, args.timeout);
    const command = ['odoo', `--database=${db}`, '--db_host=db', '--db_user=odoo',
      '--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons', `--init=${nameOf(module)}`,
      '--without-demo=all', '--http-interface=0.0.0.0'];
    stage = 'CONTAINER_OPERATION_FAILED';
    app = await prepare(odooImage, 'odoo', { command, environment: { PASSWORD: password } });
    if ((await imageAddonConflicts(state, app, archive, args.odoo_version)).length) throw Object.assign(new Error('addon origin conflict'), { conflict: true });
    await putArchive(app, '/mnt/extra-addons', archive);
    await app.start();
    browser = await prepare(seleniumImage, 'selenium');
    await browser.start();
    stage = 'BROWSER_READINESS_FAILED';
    const readiness = "import json,urllib.request; urllib.request.urlopen('http://odoo:8069/web/login', timeout=3); assert json.load(urllib.request.urlopen('http://selenium:4444/status', timeout=3))['value']['ready']";
    const deadline = Date.now() + Math.min(args.timeout, 120) * 1000;
    while (Date.now() < deadline) {
      try { const ready = await execContainer(browser, ['python3', '-c', readiness]); if (ready.status === 0) break; } catch {}
      await sleep(2000);
    }
    if (Date.now() >= deadline) throw new Error('Odoo or Selenium readiness timed out');
    phase = 'target';
    stage = 'CONTAINER_OPERATION_FAILED';
    const testPath = `/tmp/${nameOf(module)}/tests/browser`;
    tests = await prepare(seleniumImage, 'browser-tests', { entrypoint: 'python3',
      command: ['-m', 'pytest', '-q', '--import-mode=importlib', `--rootdir=${testPath}`, `--confcutdir=${testPath}`, testPath],
      environment: { ODOO_URL: 'http://odoo:8069', ODOO_DATABASE: db, SELENIUM_REMOTE_URL: 'http://selenium:4444/wd/hub', PYTHONDONTWRITEBYTECODE: '1' } });
    await putArchive(tests, '/tmp', archive);
    await tests.start();
    const exitCode = await waitContainer(tests, args.timeout);
    stage = 'LOG_READ_FAILED';
    const log = await containerLogs(tests, 4 * 1024 * 1024, { capturePartial: capture });
    testLog = log;
    stage = 'RESULT_EVALUATION_FAILED';
    if (capture && exitCode !== 0) errorDetails = errorContext(log, 'tests.log');
    if (args['trust-addons']) {
      evidence = new Map([[0, 'OBSERVED_SUCCESS_NOT_VERIFIED'], [5, 'NO_TESTS_EXECUTED']]).get(exitCode) ?? 'UNKNOWN_ERROR';
      if (exitCode === 1 && /^(?:=+\s*)?[^\n]*\b[1-9][0-9]* failed\b[^\n]*\bin [0-9.]+s(?:\s*=+)?$/m.test(log)) evidence = 'TEST_ASSERTION_FAILED';
      else if (exitCode === 1 && /^.*No module named pytest$/m.test(log)) diagnostic = 'DEPENDENCY_MISSING';
      if (exitCode === 2 && /^_+ ERROR collecting .+ _+$/m.test(log)) diagnostic = 'TEST_COLLECTION_FAILED';
      if (['TEST_ASSERTION_FAILED', 'NO_TESTS_EXECUTED'].includes(evidence)) result = evidence;
    } else evidence = 'NOT_VERIFIED';
    if (diagnostic !== 'DEPENDENCY_MISSING') phase = 'target_evaluated';
  } catch (error) {
    if (error?.conflict) result = 'ADDON_ORIGIN_CONFLICT';
    else result = /timed out|timeout/i.test(String(error?.message)) ? 'TIMEOUT' : 'UNKNOWN_ERROR';
    diagnostic = stage;
    failureLocation = runnerLocation(error);
    if (stage === 'LOG_READ_FAILED') {
      readError = logReadError(error, 'tests.log');
      if (capture) [testLog, errorDetails] = partialLogContext(error, 'tests.log');
    }
  } finally {
    if (state) cleanup = await cleanupRuntime(state, resources, { uncertain: false });
  }
  if (!args.check_cleanup) cleanup = null;
  const summary = { run_id: runId, result, cleanup, phase, provisional_evidence: evidence, mode: 'browser', module: nameOf(module),
    odoo_version: args.odoo_version, postgres_version: args.postgres_version, trusted_addons: Boolean(args['trust-addons']),
    capture_logs: capture, duration_seconds: Math.round((Date.now() - start) / 10) / 100, diagnostic, ...identity,
    ...(readError ? { log_read_error: readError } : {}), ...(failureLocation ? { runner_location: failureLocation } : {}), ...(errorDetails ? { error_context: errorDetails } : {}) };
  return finishResult(args, summary, capture && testLog !== null ? { 'tests.log': testLog } : null);
}

async function runNative(args, module, dockerfile, isDefault, source, addonPaths) {
  if (args['dry-run']) { console.log(JSON.stringify({ status: 'NOT_RUN' })); return 0; }
  const runId = randomUUID().replaceAll('-', '');
  const db = databaseName(args.odoo_version, nameOf(module));
  const password = randomBytes(24).toString('hex');
  const start = Date.now();
  const identity = {};
  let state, network, pg, app;
  let result = 'UNKNOWN_ERROR', cleanup = 'PASS', phase = 'provisioning', evidence = null, testCount = null;
  let odooLog = null, observedTests = null, diagnostic = null, originConflicts = null;
  let errorDetails = null, readError = null, failureLocation = null;
  let stage = 'NETWORK_SETUP_FAILED';
  const capture = Boolean(args.capture_logs);
  try {
    state = await initializeRuntime(runId, { repoPath: args.repo, ryukDisabled: args.ryuk_disabled, ryukRequired: args.check_cleanup });
    network = state.network;
    const daemonId = (await state.docker.info()).ID;
    let imageReference = args['browser-image'] || `odoo:${args.odoo_version}.0`;
    if (dockerfile) {
      stage = 'IMAGE_BUILD_FAILED';
      imageReference = await buildSelectedImage(state, args.repo, dockerfile, isDefault, source, {}, null);
    }
    stage = 'IMAGE_RESOLUTION_FAILED';
    const addonImageNames = addonPaths.length ? await imageAddonNames(state, imageReference, args.odoo_version) : new Set();
    stage = 'ADDON_ARCHIVE_FAILED';
    let baselineArchive = null;
    let baselineCommit = null;
    if (args.mode === 'upgrade') {
      if (args['baseline-git']) {
        [baselineCommit, baselineArchive] = gitDependencyArchive(args.repo, args['baseline-git'], nameOf(module), addonPaths, addonImageNames);
      } else {
        const baseline = fs.realpathSync(args['baseline-dir']);
        baselineArchive = dependencyArchive(path.dirname(baseline), nameOf(module), addonPaths, addonImageNames);
      }
    }
    let targetArchive = dependencyArchive(args.repo, nameOf(module), addonPaths, addonImageNames);
    if (baselineArchive) targetArchive = upgradeArchive(baselineArchive, targetArchive, nameOf(module));
    stage = 'IMAGE_RESOLUTION_FAILED';
    Object.assign(identity, {
      postgres_image_id: await localImageId(state.docker, `postgres:${args.postgres_version}`),
      odoo_image_id: await localImageId(state.docker, imageReference), addon_archive_id: archiveId(targetArchive),
    });
    if (baselineArchive) identity.baseline_archive_id = archiveId(baselineArchive);
    if (baselineCommit) identity.baseline_git_commit = baselineCommit;
    stage = 'CONTAINER_OPERATION_FAILED';
    const command = odooCommand(db, nameOf(module), args.mode, args.test_tags ?? null);
    if (args['list-tests'] && args.mode === 'integration') {
      const inventory = "import json,sys; from odoo import tools; from odoo.tests import loader; database,module=sys.argv[1:3]; tools.config.parse_config(['--database='+database,'--db_host=db','--db_user=odoo','--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons']); tools.config['test_tags']='*'; selectors=set(); [(selectors.add('/%s:%s.%s' % (module,type(case).__name__,case._testMethodName))) for position in ('at_install','post_install') for case in loader.unwrap_suite(loader.make_suite([module],position))]; print('ODOO_TEST_INVENTORY='+json.dumps(sorted(selectors)))";
      const install = odooCommand(db, nameOf(module), 'install').map(shellQuote).join(' ');
      const inventoryCommand = ['python3', '-c', inventory, db, nameOf(module)].map(shellQuote).join(' ');
      command.splice(0, command.length, '/bin/sh', '-c', `${install} && ${inventoryCommand}`);
    }
    const pg = await createContainer(state, identity.postgres_image_id, { network, aliases: ['db'],
      environment: { POSTGRES_USER: 'odoo', POSTGRES_PASSWORD: password }, memory: CONTAINER_MEMORY_BYTES, cpus: 1 });
    // Keep PostgreSQL first in the teardown list.
    state.appContainers = [pg];
    await pg.start();
    stage = 'DATABASE_READINESS_FAILED';
    await waitForDatabase(state, pg, args.timeout);
    if (args.mode === 'upgrade') {
      phase = 'baseline';
      stage = 'BASELINE_SETUP_FAILED';
      const baseline = await createContainer(state, identity.odoo_image_id, { network, command: odooCommand(db, nameOf(module), 'install'),
        environment: { PASSWORD: password }, memory: CONTAINER_MEMORY_BYTES, cpus: 2 });
      state.appContainers.unshift(baseline);
      await verifyDaemon(state.docker, daemonId);
      if (await imageAddonConflicts(state, baseline, targetArchive, args.odoo_version).then((names) => names.length)) {
        throw Object.assign(new Error('addon origin conflict'), { conflict: true });
      }
      await putArchive(baseline, '/mnt/extra-addons', baselineArchive);
      await baseline.start();
      const baselineExit = await waitContainer(baseline, args.timeout);
      stage = 'LOG_READ_FAILED';
      const baselineLog = await containerLogs(baseline, 4 * 1024 * 1024, { capturePartial: capture });
      odooLog = baselineLog;
      stage = 'BASELINE_SETUP_FAILED';
      const baselineState = await databaseState(pg, db, nameOf(module));
      if (evaluate(baselineExit, baselineLog, 'install', baselineState, nameOf(module), true, true) !== 'PASS') {
        if (capture) errorDetails = errorContext(baselineLog, 'odoo.log');
        throw new Error('baseline installation not verified');
      }
      await stopRemove(baseline);
      state.appContainers = state.appContainers.filter((container) => container !== baseline);
    }
    phase = 'target';
    odooLog = null;
    stage = 'CONTAINER_OPERATION_FAILED';
    app = await createContainer(state, identity.odoo_image_id, { network, command, environment: { PASSWORD: password }, memory: CONTAINER_MEMORY_BYTES, cpus: 2 });
    state.appContainers.unshift(app);
    originConflicts = await imageAddonConflicts(state, app, targetArchive, args.odoo_version);
    if (originConflicts.length) throw Object.assign(new Error('addon origin conflict'), { conflict: true });
    await putArchive(app, '/mnt/extra-addons', targetArchive);
    await app.start();
    const exitCode = await waitContainer(app, args.timeout);
    stage = 'LOG_READ_FAILED';
    const log = await containerLogs(app, 4 * 1024 * 1024, { capturePartial: capture });
    odooLog = log;
    stage = 'RESULT_EVALUATION_FAILED';
    if (args['list-tests'] && args.mode === 'integration') {
      const found = [...log.matchAll(/^ODOO_TEST_INVENTORY=(\[[^\n]*\])\s*$/gm)];
      if (exitCode !== 0 || found.length !== 1) return block('TEST_DISCOVERY_FAILED', { mode: 'integration', module: nameOf(module) });
      console.log(JSON.stringify({ status: 'DISCOVERED', mode: 'integration', module: nameOf(module), selectors: JSON.parse(found[0][1]) }));
      return 0;
    }
    observedTests = observedTestSummary(log);
    if (capture && (exitCode !== 0 || observedTests?.observed_test_status === 'FAILURES_OBSERVED')) errorDetails = errorContext(log, 'odoo.log');
    const stateName = await databaseState(pg, db, nameOf(module));
    [result, evidence, testCount] = targetEvidence(exitCode, log, args.mode, stateName, nameOf(module), Boolean(args['trust-addons']), true);
    phase = 'target_evaluated';
  } catch (error) {
    if (error?.conflict) result = 'ADDON_ORIGIN_CONFLICT';
    else result = /timed out|timeout/i.test(String(error?.message)) ? 'TIMEOUT' : 'UNKNOWN_ERROR';
    if (!error?.conflict) {
      diagnostic = stage;
      failureLocation = runnerLocation(error);
      if (stage === 'LOG_READ_FAILED') {
        readError = logReadError(error, 'odoo.log');
        if (capture) [odooLog, errorDetails] = partialLogContext(error, 'odoo.log');
      }
    }
  } finally {
    if (state) cleanup = await cleanupRuntime(state, state.appContainers ?? [], { uncertain: false });
  }
  if (!args.check_cleanup) cleanup = null;
  const summary = { run_id: runId, database: db, result, cleanup, phase, provisional_evidence: evidence, native_test_count: testCount,
    trusted_addons: Boolean(args['trust-addons']), duration_seconds: Math.round((Date.now() - start) / 10) / 100,
    module: nameOf(module), mode: args.mode, odoo_version: args.odoo_version, postgres_version: args.postgres_version,
    capture_logs: capture, diagnostic, ...identity, origin_conflicts: originConflicts,
    ...(readError ? { log_read_error: readError } : {}), ...(failureLocation ? { runner_location: failureLocation } : {}),
    ...(errorDetails ? { error_context: errorDetails } : {}), ...(observedTests ?? {}) };
  return finishResult(args, summary, capture && odooLog !== null ? { 'odoo.log': odooLog } : null);
}

async function main() {
  if (process.argv.includes('--help') || process.argv.includes('-h')) { console.log(help); return 0; }
  let args;
  try { args = argsFrom(process.argv.slice(2)); }
  catch (error) { console.error(`${help}\n${error.message}`); return 2; }
  if (!args.repo || !args.module || !args.mode) { console.error(help); return 2; }
  if (!ODOO_VERSIONS.includes(args['odoo-version'] ?? '13')) return 2;
  if (args['postgres-version'] && !POSTGRES_VERSIONS.includes(args['postgres-version'])) return 2;
  args.odoo_version = args['odoo-version'];
  args.postgres_version = args['postgres-version'];
  args.timeout = args.timeout === undefined ? undefined : Number(args.timeout);
  args.report_dir = args['report-dir'];
  args.keep_on_failure = args['keep-on-failure'];
  args.trust_addons = args['trust-addons'];
  if (!['install', 'integration', 'upgrade', 'browser', 'unit'].includes(args.mode)) return 2;
  if (args['list-tests'] && !['unit', 'integration'].includes(args.mode)) return 2;
  if (args['list-tests'] && (args.selector !== undefined || args['test-tags'] !== undefined)) return 2;
  if (args.selector !== undefined) {
    if (args.mode === 'unit') {
      if (args['test-tags'] !== undefined) return 2;
      args.unit_selector = args.selector;
    } else if (args.mode === 'integration') {
      if (args['test-tags'] !== undefined) return 2;
      args.test_tags = args.selector === '*' ? `*/${args.module}` : (args.selector.startsWith('/') ? `*${args.selector}` : args.selector);
    } else return 2;
  } else args.test_tags = args['test-tags'];
  if (args.mode !== 'unit' && (args.coverage || args['coverage-min'] !== undefined || args['python-version'] || args.pythonpath || args['base-image'] || args['build-context'])) return 2;
  if (args['coverage-min'] !== undefined && (!args.coverage || !Number.isFinite(Number(args['coverage-min'])) || Number(args['coverage-min']) < 0 || Number(args['coverage-min']) > 100)) return 2;
  if (args['python-version'] && !/^\d+\.\d+\.\d+$/.test(args['python-version'])) return 2;
  if (args['build-context'] && !fs.statSync(args['build-context'], { throwIfNoEntry: false })?.isDirectory()) return 2;
  if (args.test_tags !== undefined && (['install', 'unit'].includes(args.mode) || !args.test_tags.trim())) return 2;
  const remoteBrowser = Boolean(args['selenium-image'] || args['selenium-dockerfile']);
  if (remoteBrowser && args.mode !== 'browser') return 2;
  if (remoteBrowser && args.test_tags) return 2;
  if (args.mode === 'browser' && !args.test_tags && !remoteBrowser) return 2;
  if (args.mode !== 'browser' && (args['browser-image'] || args['odoo-image'])) return 2;
  if (args['browser-image'] && args['odoo-image']) return 2;
  if (args['dockerfile'] && (args['browser-image'] || args['odoo-image'])) return 2;
  if (args['baseline-dir'] && args['baseline-git']) return 2;
  if (args['baseline-dir'] && args.mode !== 'upgrade' || args['baseline-git'] && args.mode !== 'upgrade') return 2;
  if (args.mode === 'upgrade' && !args['baseline-dir'] && !args['baseline-git']) return block('invalid addon or baseline');
  let config;
  try {
    await offerDefaultConfig(args.repo, args.config, args.odoo_version, args.postgres_version);
    config = loadConfig(args.repo, args.config, {
      odoo_version: args.odoo_version, postgres_version: args.postgres_version,
      timeout: args.timeout, report_dir: args.report_dir, keep_on_failure: args.keep_on_failure,
    });
    Object.assign(args, config);
  } catch { return block('INVALID_CONFIGURATION'); }
  if (args.keep_on_failure) return block('keep-on-failure not supported with Ryuk');
  const repo = fs.realpathSync(args.repo);
  let dockerfile = args['dockerfile'] ? path.resolve(args['dockerfile']) : null;
  const seleniumDockerfile = args['selenium-dockerfile'] ? path.resolve(args['selenium-dockerfile']) : null;
  let isDefault = false;
  let source = null;
  if (!dockerfile && !args['browser-image'] && !args['odoo-image']) {
    const selected = defaultDockerfile(repo, args.mode, { remoteBrowser, version: args.odoo_version });
    dockerfile = selected.dockerfile;
    isDefault = selected.isDefault;
    source = selected.source;
  }
  const validation = await doctor(repo, args.odoo_version, args.module, args.config, config, {
    mode: args.mode, odoo_image: args['browser-image'] ?? args['odoo-image'], selenium_image: args['selenium-image'],
    selenium_dockerfile: seleniumDockerfile, dockerfile: args['dockerfile'] ? dockerfile : null, build_context: args['build-context'],
  });
  if (!validation.ok) return block('DOCTOR_FAILED', { doctor: validation });
  let module;
  try {
    module = discover(repo, args.module);
    if (args.mode === 'upgrade' && args['baseline-dir']) {
      const baseline = fs.realpathSync(args['baseline-dir']);
      if (path.basename(baseline) !== args.module || discover(path.dirname(baseline), args.module) !== baseline) throw new Error('invalid baseline addon');
      args['baseline-dir'] = baseline;
    }
  } catch { return block('invalid addon or baseline'); }
  if (path.dirname(module) === path.parse(module).root) return block('host root mount forbidden');
  const addonPaths = args.addon_paths ?? [];
  if (args.mode === 'unit') return runUnit(args, module, dockerfile, isDefault, source, addonPaths);
  if (remoteBrowser) return runBrowser(args, module, dockerfile, isDefault, source, seleniumDockerfile, addonPaths);
  return runNative(args, module, dockerfile, isDefault, source, addonPaths);
}

process.exitCode = await main();
