import json
import pathlib
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.reporter import write_reports


class ReporterTests(unittest.TestCase):
    def test_validated_coverage_observations_are_reported(self):
        result = {'run_id': 'coverage', 'result': 'COVERAGE_BELOW_THRESHOLD',
                  'observed_coverage_statements': 100, 'observed_coverage_missing': 20,
                  'observed_coverage_percent': 80.0, 'observed_python_version': '3.9.2'}
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, result)
            self.assertEqual(json.loads((path / 'summary.json').read_text())['observed_coverage_percent'], 80.0)
            self.assertIn('not independently verified', (path / 'report.md').read_text())
        for update in ({'observed_coverage_percent': float('nan')},
                       {'observed_coverage_missing': 101}, {'observed_python_version': 'test-only-secret'}):
            with self.subTest(update=update), tempfile.TemporaryDirectory() as temp, self.assertRaises(ValueError):
                write_reports(temp, {**result, **update})

    def test_reports_withhold_untrusted_values_and_identify_synthetic_junit(self):
        result = {'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'cleanup': 'PASS',
                  'native_test_count': None, 'phase': 'target',
                  'observed_test_count': 76, 'observed_failure_count': 9,
                  'observed_error_count': 1, 'observed_test_status': 'FAILURES_OBSERVED',
                  'provisional_evidence': 'OBSERVED_SUCCESS_NOT_VERIFIED', 'diagnostic': 'IMAGE_BUILD_FAILED',
                  'raw_log': 'test-only-password', 'token': 'test-only-token'}
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, result)
            artifacts = ''.join(p.read_text() for p in path.iterdir())
            self.assertNotIn('test-only-password', artifacts)
            self.assertNotIn('test-only-token', artifacts)
            summary = json.loads((path / 'summary.json').read_text())
            self.assertIsNone(summary['native_test_count'])
            self.assertEqual(summary['provisional_evidence'], 'OBSERVED_SUCCESS_NOT_VERIFIED')
            self.assertEqual(summary['observed_test_count'], 76)
            self.assertEqual(summary['observed_failure_count'], 9)
            self.assertEqual(summary['observed_error_count'], 1)
            env = json.loads((path / 'environment.json').read_text())
            self.assertIsNone(env['git_commit'])
            diagnosis = json.loads((path / 'diagnostics.json').read_text())
            self.assertEqual(diagnosis['phase'], 'target')
            self.assertEqual(diagnosis['diagnostic'], 'IMAGE_BUILD_FAILED')
            self.assertEqual(diagnosis['observed_test_status'], 'FAILURES_OBSERVED')
            self.assertIsNone(diagnosis['fingerprint'])
            suite = ET.parse(path / 'junit.xml').getroot()
            self.assertIn('synthetic', suite.attrib['name'])
            self.assertEqual(suite.attrib['tests'], '1')

    def test_manual_acceptance_session_is_reported_as_skipped(self):
        result = {'run_id': 'manual-session', 'result': 'MANUAL_SESSION', 'cleanup': 'PASS',
                  'phase': 'target_evaluated', 'mode': 'acceptance',
                  'provisional_evidence': 'MANUAL_SESSION', 'temporary_password': 'secret'}
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, result)
            suite = ET.parse(path / 'junit.xml').getroot()
            self.assertEqual(suite.attrib['skipped'], '1')
            self.assertEqual(suite.attrib['errors'], '0')
            self.assertEqual(len(suite.findall('./testcase/skipped')), 1)
            self.assertNotIn('secret', ''.join(item.read_text() for item in path.iterdir()))

    def test_capture_logs_writes_private_raw_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, {'run_id': 'logs', 'result': 'UNKNOWN_ERROR'},
                                 logs={'odoo.log': '76 tests: 9 failed, 1 error'})
            log = path / 'odoo.log'
            self.assertEqual(log.read_text(), '76 tests: 9 failed, 1 error')
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_valid_provenance_is_preserved_invalid_values_withheld(self):
        commit = 'a' * 40
        image = 'sha256:' + 'b' * 64
        result = {'run_id': 'provenance', 'result': 'UNKNOWN_ERROR',
                  'git_commit': commit, 'odoo_image_id': image,
                  'postgres_image_id': 'test-only-secret'}
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, result)
            env = json.loads((path / 'environment.json').read_text())
            self.assertEqual(env['git_commit'], commit)
            self.assertEqual(env['odoo_image_id'], image)
            self.assertIsNone(env['postgres_image_id'])
            self.assertNotIn('test-only-secret', ''.join(p.read_text() for p in path.iterdir()))

    def test_sensitive_values_in_known_fields_are_never_written(self):
        fields = ('database', 'result', 'cleanup', 'phase', 'diagnostic', 'provisional_evidence',
                  'native_test_count', 'trusted_addons', 'duration_seconds', 'module',
                  'mode', 'odoo_version', 'postgres_version', 'origin_conflicts')
        for field in fields:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temp:
                data = {'run_id': 'abc', 'result': 'UNKNOWN_ERROR', field: 'test-only-secret'}
                try:
                    path = write_reports(temp, data)
                except ValueError:
                    continue
                self.assertNotIn('test-only-secret', ''.join(p.read_text() for p in path.iterdir()))

    def test_rejects_run_id_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                write_reports(temp, {'run_id': '../escape', 'result': 'PASS'})

    def test_error_context_is_only_published_with_log_capture(self):
        from lib.log_diagnostics import error_context
        context = error_context('init\nERROR bad\none\ntwo\nthree\nfour\nfive\n', 'odoo.log')
        data = {'run_id': 'error', 'result': 'UNKNOWN_ERROR', 'capture_logs': True,
                'error_context': context, 'runner_location': {'file': 'lib/runner.py', 'line': 12}}
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, data, logs={'odoo.log': 'ERROR bad'})
            self.assertEqual(json.loads((path / 'summary.json').read_text())['error_context'], context)
            self.assertEqual(json.loads((path / 'diagnostics.json').read_text())['runner_location']['line'], 12)
            report = (path / 'report.md').read_text()
            self.assertIn('First error: odoo.log:2', report)
            self.assertIn('    ERROR bad\n    one\n    two\n    three\n    four', report)
        for change in ({'capture_logs': False}, {'capture_logs': None},
                       {'error_context': {**context, 'lines': ['bad\ninjected']}},
                       {'error_context': {**context, 'detail': 'bad\ninjected', 'detail_line': 2}},
                       {'runner_location': {'file': '../secret.py', 'line': 1}}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp, self.assertRaises(ValueError):
                write_reports(temp, {**data, **change})

    def test_log_read_error_is_reported_without_raw_exception(self):
        from lib.log_diagnostics import log_read_error
        detail = log_read_error(ValueError('truncated log frame'), 'tests.log')
        data = {'run_id': 'read-error', 'result': 'UNKNOWN_ERROR', 'diagnostic': 'LOG_READ_FAILED',
                'log_read_error': detail, 'raw_exception': 'test-only-secret'}
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, data)
            report = (path / 'report.md').read_text()
            self.assertIn('incomplete log frame', report)
            self.assertNotIn('test-only-secret', ''.join(p.read_text() for p in path.iterdir()))
