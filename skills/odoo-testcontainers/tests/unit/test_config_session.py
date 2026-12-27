import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.config import load_config
from lib.session import cleanup


class ConfigSessionTests(unittest.TestCase):
    def test_unknown_override_is_rejected(self):
        with tempfile.TemporaryDirectory() as repo, self.assertRaises(ValueError):
            load_config(repo, overrides={'allow_host_network': True})

    def test_owner_default_versions(self):
        with tempfile.TemporaryDirectory() as repo:
            config = load_config(repo)
            self.assertEqual(config['odoo_version'], '13')
            self.assertEqual(config['postgres_version'], '10')
            self.assertEqual(config['addon_paths'], [])

    def test_addon_paths_resolve_from_repository_and_allow_absolute_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            base = pathlib.Path(directory)
            repo = base / 'repo'
            repo.mkdir()
            relative_root = base / 'enterprise' / 'addons'
            relative_root.mkdir(parents=True)
            absolute_root = base / 'custom-addons'
            absolute_root.mkdir()
            config_file = repo / '.odoo-testcontainers.yaml'
            config_file.write_text(
                'odoo:\n  addons_paths:\n'
                '    - ../enterprise/addons\n'
                f'    - {absolute_root}\n'
                f'    - {relative_root}\n'
            )
            config = load_config(repo)
            self.assertEqual(config['addon_paths'], [str(relative_root.resolve()), str(absolute_root.resolve())])

    def test_addon_paths_must_be_a_list_of_existing_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            config_file = root / '.odoo-testcontainers.yaml'
            for value in ('../missing-addons', '/', '42', '[../missing-addons]'):
                with self.subTest(value=value):
                    config_file.write_text('odoo:\n  addons_paths: ' + value + '\n')
                    with self.assertRaises(ValueError):
                        load_config(root)

    def test_config_precedence_and_validation(self):
        with tempfile.TemporaryDirectory() as repo:
            config = pathlib.Path(repo) / '.odoo-testcontainers.yaml'
            config.write_text('odoo:\n  version: "13"\ntesting:\n  timeout_seconds: 50\n')
            self.assertEqual(load_config(repo, overrides={'timeout': 25})['timeout'], 25)
            config.write_text('odoo:\n  version: "13"\ntesting:\n  timeout_seconds: true\n')
            with self.assertRaises(ValueError):
                load_config(repo)
            config.write_text('security:\n  allow_host_network: true\n')
            with self.assertRaises(ValueError):
                load_config(repo)

    def test_report_directory_confined_to_designated_root(self):
        with tempfile.TemporaryDirectory() as repo, tempfile.TemporaryDirectory() as outside:
            root = pathlib.Path(repo)
            overrides = {'odoo_version': '13'}
            self.assertEqual(load_config(repo, overrides=overrides)['report_dir'], str(root / '.runtime/test-results'))
            for path in ('.runtime/test-results/run', '.test-results', '.test-results/legacy'):
                self.assertEqual(load_config(repo, overrides={**overrides, 'report_dir': path})['report_dir'],
                                 str(root / path))
            for path in ('../escape', '/tmp/escape', '.', '.test-results/../escape',
                         '.runtime/test-results/../../escape'):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    load_config(repo, overrides={**overrides, 'report_dir': path})
            (root / '.runtime').symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                load_config(repo, overrides=overrides)
            (root / '.runtime').unlink()
            (root / '.runtime').mkdir()
            (root / '.runtime/test-results').symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                load_config(repo, overrides=overrides)
            (root / '.test-results').symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                load_config(repo, overrides={**overrides, 'report_dir': '.test-results'})

    def test_manual_cleanup_only_requires_session_and_fails_closed(self):
        import contextlib
        import io
        import json
        import runpy
        import types
        from unittest.mock import patch

        client = Mock()
        docker = types.SimpleNamespace(from_env=Mock(return_value=client))
        output = io.StringIO()
        script = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'cleanup.py'
        with patch.dict(sys.modules, {'docker': docker}), patch.object(
            sys, 'argv', [str(script), '--session', 'a' * 32]
        ), contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as result:
            runpy.run_path(str(script), run_name='__main__')
        self.assertEqual(result.exception.code, 1)
        self.assertIn('ownership', json.loads(output.getvalue())['errors'][0])
        client.containers.list.assert_not_called()

    def test_cleanup_rechecks_both_labels(self):
        session = 'a' * 32
        good = Mock(labels={'managed-by': 'odoo-testcontainers', 'test-session': session})
        wrong = Mock(labels={'managed-by': 'other', 'test-session': session})
        client = Mock()
        client.containers.list.return_value = [good, wrong]
        client.networks.list.return_value = []
        client.volumes.list.return_value = []
        self.assertTrue(cleanup(client, session))
        good.remove.assert_not_called()
        wrong.remove.assert_not_called()
        with self.assertRaises(ValueError):
            cleanup(client, 'invalid')
