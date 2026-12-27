"""Version selection stays consistent from configuration through reporting."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from odoo_testcontainers.lib.config import load_config
from odoo_testcontainers.lib.dockerfile_selection import default_dockerfile
from odoo_testcontainers.lib.reporter import safe_summary
from odoo_testcontainers.lib.runner import runtime_identity, odoo_command
from odoo_testcontainers.lib.versions import ODOO_VERSIONS


class VersionSelectionTest(unittest.TestCase):
    def test_all_odoo_versions_have_defaults_and_valid_reports(self):
        with tempfile.TemporaryDirectory() as repo:
            for version in ODOO_VERSIONS:
                with self.subTest(version=version):
                    config = load_config(repo, overrides={'odoo_version': version})
                    expected_pg = '10' if version == '13' else '15'
                    self.assertEqual(config['postgres_version'], expected_pg)
                    summary = safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR',
                                            'odoo_version': version, 'postgres_version': expected_pg})
                    self.assertEqual(summary['odoo_version'], version)
            self.assertEqual(load_config(repo, overrides={'odoo_version': '16', 'postgres_version': '14'})['postgres_version'], '14')
            for overrides in ({'odoo_version': '21'}, {'postgres_version': '9'}, {'odoo_version': 16}):
                with self.assertRaises(ValueError):
                    load_config(repo, overrides=overrides)

    def test_image_and_dockerfile_selection(self):
        skill = Path(__file__).resolve().parents[2]
        repo = skill.parents[2]
        modes = ('unit', 'integration', 'browser')
        for version in ODOO_VERSIONS:
            for mode in modes:
                with self.subTest(version=version, mode=mode):
                    selected, is_default, source = default_dockerfile(repo, mode, version=version)
                    filename = 'Dockerfile.browser' if mode == 'browser' else 'Dockerfile'
                    expected = skill / 'dockerfiles' / version / filename
                    self.assertEqual(selected, expected)
                    self.assertTrue(selected.is_file())
                    self.assertTrue(is_default)
                    self.assertEqual(source, 'skill')
                    content = selected.read_text()
                    if mode != 'browser':
                        self.assertIn('ARG ODOO_BASE_IMAGE=odoo:%s.0' % version, content)
                        self.assertIn('FROM ${ODOO_BASE_IMAGE}', content)
                        self.assertIn('.agents/skills/odoo-testcontainers/unit/examples/requirements.txt', content)
                        self.assertIn('COPY *requirements.txt /tmp/', content)
                        self.assertIn('/tmp/test-requirements.txt', content)
                        self.assertIn('/tmp/unit-test-requirements.txt', content)
                    elif version == '13':
                        self.assertIn('FROM odoo:13.0@sha256:', content)
                    else:
                        self.assertIn('FROM odoo:%s.0' % version, content)
                    if mode == 'browser':
                        self.assertIn('COPY *requirements.txt /tmp/', content)
                        self.assertIn('/tmp/test-requirements.txt', content)

            browser_odoo, _, source = default_dockerfile(
                repo, 'browser', remote_browser=True, version=version,
            )
            self.assertEqual(browser_odoo, skill / 'dockerfiles' / version / 'Dockerfile')
            self.assertEqual(source, 'skill')

        self.assertIsNone(default_dockerfile(repo, 'install', version='16')[0])
        references = []
        def get_image(reference):
            references.append(reference)
            return SimpleNamespace(id='sha256:' + 'a' * 64)
        client = SimpleNamespace(images=SimpleNamespace(get=get_image))
        runtime_identity(client, 'odoo:20.0', b'archive', '15')
        self.assertEqual(references, ['postgres:15', 'odoo:20.0'])

    def test_database_validation_covers_all_selected_odoo_versions(self):
        for version in ODOO_VERSIONS:
            with self.subTest(version=version):
                database = 'test_odoo%s_demo_123' % version
                self.assertIn('--database=' + database, odoo_command(database, 'demo', 'integration'))
        with self.assertRaises(ValueError):
            odoo_command('test_odoo21_demo_123', 'demo', 'integration')
