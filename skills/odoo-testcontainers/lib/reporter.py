"""Write bounded runner reports with opt-in, owner-only raw logs."""
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from .log_diagnostics import EXCERPT_LINES, LOG_FILES, LOG_READ_MESSAGES, MAX_LINE_CHARS, MAX_PATH_CHARS
from .versions import ODOO_VERSIONS, POSTGRES_VERSIONS


def safe_summary(result):
    run_id = result['run_id']
    if not isinstance(run_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', run_id):
        raise ValueError('invalid run ID')
    # ponytail: only known runner fields are safe to publish; add validated fields
    # when their provenance and secrecy are established.
    enums = {
        'result': ('PASS', 'UNKNOWN_ERROR', 'NO_TESTS_EXECUTED', 'TEST_ASSERTION_FAILED', 'COVERAGE_BELOW_THRESHOLD', 'MODULE_INSTALL_FAILED', 'MODULE_UPGRADE_FAILED', 'ADDON_ORIGIN_CONFLICT', 'TIMEOUT', 'MANUAL_SESSION'),
        'cleanup': ('PASS', 'CLEANUP_FAILED', 'NOT_VERIFIED'),
        'phase': ('provisioning', 'baseline', 'target', 'target_evaluated'),
        'diagnostic': ('IMAGE_BUILD_FAILED', 'IMAGE_RESOLUTION_FAILED', 'CONTAINER_OPERATION_FAILED', 'NETWORK_SETUP_FAILED',
                       'DATABASE_READINESS_FAILED', 'BROWSER_READINESS_FAILED', 'BASELINE_SETUP_FAILED',
                       'RESULT_EVALUATION_FAILED', 'INVALID_RUNTIME', 'DEPENDENCY_MISSING',
                       'TEST_COLLECTION_FAILED', 'LOG_READ_FAILED', 'DATABASE_CREATE_FAILED',
                       'MODULE_INSTALL_FAILED', 'FIXTURE_SETUP_FAILED', 'ODOO_START_FAILED',
                       'PLAYWRIGHT_RUN_FAILED', 'ARTIFACT_CAPTURE_FAILED', 'DATABASE_DROP_FAILED'),
        'provisional_evidence': ('NOT_VERIFIED', 'OBSERVED_SUCCESS_NOT_VERIFIED', 'UNKNOWN_ERROR', 'NO_TESTS_EXECUTED', 'TEST_ASSERTION_FAILED', 'COVERAGE_BELOW_THRESHOLD', 'MODULE_INSTALL_FAILED', 'MODULE_UPGRADE_FAILED', 'MANUAL_SESSION'),
        'observed_test_status': ('FAILURES_OBSERVED', 'SUCCESS_OBSERVED'),
        'mode': ('install', 'integration', 'upgrade', 'browser', 'unit', 'acceptance'), 'odoo_version': ODOO_VERSIONS, 'postgres_version': POSTGRES_VERSIONS,
    }
    safe: dict = {'run_id': run_id}
    for key, allowed in enums.items():
        value = result.get(key)
        if value is not None:
            if not isinstance(value, str) or value not in allowed:
                raise ValueError('invalid report field')
            safe[key] = value
    if 'result' not in safe:
        raise ValueError('invalid report field')
    for key in ('native_test_count', 'observed_test_count', 'observed_failure_count',
                'observed_error_count', 'duration_seconds', 'trusted_addons', 'capture_logs'):
        if key not in result:
            continue
        value = result[key]
        valid = (value is None or (type(value) is bool if key in ('trusted_addons', 'capture_logs') else
                 type(value) is int and 0 <= value <= 1000000000 if key in (
                     'native_test_count', 'observed_test_count', 'observed_failure_count',
                     'observed_error_count') else
                 type(value) in (int, float) and 0 <= value <= 1000000000))
        if not valid:
            raise ValueError('invalid report field')
        safe[key] = value
    if 'observed_exit_code' in result:
        value = result['observed_exit_code']
        if type(value) is not int or not 0 <= value <= 255:
            raise ValueError('invalid report field')
        safe['observed_exit_code'] = value
    coverage_keys = {'observed_coverage_statements', 'observed_coverage_missing', 'observed_coverage_percent'}
    if coverage_keys & result.keys() and not coverage_keys <= result.keys():
        raise ValueError('invalid report field')
    for key in ('observed_coverage_statements', 'observed_coverage_missing'):
        if key in result:
            value = result[key]
            if type(value) is not int or not 0 <= value <= 1000000000:
                raise ValueError('invalid report field')
            safe[key] = value
    if 'observed_coverage_percent' in result:
        value = result['observed_coverage_percent']
        if type(value) not in (int, float) or not 0 <= value <= 100:
            raise ValueError('invalid report field')
        safe['observed_coverage_percent'] = value
        if safe['observed_coverage_missing'] > safe['observed_coverage_statements']:
            raise ValueError('invalid report field')
    if 'observed_python_version' in result:
        value = result['observed_python_version']
        if not isinstance(value, str) or not re.fullmatch(r'\d{1,3}\.\d{1,3}\.\d{1,3}', value):
            raise ValueError('invalid report field')
        safe['observed_python_version'] = value
    if result.get('runner_location') is not None:
        location = result['runner_location']
        if (not isinstance(location, dict) or set(location) != {'file', 'line'} or
                not isinstance(location['file'], str) or not location['file'].endswith('.py') or
                len(location['file']) > MAX_PATH_CHARS or not location['file'].isprintable() or
                any(part in ('', '.', '..') for part in location['file'].split('/')) or
                type(location['line']) is not int or not 1 <= location['line'] <= 1000000000):
            raise ValueError('invalid report field')
        safe['runner_location'] = location
    if result.get('log_read_error') is not None:
        error = result['log_read_error']
        if (not isinstance(error, dict) or set(error) != {'log_file', 'reason', 'message'} or
                error.get('log_file') not in LOG_FILES or error.get('reason') not in LOG_READ_MESSAGES or
                error.get('message') != LOG_READ_MESSAGES[error['reason']]):
            raise ValueError('invalid report field')
        safe['log_read_error'] = error
    if result.get('error_context') is not None:
        context = result['error_context']
        required = {'log_file', 'error_marker_found', 'log_start_line', 'excerpt_start_line', 'lines'}
        optional = {'source_file', 'source_line', 'log_incomplete', 'detail', 'detail_line'}
        if (result.get('capture_logs') is not True or not isinstance(context, dict) or
                not required <= context.keys() or set(context) - required - optional or
                context['log_file'] not in LOG_FILES or
                type(context['error_marker_found']) is not bool or
                any(type(context[key]) is not int or not 1 <= context[key] <= 1000000000
                    for key in ('log_start_line', 'excerpt_start_line')) or
                not isinstance(context['lines'], list) or not 1 <= len(context['lines']) <= EXCERPT_LINES or
                any(not isinstance(line, str) or len(line) > MAX_LINE_CHARS or
                    any(not ch.isprintable() and ch != '\t' for ch in line) for line in context['lines']) or
                (('source_file' in context) != ('source_line' in context)) or
                (('detail' in context) != ('detail_line' in context))):
            raise ValueError('invalid report field')
        if 'log_incomplete' in context and type(context['log_incomplete']) is not bool:
            raise ValueError('invalid report field')
        if 'source_file' in context and (not isinstance(context['source_file'], str) or
                not context['source_file'].isprintable() or len(context['source_file']) > MAX_PATH_CHARS or
                type(context['source_line']) is not int or not 1 <= context['source_line'] <= 1000000000):
            raise ValueError('invalid report field')
        if 'detail' in context and (not isinstance(context['detail'], str) or
                len(context['detail']) > MAX_LINE_CHARS or
                any(not ch.isprintable() and ch != '\t' for ch in context['detail']) or
                type(context['detail_line']) is not int or not 1 <= context['detail_line'] <= 1000000000):
            raise ValueError('invalid report field')
        safe['error_context'] = context
    # ponytail: arbitrary identifiers may themselves be secrets; withhold until provenance is verified.
    for key in ('database', 'module', 'origin_conflicts'):
        if key in result and result[key] is not None:
            value = result[key]
            if key == 'origin_conflicts':
                if not isinstance(value, list) or not all(isinstance(x, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,62}', x) for x in value):
                    raise ValueError('invalid report field')
            elif not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', value):
                raise ValueError('invalid report field')
    for key, pattern in (('git_commit', r'(?:[0-9a-f]{40}|[0-9a-f]{64})'),
                         ('baseline_git_commit', r'(?:[0-9a-f]{40}|[0-9a-f]{64})'),
                         ('odoo_image_id', r'sha256:[0-9a-f]{64}'),
                         ('postgres_image_id', r'sha256:[0-9a-f]{64}'),
                         ('selenium_image_id', r'sha256:[0-9a-f]{64}'),
                         ('playwright_image_id', r'sha256:[0-9a-f]{64}'),
                         ('addon_archive_id', r'sha256:[0-9a-f]{64}'),
                         ('baseline_archive_id', r'sha256:[0-9a-f]{64}')):
        value = result.get(key)
        if isinstance(value, str) and re.fullmatch(pattern, value):
            safe[key] = value
    return safe


def _write_private_log(directory, name, content):
    if name not in ('odoo.log', 'postgres.log', 'tests.log', 'selenium.log', 'playwright.log'):
        raise ValueError('invalid log name')
    if not isinstance(content, str) or len(content.encode('utf-8')) > 4 * 1024 * 1024:
        raise ValueError('invalid log content')
    fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(content.encode('utf-8'))


def write_reports(directory, result, logs=None):
    safe = safe_summary(result)
    run_id = safe['run_id']
    path = Path(directory) / run_id
    path.mkdir(parents=True, exist_ok=False, mode=0o700)
    (path / 'summary.json').write_text(json.dumps(safe, indent=2) + '\n', encoding='utf-8')
    suite = ET.Element('testsuite', name='odoo-session-synthetic', tests='1', failures='0', errors='0')
    case = ET.SubElement(suite, 'testcase', name='session-result')
    if result['result'] == 'MANUAL_SESSION' and result.get('cleanup') in (None, 'PASS'):
        suite.set('skipped', '1')
        ET.SubElement(case, 'skipped', message='Manual acceptance session; testcase outcome recorded by human.')
    elif result['result'] != 'PASS' or result.get('cleanup') not in (None, 'PASS'):
        suite.set('errors', '1')
        message = result['result']
        if result.get('cleanup') is not None:
            message += '; cleanup=' + result['cleanup']
        ET.SubElement(case, 'error', message=message)
    ET.ElementTree(suite).write(path / 'junit.xml', encoding='utf-8', xml_declaration=True)
    for name in ('odoo.log', 'postgres.log'):
        if logs and name in logs:
            _write_private_log(path, name, logs[name])
        else:
            (path / name).write_text('Unavailable: log capture was disabled or no log was collected.\n', encoding='utf-8')
    if logs:
        for name in ('tests.log', 'selenium.log', 'playwright.log'):
            if name in logs:
                _write_private_log(path, name, logs[name])
    diagnostics = {'classification': safe['result'], 'phase': safe.get('phase'),
                   'diagnostic': safe.get('diagnostic'),
                   'provisional_evidence': safe.get('provisional_evidence'),
                   'observed_test_status': safe.get('observed_test_status'),
                   'observed_test_count': safe.get('observed_test_count'),
                   'observed_failure_count': safe.get('observed_failure_count'),
                   'observed_error_count': safe.get('observed_error_count'),
                   'cleanup': safe.get('cleanup'), 'log_read_error': safe.get('log_read_error'),
                   'runner_location': safe.get('runner_location'), 'error_context': safe.get('error_context'),
                   'fingerprint': None,
                   'retry_history': None, 'raw_logs': 'captured' if logs else 'withheld'}
    (path / 'diagnostics.json').write_text(json.dumps(diagnostics, indent=2) + '\n', encoding='utf-8')
    keys = ('run_id', 'module', 'mode', 'database', 'odoo_version', 'postgres_version',
            'trusted_addons', 'project', 'git_branch', 'git_commit', 'odoo_image_id',
            'postgres_image_id', 'selenium_image_id', 'playwright_image_id', 'addon_archive_id', 'baseline_archive_id', 'baseline_git_commit', 'start_timestamp', 'finish_timestamp', 'duration_seconds')
    (path / 'environment.json').write_text(json.dumps({k: safe.get(k) for k in keys}, indent=2) + '\n', encoding='utf-8')
    raw_logs = 'Raw logs saved with owner-only permissions.' if logs else 'Raw logs withheld.'
    observed = ''
    if 'observed_test_count' in safe:
        error_word = 'error' if safe['observed_error_count'] == 1 else 'errors'
        source_name = 'Playwright reporter' if safe.get('mode') == 'acceptance' else 'Odoo log'
        observed = ('\n\nObserved from %s (not independently verified): %s tests, %s failed, %s %s.'
                    % (source_name, safe['observed_test_count'], safe['observed_failure_count'],
                       safe['observed_error_count'], error_word))
    if 'observed_coverage_percent' in safe:
        observed += ('\n\nObserved coverage from trusted logs (not independently verified): %s%% '
                     'of %s statements, %s missed.' % (safe['observed_coverage_percent'],
                      safe['observed_coverage_statements'], safe['observed_coverage_missing']))
    if safe.get('log_read_error'):
        detail = safe['log_read_error']
        observed += '\n\nLog read error (%s): %s' % (detail['log_file'], detail['message'])
    if safe.get('runner_location'):
        location = safe['runner_location']
        observed += '\n\nRunner location: %s:%s' % (location['file'], location['line'])
    if safe.get('error_context'):
        context = safe['error_context']
        label = 'First error' if context['error_marker_found'] else 'Log output (no error marker found)'
        observed += '\n\n%s: %s:%s' % (label, context['log_file'], context['log_start_line'])
        if context.get('log_incomplete'):
            observed += '\n\nThe log is incomplete because reading failed.'
        if 'source_file' in context:
            observed += '\n\nSource location: %s:%s' % (context['source_file'], context['source_line'])
        if 'detail' in context:
            observed += '\n\nError detail (%s:%s):\n\n    %s' % (
                context['log_file'], context['detail_line'], context['detail'])
        observed += '\n\nCaptured log excerpt starting at line %s:\n\n%s' % (
            context['excerpt_start_line'], '\n'.join('    ' + line for line in context['lines']))
    (path / 'report.md').write_text('# Test session\n\nResult: %s%s\n\nCleanup: %s\n\nJUnit contains one synthetic session case, not native test cases.\n\n%s Fingerprint and retry history unavailable.\n' % (result['result'], observed, result.get('cleanup', 'not checked'), raw_logs), encoding='utf-8')
    return path
