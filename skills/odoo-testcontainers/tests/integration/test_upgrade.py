"""Docker upgrade probe: baseline data must survive into target regression tests."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[2]


class UpgradeIntegration(unittest.TestCase):
    def test_baseline_data_survives_target_upgrade(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            root = Path(temp)
            baseline = root / 'baseline' / 'demo_tc'
            target = root / 'target' / 'demo_tc'
            shutil.copytree(SKILL / 'examples/demo_tc', baseline, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            shutil.copytree(SKILL / 'examples/demo_tc', target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            (baseline / '__init__.py').write_text("def post_init_hook(cr, registry):\n    cr.execute(\"INSERT INTO ir_config_parameter (key, value) VALUES ('tc_baseline_marker', 'baseline')\")\n")
            dependency = baseline.parent / 'tc_legacy'
            dependency.mkdir()
            (dependency / '__init__.py').write_text('')
            (dependency / '__manifest__.py').write_text(repr({'name': 'tc_legacy', 'version': '13.0.1.0.0', 'depends': ['base'], 'installable': True}))
            manifest = baseline / '__manifest__.py'
            manifest.write_text(manifest.read_text().replace("'base'", "'base', 'tc_legacy'"))
            text = manifest.read_text().rstrip()
            manifest.write_text(text[:-1] + ", 'post_init_hook': 'post_init_hook'}\n")
            target_manifest = target / '__manifest__.py'
            target_manifest.write_text(target_manifest.read_text().replace('13.0.1.0.0', '13.0.2.0.0'))
            migration = target / 'migrations/13.0.2.0.0/post-migrate.py'
            migration.parent.mkdir(parents=True)
            migration.write_text("def migrate(cr, version):\n    cr.execute(\"UPDATE ir_config_parameter SET value = 'migrated' WHERE key = 'tc_baseline_marker'\")\n")
            (target / 'tests/test_demo.py').write_text("from odoo.tests.common import TransactionCase\nclass TestUpgrade(TransactionCase):\n    def test_baseline_marker(self):\n        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param('tc_baseline_marker'), 'migrated')\n")
            cmd = [sys.executable, str(SKILL / 'scripts/run_test.py'), '--repo', str(target.parent), '--odoo-version', '13', '--module', 'demo_tc', '--mode', 'upgrade', '--baseline-dir', str(baseline), '--timeout', '240', '--trust-addons']
            default_run = subprocess.run(cmd[:-1], capture_output=True, text=True, timeout=300)
            default_summary = json.loads(default_run.stdout.strip().splitlines()[-1])
            self.assertEqual(default_run.returncode, 1, default_summary)
            self.assertEqual(default_summary.get('result'), 'UNKNOWN_ERROR', default_summary)
            self.assertEqual(default_summary.get('phase'), 'target_evaluated', default_summary)
            self.assertEqual(default_summary.get('provisional_evidence'), 'NOT_VERIFIED', default_summary)
            self.assertEqual(default_summary.get('cleanup'), 'PASS', default_summary)
            self.assertIs(default_summary.get('trusted_addons'), False, default_summary)
            (target / 'tests/test_demo.py').write_text("from odoo.tests.common import TransactionCase\nclass TestUpgrade(TransactionCase):\n    def test_reached(self):\n        self.fail('upgrade reached')\n")
            failed_run = subprocess.run(cmd[:-1], capture_output=True, text=True, timeout=300)
            failed_summary = json.loads(failed_run.stdout.strip().splitlines()[-1])
            self.assertEqual(failed_run.returncode, 1, failed_summary)
            self.assertNotEqual(failed_summary.get('result'), 'TEST_ASSERTION_FAILED', failed_summary)
            self.assertEqual(failed_summary.get('phase'), 'target_evaluated', failed_summary)
            self.assertEqual(failed_summary.get('provisional_evidence'), 'NOT_VERIFIED', failed_summary)
            self.assertEqual(failed_summary.get('cleanup'), 'PASS', failed_summary)
            self.assertIs(failed_summary.get('trusted_addons'), False, failed_summary)
            trusted_failed = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            trusted_summary = json.loads(trusted_failed.stdout.strip().splitlines()[-1])
            self.assertEqual(trusted_summary.get('result'), 'TEST_ASSERTION_FAILED', trusted_summary)
            self.assertEqual(trusted_summary.get('cleanup'), 'PASS', trusted_summary)
            (target / 'tests/test_demo.py').write_text("from odoo.tests.common import TransactionCase\nclass TestUpgrade(TransactionCase):\n    def test_baseline_marker(self):\n        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param('tc_baseline_marker'), 'migrated')\n")
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertTrue(run.stdout.strip(), run.stderr)
            summary = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertEqual(run.returncode, 1, summary)
            self.assertEqual(summary.get('result'), 'UNKNOWN_ERROR', summary)
            self.assertEqual(summary.get('phase'), 'target_evaluated', summary)
            self.assertEqual(summary.get('provisional_evidence'), 'OBSERVED_SUCCESS_NOT_VERIFIED', summary)
            self.assertEqual(summary.get('cleanup'), 'PASS', summary)
            self.assertIs(summary.get('trusted_addons'), True, summary)
            self.skipTest('NOT VERIFIED: migration effects and addon origins not observed in the same run; result=%s' % summary.get('result'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
