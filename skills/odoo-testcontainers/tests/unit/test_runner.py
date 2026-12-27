import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class RunnerTests(unittest.TestCase):
    def test_observed_test_summary_captures_aggregate_counts(self):
        from lib.runner import observed_test_summary

        log = ('2026-12-17 18:42:17,247 1 ERROR db odoo.tests.result: '
               "9 failed, 1 error(s) of 76 tests when loading database 'test_db'\n")
        self.assertEqual(observed_test_summary(log), {
            'observed_test_count': 76,
            'observed_failure_count': 9,
            'observed_error_count': 1,
            'observed_test_status': 'FAILURES_OBSERVED',
        })
        self.assertEqual(observed_test_summary(
            'odoo.tests.result: 0 failed, 0 error(s) of 12 tests'), {
                'observed_test_count': 12,
                'observed_failure_count': 0,
                'observed_error_count': 0,
                'observed_test_status': 'SUCCESS_OBSERVED',
            })
        self.assertIsNone(observed_test_summary('test run ended before summary'))

    def test_integration_mode_is_supported(self):
        from lib.runner import odoo_command
        from lib.reporter import safe_summary
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/run_test.py'), '--help'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn('{install,integration,upgrade,browser,unit}', result.stdout)
        command = odoo_command('test_odoo13_demo_123', 'demo', 'integration')
        self.assertIn('--init=demo', command)
        self.assertIn('--test-enable', command)
        self.assertIn('--test-tags=/demo', command)
        self.assertEqual(safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'mode': 'integration'})['mode'], 'integration')

    def test_nonzero_exit_cannot_report_observed_success(self):
        from lib.runner import target_evidence
        log = ('odoo.modules.loading: Modules loaded.\n'
               'odoo.modules.module: odoo.addons.demo.tests.test_demo running tests.\n'
               'odoo.modules.module: Ran 1 test in 0.01s\n'
               'odoo.service.server: All post-tested in 0.01s')
        result, evidence, count = target_evidence(1, log, 'integration', 'installed', 'demo', True, log_complete=True)
        self.assertNotEqual(evidence, 'OBSERVED_SUCCESS_NOT_VERIFIED')
        self.assertNotEqual(result, 'PASS')

    def test_trusted_assertion_is_not_install_failure(self):
        from lib.runner import target_evidence
        log = 'odoo.modules.module: Module demo: 1 failures, 0 errors'
        self.assertEqual(target_evidence(1, log, 'integration', 'installed', 'demo', True)[0], 'UNKNOWN_ERROR')
        self.assertEqual(target_evidence(1, log, 'integration', 'installed', 'demo', True, log_complete=True)[0], 'TEST_ASSERTION_FAILED')
        self.assertNotEqual(target_evidence(1, log, 'integration', 'installed', 'demo', False)[0], 'TEST_ASSERTION_FAILED')
        self.assertNotEqual(target_evidence(0, 'odoo.modules.loading: Modules loaded.', 'install', 'installed', 'demo', True)[0], 'PASS')


    def test_http_error_does_not_read_body(self):
        import requests
        from types import SimpleNamespace
        from lib.runner import bounded_log
        response = requests.Response()
        response.status_code = 500
        response.url = 'http://example.invalid/'
        class Raw:
            closed = False
            def read(self, *args, **kwargs):
                raise AssertionError('error body was read')
            def close(self):
                self.closed = True
        response.raw = Raw()
        api = SimpleNamespace(_url=lambda *a: 'url', _get=lambda *a, **kw: response)
        from docker.api.client import APIClient
        api._raise_for_status = APIClient._raise_for_status.__get__(api)
        container = SimpleNamespace(id='id', client=SimpleNamespace(api=api))
        with self.assertRaises(requests.HTTPError):
            bounded_log(container)
        self.assertTrue(response.raw.closed)

    def test_stream_read_timeout_is_normalized_and_closed(self):
        from types import SimpleNamespace
        from urllib3.exceptions import ReadTimeoutError
        from lib.runner import bounded_log
        class Response:
            closed = False
            def raise_for_status(self):
                pass
            def close(self):
                self.closed = True
        response = Response()
        def read(*args, **kwargs):
            raise ReadTimeoutError(None, None, 'timed out')
        response.raw = SimpleNamespace(read=read)
        api = SimpleNamespace(_url=lambda *a: 'url', _get=lambda *a, **kw: response)
        container = SimpleNamespace(id='id', attrs={'Config': {'Tty': True}}, client=SimpleNamespace(api=api))
        with self.assertRaises(TimeoutError):
            bounded_log(container)
        self.assertTrue(response.closed)

    def test_frame_header_checked_before_payload_read(self):
        import io
        import struct
        from types import SimpleNamespace
        from lib.runner import bounded_log
        class Response:
            def __init__(self):
                class Raw(io.BytesIO):
                    def read(self, size, decode_content=False):
                        return super().read(size)
                self.raw = Raw(struct.pack('>BxxxI', 1, 0xffffffff))
                self.closed = False
            def close(self):
                self.closed = True
            def raise_for_status(self):
                pass
        response = Response()
        api = SimpleNamespace(_url=lambda *a: 'url', _get=lambda *a, **kw: response)
        container = SimpleNamespace(id='id', attrs={'Config': {'Tty': False}}, client=SimpleNamespace(api=api))
        with self.assertRaises(ValueError):
            bounded_log(container, 32)
        self.assertEqual(response.raw.tell(), 8)
        self.assertTrue(response.closed)

    def test_chunked_http_response_decoded(self):
        import http.server
        import struct
        import threading
        import requests
        from types import SimpleNamespace
        from lib.runner import bounded_log
        frame = struct.pack('>BxxxI', 1, 6) + b'abcdef'
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Transfer-Encoding', 'chunked')
                self.end_headers()
                for chunk in (frame[:3], frame[3:9], frame[9:]):
                    self.wfile.write(('%x\r\n' % len(chunk)).encode() + chunk + b'\r\n')
                self.wfile.write(b'0\r\n\r\n')
            def log_message(self, *args):
                pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = 'http://127.0.0.1:%d/' % server.server_port
            api = SimpleNamespace(_url=lambda *a: url, _get=requests.get,
                                  _raise_for_status=lambda r: r.raise_for_status())
            container = SimpleNamespace(id='id', attrs={'Config': {'Tty': False}}, client=SimpleNamespace(api=api))
            self.assertEqual(bounded_log(container, 6), 'abcdef')
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_streamed_log_limits_and_truncation(self):
        import io
        import struct
        from types import SimpleNamespace
        from lib.runner import bounded_log
        class Raw(io.BytesIO):
            def read(self, size, decode_content=False):
                return super().read(min(size, 2))
        class Response:
            def __init__(self, content):
                self.raw = Raw(content)
                self.closed = False
            def close(self):
                self.closed = True
            def raise_for_status(self):
                pass
        def run(content, tty, limit):
            response = Response(content)
            api = SimpleNamespace(_url=lambda *a: 'url', _get=lambda *a, **kw: response,
                                  _raise_for_status=lambda r: None)
            container = SimpleNamespace(id='id', attrs={'Config': {'Tty': tty}}, client=SimpleNamespace(api=api))
            try:
                return bounded_log(container, limit)
            finally:
                self.assertTrue(response.closed)
        frame = struct.pack('>BxxxI', 1, 6) + b'abcdef'
        self.assertEqual(run(frame, False, 6), 'abcdef')
        self.assertEqual(run(b'abcdef', True, 6), 'abcdef')
        for content, tty, limit in [(frame, False, 5), (b'abcdef', True, 5),
                                    (frame[:-1], False, 6), (frame[:4], False, 6)]:
            with self.subTest(content=content, tty=tty), self.assertRaises(ValueError):
                run(content, tty, limit)

    def test_unsigned_logs_are_unknown_error(self):
        from lib.runner import evaluate
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s, 0 queries\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        failure = 'odoo.modules.module: Module demo: 1 failures, 0 errors\n'
        # Without log_complete, bounded logs never certify anything.
        self.assertEqual(evaluate(0, complete + run, 'integration', 'installed', 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(1, failure, 'integration', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run, 'integration', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')

    def test_truncated_frame_retains_prefix_only_when_opted_in(self):
        import io
        import struct
        from types import SimpleNamespace
        from lib.runner import bounded_log

        prefix = b'ERROR failed\none\ntwo\nthree\nfour\n'
        frame = struct.pack('>BxxxI', 1, len(prefix) + 3) + prefix
        class Raw(io.BytesIO):
            def read(self, size, decode_content=False):
                return super().read(size)
        class Response:
            def __init__(self):
                self.raw = Raw(frame)
                self.closed = False
            def raise_for_status(self): pass
            def close(self): self.closed = True
        for capture in (False, True):
            response = Response()
            api = SimpleNamespace(_url=lambda *a: 'url', _get=lambda *a, **kw: response)
            container = SimpleNamespace(id='id', attrs={'Config': {'Tty': False}}, client=SimpleNamespace(api=api))
            with self.subTest(capture=capture), self.assertRaises(ValueError) as raised:
                bounded_log(container, capture_partial=capture)
            self.assertEqual(str(raised.exception), 'truncated log frame')
            self.assertEqual(getattr(raised.exception, '_odoo_partial_log', None), prefix.decode() if capture else None)
            self.assertTrue(response.closed)

    def test_assertion_requires_signed_trusted_evidence(self):
        from lib.runner import evaluate
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s, 0 queries\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        failure = 'odoo.modules.module: Module demo: 1 failures, 0 errors\n'
        self.assertEqual(evaluate(1, failure, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')
        self.assertEqual(evaluate(0, failure, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')
        self.assertEqual(evaluate(1, complete + run, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'PASS')

    def test_cleanup_timeout_during_stop_and_close_attempts_next_resource(self):
        code = '''
import time
from types import SimpleNamespace
from lib.runner import cleanup_resources
class Slow:
    def stop(self):
        time.sleep(2)
class Close:
    def close(self):
        time.sleep(2)
class Next:
    def stop(self):
        print('next', flush=True)
slow = Slow()
slow._docker = SimpleNamespace(client=Close())
print(cleanup_resources([slow, Next()], None, [], timeout=1), flush=True)
'''
        result = subprocess.run([sys.executable, '-c', code], cwd=ROOT,
                                capture_output=True, text=True, timeout=4)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ['next', 'NOT_VERIFIED'])

    def test_cleanup_rejects_active_caller_timer_without_replacing_it(self):
        import signal
        from lib.runner import cleanup_resources
        previous = signal.getsignal(signal.SIGALRM)
        handler = lambda signum, frame: None
        try:
            signal.signal(signal.SIGALRM, handler)
            signal.setitimer(signal.ITIMER_REAL, 30, 2)
            with self.assertRaises(RuntimeError):
                cleanup_resources([], None, [])
            remaining, interval = signal.getitimer(signal.ITIMER_REAL)
            self.assertGreater(remaining, 25)
            self.assertEqual(interval, 2)
            self.assertIs(signal.getsignal(signal.SIGALRM), handler)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def test_cleanup_closes_client_when_stop_fails(self):
        from unittest.mock import Mock
        from testcontainers.core.container import DockerContainer
        from lib.runner import cleanup_resources
        resource = DockerContainer.__new__(DockerContainer)
        resource._docker = Mock()
        resource._container = Mock()
        resource._container.remove.side_effect = RuntimeError('remove failed')
        self.assertEqual(cleanup_resources([resource], None, []), 'CLEANUP_FAILED')
        resource._docker.client.close.assert_called_once()

    def test_cleanup_failure_takes_precedence_over_uncertainty(self):
        from unittest.mock import Mock
        from lib.runner import cleanup_resources
        network = Mock()
        network.remove.side_effect = RuntimeError('remove failed')
        self.assertEqual(cleanup_resources([], network, ['NOT_VERIFIED']), 'CLEANUP_FAILED')
        self.assertEqual(cleanup_resources([], None, ['NOT_VERIFIED']), 'NOT_VERIFIED')

    def test_cleanup_failure_takes_precedence_over_timeout(self):
        import time
        from unittest.mock import Mock
        from lib.runner import cleanup_resources
        resource = Mock()
        resource.stop.side_effect = RuntimeError('stop failed')
        network = Mock()
        network.remove.side_effect = lambda: time.sleep(3)
        self.assertEqual(cleanup_resources([resource], network, [], timeout=1), 'CLEANUP_FAILED')

    def test_cleanup_stops_uncreated_wrappers(self):
        from unittest.mock import Mock
        from lib.runner import cleanup_resources
        for name in ('postgres', 'odoo'):
            with self.subTest(wrapper=name):
                resource = Mock()
                resource._container = None
                self.assertEqual(cleanup_resources([resource], None, []), 'PASS')
                resource.stop.assert_called_once()

    def test_network_client_close_deadline_reports_unverified(self):
        import time
        from types import SimpleNamespace
        from lib.runner import cleanup_resources
        def close():
            time.sleep(3)
        candidate = SimpleNamespace(_docker=SimpleNamespace(client=SimpleNamespace(close=close)))
        start = time.monotonic()
        self.assertEqual(cleanup_resources([], None, [], timeout=1, network_candidate=candidate), 'NOT_VERIFIED')
        self.assertLess(time.monotonic() - start, 2.5)

    def test_cleanup_deadline_reports_unverified(self):
        import time
        from lib.runner import cleanup_resources
        class Resource:
            _container = True
            def stop(self):
                time.sleep(3)
        start = time.monotonic()
        self.assertEqual(cleanup_resources([Resource()], None, [], timeout=1), 'NOT_VERIFIED')
        self.assertLess(time.monotonic() - start, 2.5)

    def test_stdout_projection_withholds_identifiers(self):
        from lib.reporter import safe_summary
        result = {'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'module': 'test_only_secret', 'database': 'test_only_secret', 'origin_conflicts': ['test_only_secret']}
        self.assertNotIn('test_only_secret', json.dumps(safe_summary(result)))

    def test_creation_uncertainty_is_not_cleanup_success(self):
        from lib.runner import create_resource
        state = []
        def failed():
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            create_resource(state, failed)
        self.assertEqual(state, ['NOT_VERIFIED'])
        state.clear()
        self.assertEqual(create_resource(state, lambda: 'resource'), 'resource')
        self.assertEqual(state, ['NOT_VERIFIED'])

    def test_discovery_rejects_executable_manifest(self):
        from lib.runner import discover
        with tempfile.TemporaryDirectory() as temp:
            module = pathlib.Path(temp) / 'demo'
            module.mkdir()
            (module / '__manifest__.py').write_text("__import__('os').getcwd()")
            with self.assertRaises(ValueError):
                discover(pathlib.Path(temp), 'demo')

    def test_discovery_rejects_fifo_manifest(self):
        import os
        from lib.runner import discover
        with tempfile.TemporaryDirectory() as temp:
            module = pathlib.Path(temp) / 'demo'
            module.mkdir()
            os.mkfifo(module / '__manifest__.py')
            with self.assertRaises(ValueError):
                discover(temp, 'demo')

    def test_discovery_rejects_linked_and_oversized_manifests(self):
        from lib.runner import discover
        with tempfile.TemporaryDirectory() as temp:
            module = pathlib.Path(temp) / 'demo'
            module.mkdir()
            manifest = module / '__manifest__.py'
            manifest.symlink_to('missing')
            with self.assertRaises((OSError, ValueError)):
                discover(temp, 'demo')
            manifest.unlink()
            manifest.write_bytes(b' ' * (1024 * 1024 + 1))
            with self.assertRaises(ValueError):
                discover(temp, 'demo')

    def test_target_evidence_never_claims_unverified_success(self):
        from lib.runner import target_evidence
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        zero = run.replace('Ran 1 test', 'Ran 0 tests')
        self.assertEqual(target_evidence(0, complete, 'integration', 'installed', 'demo', True), ('UNKNOWN_ERROR', 'UNKNOWN_ERROR', None))
        self.assertEqual(target_evidence(0, complete + zero, 'integration', 'installed', 'demo', True), ('UNKNOWN_ERROR', 'UNKNOWN_ERROR', None))
        self.assertEqual(target_evidence(0, complete + zero, 'integration', 'installed', 'demo', True, log_complete=True), ('NO_TESTS_EXECUTED', 'NO_TESTS_EXECUTED', 0))
        self.assertEqual(target_evidence(0, complete + run, 'integration', 'installed', 'demo', True, log_complete=True), ('UNKNOWN_ERROR', 'OBSERVED_SUCCESS_NOT_VERIFIED', 1))
        self.assertEqual(target_evidence(0, complete + run, 'integration', 'installed', 'demo', False), ('UNKNOWN_ERROR', 'NOT_VERIFIED', None))
        self.assertEqual(target_evidence(0, complete + run, 'upgrade', 'installed', 'demo', True, log_complete=True), ('UNKNOWN_ERROR', 'OBSERVED_SUCCESS_NOT_VERIFIED', 1))
        self.assertEqual(target_evidence(0, complete, 'integration', 'installed', 'demo', False), ('UNKNOWN_ERROR', 'NOT_VERIFIED', None))

    def test_failure_counts_require_trusted_matched_evidence(self):
        from lib.runner import target_evidence
        run = ('odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\n'
               ' ERROR odoo.addons.demo.tests.test_x: failure\n'
               'odoo.modules.module: Ran 2 tests in 0.1s\n')
        for mode in ('integration', 'upgrade'):
            for summary in ('1 failures, 0 errors', '0 failures, 1 errors'):
                log = run + 'odoo.modules.module: Module demo: ' + summary
                with self.subTest(mode=mode, summary=summary):
                    self.assertIsNone(target_evidence(1, log, mode, 'installed', 'demo', True)[2])
                    self.assertEqual(target_evidence(1, log, mode, 'installed', 'demo', True, log_complete=True)[2], 2)
                    self.assertIsNone(target_evidence(1, log, mode, 'installed', 'demo', False)[2])
                    self.assertIsNone(target_evidence(1, log.replace('Ran 2 tests in 0.1s', 'incomplete'), mode, 'installed', 'demo', True)[2])

    def test_untrusted_and_other_module_failures_are_not_verified(self):
        from lib.runner import evaluate, target_evidence
        failure = 'odoo.modules.module: Module other: 1 failures, 0 errors\n'
        self.assertNotEqual(evaluate(0, failure, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')
        failure = failure.replace('other', 'demo')
        self.assertNotEqual(evaluate(0, failure, 'integration', 'installed', 'demo'), 'TEST_ASSERTION_FAILED')
        self.assertEqual(target_evidence(0, failure, 'integration', 'installed', 'demo', False, log_complete=True)[0], 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, failure, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')

    def test_result_requires_state_and_native_summary(self):
        from lib.runner import evaluate
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s, 0 queries\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        self.assertEqual(evaluate(0, complete + run, 'integration', 'installed', 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run, 'integration', None, 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete, 'integration', 'installed', 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run, 'install', 'uninstalled', 'demo', trusted=True, log_complete=True), 'MODULE_INSTALL_FAILED')
        self.assertEqual(evaluate(0, run, 'integration', 'installed', 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(1, complete + run + 'odoo.modules.module: Module demo: 1 failures, 0 errors\n', 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')
        self.assertNotEqual(evaluate(1, complete + run, 'integration', 'installed', 'demo'), 'PASS')
        self.assertEqual(evaluate(0, complete, 'install', 'installed', 'demo'), 'UNKNOWN_ERROR')

    def test_assertion_only_with_reliable_trusted_evidence(self):
        from lib.runner import evaluate
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s, 0 queries\n'
        self.assertEqual(evaluate(1, 'odoo.modules.module: Module demo: 1 failures, 0 errors\n', 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')
        self.assertEqual(evaluate(1, 'odoo.modules.module: Module demo: 1 failures, 0 errors\n', 'integration', None, 'demo', trusted=True, log_complete=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(1, 'odoo.modules.module: Module demo: 1 failures, 0 errors\n', 'integration', 'installed', 'demo', trusted=False, log_complete=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, 'odoo.modules.module: Module demo: 1 failures, 0 errors\n', 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'TEST_ASSERTION_FAILED')
        self.assertEqual(evaluate(1, complete + 'odoo.modules.module: Module demo: 1 failures, 0 errors\n', 'integration', None, 'demo', trusted=True, log_complete=True), 'UNKNOWN_ERROR')

    def test_failure_summary_precedes_trusted_success(self):
        from lib.runner import evaluate
        log = ('odoo.modules.loading: Modules loaded.\n'
               'odoo.service.server: All post-tested in 0.02s\n'
               'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\n'
               'odoo.modules.module: Ran 1 test in 0.1s\n')
        for mode in ('integration', 'upgrade'):
            for failure, expected in (('1 failures, 0 errors', 'TEST_ASSERTION_FAILED'),
                                      ('0 failures, 1 errors', 'UNKNOWN_ERROR'),
                                      ('1 failures, 1 errors', 'UNKNOWN_ERROR')):
                with self.subTest(mode=mode, failure=failure):
                    self.assertEqual(evaluate(0, log + 'odoo.modules.module: Module demo: ' + failure, mode, 'installed', 'demo', trusted=True, log_complete=True), expected)

    def test_native_counts_require_matched_summaries(self):
        from lib.runner import native_count
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 2 tests in 0.024s\n'
        self.assertEqual(native_count(run, 'demo'), 2)
        self.assertIsNone(native_count(run + 'odoo.modules.module: Ran 1 test in 0.1s\n', 'demo'))
        self.assertIsNone(native_count(run + 'odoo.addons.demo.tests.test_x: skipped TestX.test_a\n', 'demo'))
        self.assertIsNone(native_count('', 'demo'))
        self.assertIsNone(native_count(run.replace('addons.demo.', 'addons.other.'), 'demo'))
        self.assertEqual(native_count(run.replace('Ran 2 tests', 'Ran 0 tests'), 'demo'), 0)

    def test_interleaved_module_summaries_are_ambiguous(self):
        from lib.runner import native_count
        log = ('odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\n'
               'odoo.modules.module: odoo.addons.other.tests.test_y running tests.\n'
               'odoo.modules.module: Ran 7 tests in 0.1s\n')
        self.assertIsNone(native_count(log, 'demo'))

    def test_skips_and_incomplete_summaries_fail_closed(self):
        from lib.runner import evaluate
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s, 0 queries\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        self.assertNotEqual(evaluate(0, complete + run + 'odoo.addons.demo.tests.test_x: skipped TestX.test_a\n', 'integration', 'installed', 'demo'), 'PASS')
        self.assertNotEqual(evaluate(0, complete + 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\n', 'integration', 'installed', 'demo'), 'PASS')

    def test_integration_startup_failure_is_not_an_unknown_test_result(self):
        from lib.runner import evaluate
        self.assertEqual(evaluate(2, 'odoo: error: invalid addons path', 'integration'), 'UNKNOWN_ERROR')

    def test_explicit_trust_boundary_and_reports(self):
        from lib.runner import evaluate
        from lib.reporter import write_reports
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        self.assertEqual(evaluate(0, complete + run, 'integration', 'installed', 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'PASS')
        self.assertEqual(evaluate(0, complete, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, run, 'integration', 'installed', 'demo', trusted=True, log_complete=True), 'UNKNOWN_ERROR')
        with tempfile.TemporaryDirectory() as temp:
            path = write_reports(temp, {'run_id': 'abc', 'result': 'UNKNOWN_ERROR'})
            self.assertEqual(json.loads((path / 'summary.json').read_text())['result'], 'UNKNOWN_ERROR')
            self.assertIn('errors="1"', (path / 'junit.xml').read_text())
            with self.assertRaises(FileExistsError):
                write_reports(temp, {'run_id': 'abc', 'result': 'PASS'})

    def test_image_addon_conflicts_fail_closed(self):
        import io
        import tarfile
        from unittest.mock import Mock
        from docker.errors import NotFound
        from lib.runner import image_addon_conflicts
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w') as tar:
            for name in ('demo', 'sale'):
                entry = tarfile.TarInfo(name)
                entry.type = tarfile.DIRTYPE
                tar.addfile(entry)
        container = Mock()
        def inspect(path):
            if path.endswith('/sale'):
                return iter([b'present']), {}
            raise NotFound('missing')
        container.get_archive.side_effect = inspect
        self.assertEqual(image_addon_conflicts(container, archive.getvalue()), ['sale'])
        container.get_archive.side_effect = RuntimeError('daemon failure')
        with self.assertRaises(RuntimeError):
            image_addon_conflicts(container, archive.getvalue())

    def test_image_conflicts_include_data_and_upload_paths_and_zip(self):
        import io
        import tarfile
        from unittest.mock import Mock
        from docker.errors import NotFound
        from lib.runner import image_addon_conflicts
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w') as tar:
            entry = tarfile.TarInfo('demo')
            entry.type = tarfile.DIRTYPE
            tar.addfile(entry)
        for existing in ('/var/lib/odoo/addons/13.0/demo', '/mnt/extra-addons/demo.zip'):
            container = Mock()
            def inspect(path):
                if path == existing:
                    return iter([b'present']), {}
                raise NotFound('missing')
            container.get_archive.side_effect = inspect
            self.assertEqual(image_addon_conflicts(container, archive.getvalue()), ['demo'])

    def test_sdk_container_includes_reaper_labels(self):
        import ast
        source = (ROOT / 'scripts/run_test.py').read_text()
        tree = ast.parse(source)
        create = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'create' and any(keyword.arg == 'environment' for keyword in node.keywords))
        labels = next(keyword.value for keyword in create.keywords if keyword.arg == 'labels')
        self.assertIsInstance(labels, ast.Call)
        self.assertEqual(labels.func.id, 'create_labels')

    def test_ambiguous_nonzero_exit_is_unknown_error(self):
        from lib.runner import evaluate
        self.assertEqual(evaluate(1, 'odoo crashed', 'integration', None, 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(2, 'odoo: error: invalid addons path', 'integration', None, 'demo'), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(3, 'traceback', 'install', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(2, 'odoo: error: invalid addons path', 'upgrade', None, 'demo'), 'UNKNOWN_ERROR')

    def test_upgrade_process_failure_is_not_install_failure(self):
        from lib.runner import evaluate
        self.assertEqual(evaluate(1, 'upgrade failed', 'upgrade', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, '', 'upgrade', 'uninstalled', 'demo', trusted=True), 'MODULE_UPGRADE_FAILED')
        self.assertEqual(evaluate(2, 'odoo: error: invalid addons path', 'upgrade'), 'UNKNOWN_ERROR')

    def test_upgrade_requires_target_migration_evidence(self):
        from lib.runner import evaluate
        complete = 'odoo.modules.loading: Modules loaded.\nodoo.service.server: All post-tested in 0.02s\n'
        run = 'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\nodoo.modules.module: Ran 1 test in 0.024s\n'
        migration = 'odoo.modules.migration: module demo: Running migration [13.0.2.0] post-migrate\n'
        self.assertEqual(evaluate(0, complete + run, 'upgrade', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run + migration.replace('module demo:', 'module other:'), 'upgrade', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run + migration, 'upgrade', 'installed', 'demo', trusted=True), 'UNKNOWN_ERROR')
        self.assertEqual(evaluate(0, complete + run + migration, 'upgrade', 'installed', 'demo'), 'UNKNOWN_ERROR')

    def test_upgrade_command_updates_existing_database_with_regression_tests(self):
        from lib.runner import odoo_command
        command = odoo_command('test_odoo13_demo_123', 'demo', 'upgrade')
        self.assertIn('--update=demo', command)
        self.assertNotIn('--init=demo', command)
        self.assertIn('--test-enable', command)
        self.assertIn('--test-tags=/demo', command)

    def test_command_explicit_database_and_no_external_host(self):
        from lib.runner import odoo_command
        command = odoo_command('test_odoo13_demo_123', 'demo', 'upgrade')
        self.assertIn('--database=test_odoo13_demo_123', command)
        self.assertIn('--db_host=db', command)
        self.assertIn('--test-enable', command)
        with self.assertRaises(ValueError):
            odoo_command('production', 'demo', 'integration')

    def test_doctor_missing_image_does_not_mark_daemon_down(self):
        import importlib.util
        import types
        from unittest.mock import Mock, patch
        spec = importlib.util.spec_from_file_location('doctor_test', ROOT / 'scripts/doctor.py')
        doctor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(doctor)
        client = Mock()
        client.ping.return_value = True
        client.images.get.side_effect = RuntimeError('image missing')
        with tempfile.TemporaryDirectory() as temp, patch.object(doctor.importlib.util, 'find_spec', return_value=True), patch.dict(sys.modules, {'docker': types.SimpleNamespace(from_env=lambda **kw: client)}):
            checks = doctor.doctor(temp, '13')['checks']
        self.assertTrue(checks['docker'])
        self.assertFalse(checks['images'])

    def test_doctor_invalid_repo_fails_json(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/doctor.py'), '--repo', '/no-such-repo', '--odoo-version', '13'], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)['ok'])
