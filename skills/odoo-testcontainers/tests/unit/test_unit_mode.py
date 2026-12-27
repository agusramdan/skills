import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from odoo_testcontainers.lib.unit import run_unit


class UnitModeTests(unittest.TestCase):
    def test_unit_runs_isolated_runner_with_built_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = root / 'demo'
            (module / 'tests' / 'unit').mkdir(parents=True)
            scripts = root / '.agents' / 'skills' / 'odoo-testcontainers' / 'unit' / 'scripts'
            scripts.mkdir(parents=True)
            (scripts / 'run_tests.py').write_text('pass\n')
            dockerfile = root / 'Dockerfile'
            dockerfile.write_text('FROM example\n')
            image = 'sha256:' + 'a' * 64
            wrapped = Mock()
            wrapped.attrs = {'Image': image}
            wrapped.put_archive.return_value = True
            wrapped.wait.return_value = {'StatusCode': 0}
            client = Mock()
            client.images.build.return_value = (SimpleNamespace(id=image), [])
            client.images.get.return_value.id = image
            client.containers.create.return_value = wrapped
            container = Mock()
            container.get_docker_client.return_value.client = client
            container.get_wrapped_container.return_value = wrapped
            args = SimpleNamespace(repo=directory, dry_run=False, timeout=30,
                                   trust_addons=True, report_dir=None, odoo_version='13', postgres_version='10')
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', return_value='1 passed'), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            self.assertEqual(json.loads(output.getvalue())['provisional_evidence'], 'OBSERVED_SUCCESS_NOT_VERIFIED')
            self.assertEqual(client.containers.create.call_args.kwargs['network_mode'], 'none')
            self.assertEqual(client.containers.create.call_args.kwargs['mem_limit'], '512m')
            self.assertEqual(wrapped.put_archive.call_count, 2)
            self.assertEqual(client.images.build.call_args.kwargs['path'], directory)
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', return_value='1 passed'), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_unit(args, module, b'archive', None), 1)
            self.assertEqual(client.images.build.call_args.kwargs['path'], directory)
            self.assertEqual(client.images.build.call_args.kwargs['dockerfile'],
                             '.agents/skills/odoo-testcontainers/dockerfiles/13/Dockerfile')

            cases = [
                (86, 'wrong runtime', 'UNKNOWN_ERROR', 'INVALID_RUNTIME'),
                (87, 'pytest missing', 'UNKNOWN_ERROR', 'DEPENDENCY_MISSING'),
                (88, 'coverage missing', 'UNKNOWN_ERROR', 'DEPENDENCY_MISSING'),
                (1, 'runner raised before pytest', 'UNKNOWN_ERROR', None),
                (1, '========== 2 failed, 1 passed in 0.10s ==========',
                 'TEST_ASSERTION_FAILED', None),
                (1, '4 failed, 202 passed, 1 warning in 0.60s',
                 'TEST_ASSERTION_FAILED', None),
                (2, '________ ERROR collecting test_example.py ________',
                 'UNKNOWN_ERROR', 'TEST_COLLECTION_FAILED'),
                (5, 'no tests ran', 'NO_TESTS_EXECUTED', None),
            ]
            for code, log, result, diagnostic in cases:
                with self.subTest(exit_code=code, log=log):
                    wrapped.wait.return_value = {'StatusCode': code}
                    with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                         patch('testcontainers.core.container.Reaper.get_instance'), \
                         patch('odoo_testcontainers.lib.unit.bounded_log', return_value=log), \
                         patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                         contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
                    summary = json.loads(output.getvalue())
                    self.assertEqual(summary['result'], result)
                    self.assertEqual(summary.get('diagnostic'), diagnostic)
                    if diagnostic in ('INVALID_RUNTIME', 'DEPENDENCY_MISSING'):
                        self.assertEqual(summary['phase'], 'target')

            wrapped.wait.return_value = {'StatusCode': 86}
            args.trust_addons = False
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', return_value=''), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            self.assertNotIn('diagnostic', json.loads(output.getvalue()))

            args.trust_addons = True
            args.odoo_version = '16'
            args.python_version = '3.9.2'
            args.pythonpath = '/mnt/extra-addons/demo/tests/unit'
            args.base_image = 'odoo@sha256:' + 'c' * 64
            args.coverage = True
            args.coverage_min = 85.0
            args.build_context = str(root / 'context')
            Path(args.build_context).mkdir()
            wrapped.wait.return_value = {'StatusCode': 0}
            coverage_log = 'ODOO_UNIT_PYTHON_VERSION=3.9.2\n2 passed in 0.03s\nTOTAL 100 20 80%\n'
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', return_value=coverage_log), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            summary = json.loads(output.getvalue())
            self.assertEqual(summary['result'], 'UNKNOWN_ERROR')
            self.assertEqual(summary['provisional_evidence'], 'OBSERVED_SUCCESS_NOT_VERIFIED')
            self.assertEqual(summary['observed_python_version'], '3.9.2')
            self.assertEqual(summary['observed_coverage_percent'], 80.0)
            self.assertEqual(summary['observed_coverage_statements'], 100)
            self.assertEqual(summary['observed_coverage_missing'], 20)
            built = client.images.build.call_args.kwargs
            self.assertEqual(built['path'], args.build_context)
            self.assertEqual(built['dockerfile'], str(dockerfile))
            self.assertEqual(built['buildargs']['ODOO_BASE_IMAGE'], args.base_image)
            self.assertEqual(built['buildargs']['ODOO_VERSION'], '16')
            self.assertEqual(built['container_limits']['memory'], 512 * 1024 ** 2)
            command = client.containers.create.call_args.kwargs['command']
            self.assertEqual(command[-7:], ['/mnt/extra-addons/demo', '16', '3.9.2', args.pythonpath,
                                            '--coverage', '--coverage-min', '85.0'])

            wrapped.wait.return_value = {'StatusCode': 1}
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', return_value=coverage_log + 'ODOO_UNIT_COVERAGE_BELOW_THRESHOLD\n'), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            self.assertEqual(json.loads(output.getvalue())['result'], 'COVERAGE_BELOW_THRESHOLD')

            args.trust_addons = False
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', return_value=coverage_log), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            self.assertNotIn('observed_coverage_percent', json.loads(output.getvalue()))

            for raised, result, reason in ((ValueError('truncated log frame'), 'UNKNOWN_ERROR', 'TRUNCATED_FRAME'),
                                           (TimeoutError('test-only-secret'), 'TIMEOUT', 'TIMEOUT')):
                with self.subTest(read_error=reason), \
                     patch('testcontainers.core.container.DockerContainer', return_value=container), \
                     patch('testcontainers.core.container.Reaper.get_instance'), \
                     patch('odoo_testcontainers.lib.unit.bounded_log', side_effect=raised), \
                     patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                     contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
                summary = json.loads(output.getvalue())
                self.assertEqual(summary['result'], result)
                self.assertEqual(summary['diagnostic'], 'LOG_READ_FAILED')
                self.assertEqual(summary['log_read_error']['reason'], reason)
                self.assertEqual(summary['runner_location']['file'], 'lib/unit.py')
                self.assertNotIn('test-only-secret', output.getvalue())

            failure_log = ('setup\n====== FAILURES ======\n________ test_fail ________\n'
                           'def test_fail():\n    assert False\nE   assert False\n'
                           '/mnt/extra-addons/demo/tests/unit/test_item.py:7: AssertionError\n')
            for capture, code, expected_context in ((True, 1, True), (False, 1, False), (True, 0, False)):
                args.capture_logs = capture
                wrapped.wait.return_value = {'StatusCode': code}
                with self.subTest(capture=capture, code=code), \
                     patch('testcontainers.core.container.DockerContainer', return_value=container), \
                     patch('testcontainers.core.container.Reaper.get_instance'), \
                     patch('odoo_testcontainers.lib.unit.bounded_log', return_value=failure_log), \
                     patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                     contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
                summary = json.loads(output.getvalue())
                self.assertEqual('error_context' in summary, expected_context)
                if expected_context:
                    self.assertEqual(len(summary['error_context']['lines']), 5)
                    self.assertEqual(summary['error_context']['source_line'], 7)
                    self.assertEqual(summary['error_context']['log_start_line'], 2)

            args.capture_logs = True
            truncated = ValueError('truncated log frame')
            truncated._odoo_partial_log = failure_log
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.unit.bounded_log', side_effect=truncated), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            summary = json.loads(output.getvalue())
            self.assertEqual(summary['diagnostic'], 'LOG_READ_FAILED')
            self.assertTrue(summary['error_context']['log_incomplete'])
            self.assertEqual(len(summary['error_context']['lines']), 5)

            client.images.build.side_effect = RuntimeError('test-only-secret')
            with patch('testcontainers.core.container.DockerContainer', return_value=container), \
                 patch('odoo_testcontainers.lib.unit.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_unit(args, module, b'archive', dockerfile), 1)
            self.assertEqual(json.loads(output.getvalue())['diagnostic'], 'IMAGE_BUILD_FAILED')
            self.assertNotIn('test-only-secret', output.getvalue())

    def test_missing_unit_directory_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(run_unit(SimpleNamespace(), Path(directory), b'', None), 2)
            self.assertEqual(json.loads(output.getvalue())['reason'], 'UNIT_TESTS_MISSING')
