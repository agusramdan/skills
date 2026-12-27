import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from odoo_testcontainers.lib.selenium import run_selenium


class SeleniumModeTests(unittest.TestCase):
    def test_separate_browser_starts_and_receives_odoo_url(self):
        with tempfile.TemporaryDirectory() as directory:
            module = Path(directory) / 'demo'
            (module / 'tests' / 'browser').mkdir(parents=True)
            pg_id = 'sha256:' + '1' * 64
            app_id = 'sha256:' + '2' * 64
            browser_id = 'sha256:' + '3' * 64
            client = Mock()
            client.info.return_value = {'ID': 'daemon'}
            client.images.get.side_effect = lambda name: SimpleNamespace(id={
                'postgres:10': pg_id, 'odoo:13.0': app_id, 'selenium:local': browser_id}[name])
            created = []
            def create(image, **kwargs):
                wrapped = Mock()
                wrapped.attrs = {'Image': image}
                wrapped.put_archive.return_value = True
                wrapped.exec_run.return_value = SimpleNamespace(exit_code=0)
                wrapped.wait.return_value = {'StatusCode': 0}
                created.append((image, kwargs, wrapped))
                return wrapped
            client.containers.create.side_effect = create
            network = Mock()
            network.name = 'net'
            network._docker = SimpleNamespace(client=client)
            network.create.return_value = network
            containers = []
            def factory(image, **kwargs):
                container = Mock()
                container.get_docker_client.return_value.client = client
                container.get_wrapped_container.side_effect = lambda: container._container
                containers.append(container)
                return container
            args = SimpleNamespace(repo=directory, dry_run=False, timeout=30, browser_image=None,
                                   selenium_image='selenium:local', trust_addons=True,
                                   report_dir=None, odoo_version='13', postgres_version='10')
            with patch('testcontainers.core.network.Network', return_value=network), \
                 patch('testcontainers.core.container.DockerContainer', side_effect=factory), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.selenium.image_addon_conflicts', return_value=[]), \
                 patch('odoo_testcontainers.lib.selenium.bounded_log', return_value='1 passed'), \
                 patch('odoo_testcontainers.lib.selenium.cleanup_resources', return_value='PASS') as cleanup, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_selenium(args, module, b'archive', None, False, None), 1)
            summary = json.loads(output.getvalue())
            self.assertEqual(summary['selenium_image_id'], browser_id)
            self.assertEqual(summary['provisional_evidence'], 'OBSERVED_SUCCESS_NOT_VERIFIED')
            self.assertEqual([item[0] for item in created], [pg_id, app_id, browser_id, browser_id])
            self.assertEqual([item[1]['mem_limit'] for item in created], ['512m'] * 4)
            self.assertEqual(created[3][1]['environment']['ODOO_URL'], 'http://odoo:8069')
            self.assertEqual(created[3][1]['environment']['SELENIUM_REMOTE_URL'], 'http://selenium:4444/wd/hub')
            self.assertEqual(cleanup.call_args.args[0], list(reversed(containers)))

            with patch('testcontainers.core.network.Network', return_value=network), \
                 patch('testcontainers.core.container.DockerContainer', side_effect=factory), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.selenium.image_addon_conflicts', return_value=[]), \
                 patch('odoo_testcontainers.lib.selenium.bounded_log', side_effect=ValueError('truncated log frame')), \
                 patch('odoo_testcontainers.lib.selenium.cleanup_resources', return_value='PASS'), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_selenium(args, module, b'archive', None, False, None), 1)
            summary = json.loads(output.getvalue())
            self.assertEqual(summary['diagnostic'], 'LOG_READ_FAILED')
            self.assertEqual(summary['log_read_error']['reason'], 'TRUNCATED_FRAME')
            self.assertEqual(summary['runner_location']['file'], 'lib/selenium.py')

            for log, expected_result, expected_diagnostic in (
                    ('python3: No module named pytest', 'UNKNOWN_ERROR', 'DEPENDENCY_MISSING'),
                    ('runner failed before pytest', 'UNKNOWN_ERROR', None),
                    ('========== 1 failed in 0.10s ==========', 'TEST_ASSERTION_FAILED', None)):
                with self.subTest(log=log):
                    def create_failed(image, **kwargs):
                        wrapped = create(image, **kwargs)
                        wrapped.wait.return_value = {'StatusCode': 1}
                        return wrapped
                    client.containers.create.side_effect = create_failed
                    with patch('testcontainers.core.network.Network', return_value=network), \
                         patch('testcontainers.core.container.DockerContainer', side_effect=factory), \
                         patch('testcontainers.core.container.Reaper.get_instance'), \
                         patch('odoo_testcontainers.lib.selenium.image_addon_conflicts', return_value=[]), \
                         patch('odoo_testcontainers.lib.selenium.bounded_log', return_value=log), \
                         patch('odoo_testcontainers.lib.selenium.cleanup_resources', return_value='PASS'), \
                         contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(run_selenium(args, module, b'archive', None, False, None), 1)
                    summary = json.loads(output.getvalue())
                    self.assertEqual(summary['result'], expected_result)
                    self.assertEqual(summary.get('diagnostic'), expected_diagnostic)

            created.clear()
            containers.clear()
            client.containers.create.side_effect = [
                create(pg_id), create(app_id), RuntimeError('container create failed')]
            created.clear()
            with patch('testcontainers.core.network.Network', return_value=network), \
                 patch('testcontainers.core.container.DockerContainer', side_effect=factory), \
                 patch('testcontainers.core.container.Reaper.get_instance'), \
                 patch('odoo_testcontainers.lib.selenium.image_addon_conflicts', return_value=[]), \
                 patch('odoo_testcontainers.lib.selenium.cleanup_resources', return_value='NOT_VERIFIED') as cleanup, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_selenium(args, module, b'archive', None, False, None), 1)
            self.assertEqual(json.loads(output.getvalue())['cleanup'], 'NOT_VERIFIED')
            self.assertEqual(len(cleanup.call_args.args[0]), 2)
            self.assertEqual(cleanup.call_args.args[2], ['NOT_VERIFIED'])

    def test_missing_browser_tests_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(run_selenium(SimpleNamespace(), Path(directory), b'', None, False, None), 2)
            self.assertEqual(json.loads(output.getvalue())['reason'], 'BROWSER_TESTS_MISSING')
