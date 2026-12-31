import fs from 'node:fs';
import path from 'node:path';
import { EXCERPT_LINES, LOG_FILES, LOG_READ_MESSAGES, MAX_LINE_CHARS, MAX_PATH_CHARS } from './log_diagnostics.mjs';
import { ODOO_VERSIONS, POSTGRES_VERSIONS } from './versions.mjs';

const enums = {
  result: ['PASS', 'UNKNOWN_ERROR', 'NO_TESTS_EXECUTED', 'TEST_ASSERTION_FAILED', 'COVERAGE_BELOW_THRESHOLD',
    'MODULE_INSTALL_FAILED', 'MODULE_UPGRADE_FAILED', 'ADDON_ORIGIN_CONFLICT', 'TIMEOUT'],
  cleanup: ['PASS', 'CLEANUP_FAILED', 'NOT_VERIFIED'],
  phase: ['provisioning', 'baseline', 'target', 'target_evaluated'],
  diagnostic: ['IMAGE_BUILD_FAILED', 'IMAGE_RESOLUTION_FAILED', 'CONTAINER_OPERATION_FAILED', 'NETWORK_SETUP_FAILED',
    'DATABASE_READINESS_FAILED', 'BROWSER_READINESS_FAILED', 'BASELINE_SETUP_FAILED', 'RESULT_EVALUATION_FAILED',
    'INVALID_RUNTIME', 'DEPENDENCY_MISSING', 'TEST_COLLECTION_FAILED', 'LOG_READ_FAILED', 'DATABASE_CREATE_FAILED',
    'MODULE_INSTALL_FAILED', 'FIXTURE_SETUP_FAILED', 'ODOO_START_FAILED', 'PLAYWRIGHT_RUN_FAILED',
    'ARTIFACT_CAPTURE_FAILED', 'DATABASE_DROP_FAILED'],
  provisional_evidence: ['NOT_VERIFIED', 'OBSERVED_SUCCESS_NOT_VERIFIED', 'UNKNOWN_ERROR', 'NO_TESTS_EXECUTED',
    'TEST_ASSERTION_FAILED', 'COVERAGE_BELOW_THRESHOLD', 'MODULE_INSTALL_FAILED', 'MODULE_UPGRADE_FAILED'],
  observed_test_status: ['FAILURES_OBSERVED', 'SUCCESS_OBSERVED'],
  mode: ['install', 'integration', 'upgrade', 'browser', 'unit', 'acceptance'],
  odoo_version: ODOO_VERSIONS,
  postgres_version: POSTGRES_VERSIONS,
};

const numberFields = ['native_test_count', 'observed_test_count', 'observed_failure_count', 'observed_error_count'];
const hashPatterns = {
  git_commit: /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/,
  baseline_git_commit: /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/,
  odoo_image_id: /^sha256:[0-9a-f]{64}$/,
  postgres_image_id: /^sha256:[0-9a-f]{64}$/,
  selenium_image_id: /^sha256:[0-9a-f]{64}$/,
  playwright_image_id: /^sha256:[0-9a-f]{64}$/,
  addon_archive_id: /^sha256:[0-9a-f]{64}$/,
  baseline_archive_id: /^sha256:[0-9a-f]{64}$/,
};

function validInteger(value) { return Number.isInteger(value) && value >= 0 && value <= 1_000_000_000; }
function safeString(value, maximum) { return typeof value === 'string' && value.length <= maximum && !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(value); }

export function safeSummary(result) {
  if (!result || typeof result.run_id !== 'string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(result.run_id)) throw new Error('invalid run ID');
  const safe = { run_id: result.run_id };
  for (const [key, allowed] of Object.entries(enums)) {
    const value = result[key];
    if (value === undefined || value === null) continue;
    if (typeof value !== 'string' || !allowed.includes(value)) throw new Error('invalid report field');
    safe[key] = value;
  }
  if (!Object.hasOwn(safe, 'result')) throw new Error('invalid report field');
  for (const key of numberFields) {
    if (Object.hasOwn(result, key)) {
      if (result[key] !== null && !validInteger(result[key])) throw new Error('invalid report field');
      safe[key] = result[key];
    }
  }
  if (Object.hasOwn(result, 'duration_seconds')) {
    if (typeof result.duration_seconds !== 'number' || !Number.isFinite(result.duration_seconds) || result.duration_seconds < 0 || result.duration_seconds > 1_000_000_000) throw new Error('invalid report field');
    safe.duration_seconds = result.duration_seconds;
  }
  for (const key of ['trusted_addons', 'capture_logs']) {
    if (Object.hasOwn(result, key)) {
      if (typeof result[key] !== 'boolean') throw new Error('invalid report field');
      safe[key] = result[key];
    }
  }
  if (Object.hasOwn(result, 'observed_exit_code')) {
    if (!Number.isInteger(result.observed_exit_code) || result.observed_exit_code < 0 || result.observed_exit_code > 255) throw new Error('invalid report field');
    safe.observed_exit_code = result.observed_exit_code;
  }
  const coverage = ['observed_coverage_statements', 'observed_coverage_missing', 'observed_coverage_percent'];
  if (coverage.some((key) => Object.hasOwn(result, key))) {
    if (!coverage.every((key) => Object.hasOwn(result, key)) || !validInteger(result.observed_coverage_statements) ||
        !validInteger(result.observed_coverage_missing) || result.observed_coverage_missing > result.observed_coverage_statements ||
        typeof result.observed_coverage_percent !== 'number' || !Number.isFinite(result.observed_coverage_percent) ||
        result.observed_coverage_percent < 0 || result.observed_coverage_percent > 100) throw new Error('invalid report field');
    for (const key of coverage) safe[key] = result[key];
  }
  if (result.observed_python_version !== undefined) {
    if (typeof result.observed_python_version !== 'string' || !/^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(result.observed_python_version)) throw new Error('invalid report field');
    safe.observed_python_version = result.observed_python_version;
  }
  if (result.runner_location != null) {
    const location = result.runner_location;
    if (!location || Object.keys(location).sort().join(',') !== 'file,line' || typeof location.file !== 'string' ||
        !/\.(?:mjs|js)$/.test(location.file) || location.file.length > MAX_PATH_CHARS ||
        location.file.split('/').some((part) => !part || part === '.' || part === '..') || !validInteger(location.line) || location.line < 1) {
      throw new Error('invalid report field');
    }
    safe.runner_location = location;
  }
  if (result.log_read_error != null) {
    const error = result.log_read_error;
    if (!error || Object.keys(error).sort().join(',') !== 'log_file,message,reason' || !LOG_FILES.includes(error.log_file) ||
        !Object.hasOwn(LOG_READ_MESSAGES, error.reason) || LOG_READ_MESSAGES[error.reason] !== error.message) throw new Error('invalid report field');
    safe.log_read_error = error;
  }
  if (result.error_context != null) {
    const context = result.error_context;
    const required = ['error_marker_found', 'excerpt_start_line', 'lines', 'log_file', 'log_start_line'];
    const allowed = [...required, 'source_file', 'source_line', 'log_incomplete', 'detail', 'detail_line'];
    if (result.capture_logs !== true || !context || required.some((key) => !Object.hasOwn(context, key)) ||
        Object.keys(context).some((key) => !allowed.includes(key)) || !LOG_FILES.includes(context.log_file) ||
        typeof context.error_marker_found !== 'boolean' || !validInteger(context.log_start_line) || context.log_start_line < 1 ||
        !validInteger(context.excerpt_start_line) || context.excerpt_start_line < 1 || !Array.isArray(context.lines) ||
        context.lines.length < 1 || context.lines.length > EXCERPT_LINES || context.lines.some((line) => !safeString(line, MAX_LINE_CHARS)) ||
        (Object.hasOwn(context, 'source_file') !== Object.hasOwn(context, 'source_line')) ||
        (Object.hasOwn(context, 'detail') !== Object.hasOwn(context, 'detail_line'))) throw new Error('invalid report field');
    if (Object.hasOwn(context, 'log_incomplete') && typeof context.log_incomplete !== 'boolean') throw new Error('invalid report field');
    if (Object.hasOwn(context, 'source_file') && (!safeString(context.source_file, MAX_PATH_CHARS) || !validInteger(context.source_line) || context.source_line < 1)) throw new Error('invalid report field');
    if (Object.hasOwn(context, 'detail') && (!safeString(context.detail, MAX_LINE_CHARS) || !validInteger(context.detail_line) || context.detail_line < 1)) throw new Error('invalid report field');
    safe.error_context = context;
  }
  for (const key of ['database', 'module']) {
    const value = result[key];
    if (value !== undefined && value !== null) {
      if (typeof value !== 'string' || !/^[a-z][a-z0-9_]{0,62}$/.test(value)) throw new Error('invalid report field');
      safe[key] = value;
    }
  }
  if (result.origin_conflicts != null) {
    if (!Array.isArray(result.origin_conflicts) || result.origin_conflicts.some((name) => typeof name !== 'string' || !/^[a-z][a-z0-9_]{0,62}$/.test(name))) throw new Error('invalid report field');
    safe.origin_conflicts = result.origin_conflicts;
  }
  for (const [key, pattern] of Object.entries(hashPatterns)) {
    if (typeof result[key] === 'string' && pattern.test(result[key])) safe[key] = result[key];
  }
  return safe;
}

function xml(value) {
  return String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&apos;');
}

function writePrivateLog(directory, name, content) {
  if (!['odoo.log', 'postgres.log', 'tests.log', 'selenium.log', 'playwright.log'].includes(name) || typeof content !== 'string' || Buffer.byteLength(content) > 4 * 1024 * 1024) {
    throw new Error('invalid log content');
  }
  fs.writeFileSync(path.join(directory, name), content, { flag: 'wx', mode: 0o600 });
}

export function writeReports(directory, result, logs = null) {
  const safe = safeSummary(result);
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  const output = path.join(directory, safe.run_id);
  fs.mkdirSync(output, { recursive: false, mode: 0o700 });
  fs.writeFileSync(path.join(output, 'summary.json'), `${JSON.stringify(safe, null, 2)}\n`, { mode: 0o600 });
  let junit = '<?xml version="1.0" encoding="utf-8"?>\n<testsuite name="odoo-session-synthetic" tests="1" failures="0" errors="0"';
  if (result.result !== 'PASS' || ![null, undefined, 'PASS'].includes(result.cleanup)) {
    junit += ' errors="1"><testcase name="session-result"><error message="';
    junit += xml(result.result + (result.cleanup == null ? '' : `; cleanup=${result.cleanup}`));
    junit += '"/></testcase></testsuite>\n';
  } else {
    junit += '><testcase name="session-result"/></testsuite>\n';
  }
  fs.writeFileSync(path.join(output, 'junit.xml'), junit, { mode: 0o600 });
  for (const name of ['odoo.log', 'postgres.log']) {
    if (logs?.[name] !== undefined) writePrivateLog(output, name, logs[name]);
    else fs.writeFileSync(path.join(output, name), 'Unavailable: log capture was disabled or no log was collected.\n', { mode: 0o600 });
  }
  if (logs) for (const name of ['tests.log', 'selenium.log', 'playwright.log']) if (logs[name] !== undefined) writePrivateLog(output, name, logs[name]);
  const diagnostics = {
    classification: safe.result, phase: safe.phase, diagnostic: safe.diagnostic,
    provisional_evidence: safe.provisional_evidence, observed_test_status: safe.observed_test_status,
    observed_test_count: safe.observed_test_count, observed_failure_count: safe.observed_failure_count,
    observed_error_count: safe.observed_error_count, cleanup: safe.cleanup,
    log_read_error: safe.log_read_error, runner_location: safe.runner_location,
    error_context: safe.error_context, fingerprint: null, retry_history: null, raw_logs: logs ? 'captured' : 'withheld',
  };
  fs.writeFileSync(path.join(output, 'diagnostics.json'), `${JSON.stringify(diagnostics, null, 2)}\n`, { mode: 0o600 });
  const environmentKeys = ['run_id', 'module', 'mode', 'database', 'odoo_version', 'postgres_version', 'trusted_addons',
    'project', 'git_branch', 'git_commit', 'odoo_image_id', 'postgres_image_id', 'selenium_image_id',
    'playwright_image_id', 'addon_archive_id', 'baseline_archive_id', 'baseline_git_commit',
    'start_timestamp', 'finish_timestamp', 'duration_seconds'];
  fs.writeFileSync(path.join(output, 'environment.json'), `${JSON.stringify(Object.fromEntries(environmentKeys.map((key) => [key, safe[key] ?? null])), null, 2)}\n`, { mode: 0o600 });
  let observed = '';
  if (safe.observed_test_count !== undefined) {
    const errorWord = safe.observed_error_count === 1 ? 'error' : 'errors';
    const source = safe.mode === 'acceptance' ? 'Playwright reporter' : 'Odoo log';
    observed += `\n\nObserved from ${source} (not independently verified): ${safe.observed_test_count} tests, ${safe.observed_failure_count} failed, ${safe.observed_error_count} ${errorWord}.`;
  }
  if (safe.observed_coverage_percent !== undefined) observed += `\n\nObserved coverage from trusted logs (not independently verified): ${safe.observed_coverage_percent}% of ${safe.observed_coverage_statements} statements, ${safe.observed_coverage_missing} missed.`;
  if (safe.log_read_error) observed += `\n\nLog read error (${safe.log_read_error.log_file}): ${safe.log_read_error.message}`;
  if (safe.runner_location) observed += `\n\nRunner location: ${safe.runner_location.file}:${safe.runner_location.line}`;
  if (safe.error_context) {
    const context = safe.error_context;
    observed += `\n\n${context.error_marker_found ? 'First error' : 'Log output (no error marker found)'}: ${context.log_file}:${context.log_start_line}`;
    if (context.log_incomplete) observed += '\n\nThe log is incomplete because reading failed.';
    if (context.source_file) observed += `\n\nSource location: ${context.source_file}:${context.source_line}`;
    if (context.detail) observed += `\n\nError detail (${context.log_file}:${context.detail_line}):\n\n    ${context.detail}`;
    observed += `\n\nCaptured log excerpt starting at line ${context.excerpt_start_line}:\n\n${context.lines.map((line) => `    ${line}`).join('\n')}`;
  }
  const raw = logs ? 'Raw logs saved with owner-only permissions.' : 'Raw logs withheld.';
  fs.writeFileSync(path.join(output, 'report.md'), `# Test session\n\nResult: ${safe.result}${observed}\n\nCleanup: ${safe.cleanup ?? 'not checked'}\n\nJUnit contains one synthetic session case, not native test cases.\n\n${raw} Fingerprint and retry history unavailable.\n`, { mode: 0o600 });
  return output;
}
