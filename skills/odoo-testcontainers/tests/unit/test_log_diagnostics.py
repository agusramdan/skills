import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.log_diagnostics import error_context, log_read_error, runner_location


class LogDiagnosticsTests(unittest.TestCase):
    def test_odoo_traceback_excerpt_and_addon_source(self):
        log = ('INFO started\n'
               '2026 ERROR db odoo: failed\n'
               'Traceback (most recent call last):\n'
               '  File "/usr/lib/odoo/service.py", line 100, in run\n'
               '    load()\n'
               '  File "/mnt/extra-addons/demo/models/item.py", line 42, in load\n'
               '    raise ValueError("broken")\n'
               'ValueError: broken\n')
        context = error_context(log, 'odoo.log')
        self.assertTrue(context['error_marker_found'])
        self.assertEqual(context['log_start_line'], 2)
        self.assertEqual(context['excerpt_start_line'], 2)
        self.assertEqual(context['lines'], log.splitlines()[1:6])
        self.assertEqual(context['source_file'], '/mnt/extra-addons/demo/models/item.py')
        self.assertEqual(context['source_line'], 42)
        self.assertEqual(context['detail'], 'ValueError: broken')
        self.assertEqual(context['detail_line'], 8)

    def test_pytest_source_and_excerpt(self):
        log = ('1 passed\n======= FAILURES =======\n________ test_broken ________\n'
               'def test_broken():\n    assert False\nE   assert False\n'
               'tests/unit/test_item.py:17: AssertionError\n')
        context = error_context(log, 'tests.log')
        self.assertEqual(context['log_start_line'], 2)
        self.assertEqual(len(context['lines']), 5)
        self.assertEqual(context['source_file'], 'tests/unit/test_item.py')
        self.assertEqual(context['source_line'], 17)
        self.assertEqual(context['detail'], 'E   assert False')
        self.assertEqual(context['detail_line'], 6)

    def test_error_near_end_includes_five_available_lines(self):
        context = error_context('one\ntwo\nthree\nfour\nValueError: fail\n', 'tests.log')
        self.assertEqual(context['log_start_line'], 5)
        self.assertEqual(context['excerpt_start_line'], 1)
        self.assertEqual(len(context['lines']), 5)
        self.assertIsNone(error_context('', 'tests.log'))
        fallback = error_context('no recognizable marker\n', 'tests.log')
        self.assertFalse(fallback['error_marker_found'])
        self.assertEqual(fallback['lines'], ['no recognizable marker'])

    def test_source_and_detail_belong_to_first_pytest_failure(self):
        log = ('======= FAILURES =======\n'
               '_______ test_first _______\n'
               'E   AssertionError: first\n'
               'mnt/extra-addons/demo/tests/unit/test_first.py:4: AssertionError\n'
               '_______ test_second _______\n'
               'E   AssertionError: second\n'
               'mnt/extra-addons/demo/tests/unit/test_second.py:99: AssertionError\n')
        context = error_context(log, 'tests.log')
        self.assertEqual(context['detail'], 'E   AssertionError: first')
        self.assertEqual(context['source_file'], 'mnt/extra-addons/demo/tests/unit/test_first.py')
        self.assertEqual(context['source_line'], 4)

    def test_excerpt_is_bounded_and_removes_terminal_controls(self):
        context = error_context('\x1b[31mERROR\x1b[0m bad\x00\n' + 'x' * 5000, 'odoo.log')
        self.assertEqual(context['lines'][0], 'ERROR bad?')
        self.assertEqual(len(context['lines'][1]), 1024)
        self.assertEqual(error_context('Exception: bad\n', 'tests.log')['log_start_line'], 1)

    def test_read_error_classification_and_hidden_exception_values(self):
        from requests.exceptions import ConnectionError, HTTPError, ReadTimeout
        cases = [(ValueError('log limit exceeded'), 'TOO_LARGE'),
                 (ValueError('invalid log frame header'), 'INVALID_FRAME'),
                 (ValueError('truncated log frame'), 'TRUNCATED_FRAME'),
                 (TimeoutError('test-only-secret'), 'TIMEOUT'),
                 (HTTPError('test-only-secret'), 'HTTP_ERROR'),
                 (ConnectionError('test-only-secret'), 'CONNECTION_ERROR'),
                 (RuntimeError('test-only-secret'), 'READ_ERROR')]
        for exc, reason in cases:
            with self.subTest(reason=reason):
                detail = log_read_error(exc, 'tests.log')
                self.assertEqual(detail['reason'], reason)
                self.assertNotIn('test-only-secret', str(detail))
        wrapped = RuntimeError('wrapper')
        wrapped.__cause__ = ReadTimeout('hidden')
        self.assertEqual(log_read_error(wrapped, 'tests.log')['reason'], 'TIMEOUT')
        wrapped.__cause__ = None
        wrapped.__context__ = ReadTimeout('hidden')
        wrapped.__suppress_context__ = True
        self.assertEqual(log_read_error(wrapped, 'tests.log')['reason'], 'READ_ERROR')

    def test_runner_location_uses_skill_relative_file_and_line(self):
        try:
            raise RuntimeError('test-only-secret')
        except RuntimeError as exc:
            location = runner_location(exc)
        self.assertEqual(location['file'], 'tests/unit/test_log_diagnostics.py')
        self.assertGreater(location['line'], 0)
        self.assertNotIn('test-only-secret', str(location))
