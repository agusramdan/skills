import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[2]


class DependencyIntegration(unittest.TestCase):
    def test_loaded_origins_and_image_name_conflict_same_session(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp)
            for name, deps in [('tc_origin', ['sale', 'tc_origin_dep']), ('tc_origin_dep', ['base']), ('sale', ['base'])]:
                addon = root / name
                addon.mkdir()
                (addon / '__init__.py').write_text('')
                (addon / '__manifest__.py').write_text(repr({'name': name, 'version': '13.0.1.0.0', 'depends': deps, 'installable': True}))
            tests = root / 'tc_origin' / 'tests'
            tests.mkdir()
            (tests / '__init__.py').write_text('from . import test_origin\n')
            (tests / 'test_origin.py').write_text('''import os
import odoo.addons.base
import odoo.addons.sale
import odoo.addons.tc_origin_dep
from odoo.tests.common import TransactionCase

class TestOrigins(TransactionCase):
    def test_origins(self):
        self.assertTrue(odoo.addons.tc_origin_dep.__file__.startswith('/mnt/extra-addons/tc_origin_dep/'))
        self.assertTrue(odoo.addons.sale.__file__.startswith('/usr/lib/python3/dist-packages/odoo/addons/sale/'))
        self.assertTrue(odoo.addons.base.__file__.startswith('/usr/lib/python3/dist-packages/odoo/addons/base/'))
        self.assertTrue(os.path.isfile('/usr/lib/python3/dist-packages/odoo/addons/sale/__manifest__.py'))
''')
            cmd = [sys.executable, str(SKILL / 'scripts/run_test.py'), '--repo', str(root), '--odoo-version', '13', '--module', 'tc_origin', '--mode', 'integration', '--timeout', '240', '--trust-addons']
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertTrue(run.stdout.strip(), run.stderr)
            result = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertEqual(result.get('result'), 'ADDON_ORIGIN_CONFLICT', result)
            self.assertNotIn('origin_conflicts', result)
            self.assertEqual(result.get('cleanup'), 'PASS', result)
            self.assertNotEqual(result.get('phase'), 'target_evaluated', result)

    def test_native_origins_in_same_session_are_provisional(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp)
            for name, deps in [('tc_origin', ['sale', 'tc_origin_dep']), ('tc_origin_dep', ['base'])]:
                addon = root / name
                addon.mkdir()
                (addon / '__init__.py').write_text('')
                (addon / '__manifest__.py').write_text(repr({'name': name, 'version': '13.0.1.0.0', 'depends': deps, 'installable': True}))
            tests = root / 'tc_origin' / 'tests'
            tests.mkdir()
            (tests / '__init__.py').write_text('from . import test_origin\n')
            (tests / 'test_origin.py').write_text('''import odoo.addons.base
import odoo.addons.sale
import odoo.addons.tc_origin_dep
from odoo.tests.common import TransactionCase

class TestOrigins(TransactionCase):
    def test_origins(self):
        self.assertTrue(odoo.addons.tc_origin_dep.__file__.startswith('/mnt/extra-addons/tc_origin_dep/'))
        self.assertTrue(odoo.addons.sale.__file__.startswith('/usr/lib/python3/dist-packages/odoo/addons/sale/'))
        self.assertTrue(odoo.addons.base.__file__.startswith('/usr/lib/python3/dist-packages/odoo/addons/base/'))
''')
            cmd = [sys.executable, str(SKILL / 'scripts/run_test.py'), '--repo', str(root), '--odoo-version', '13', '--module', 'tc_origin', '--mode', 'integration', '--timeout', '240', '--trust-addons']
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertTrue(run.stdout.strip(), run.stderr)
            result = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertEqual(run.returncode, 1, result)
            self.assertEqual(result.get('result'), 'UNKNOWN_ERROR', result)
            self.assertEqual(result.get('phase'), 'target_evaluated', result)
            self.assertEqual(result.get('provisional_evidence'), 'OBSERVED_SUCCESS_NOT_VERIFIED', result)
            self.assertEqual(result.get('cleanup'), 'PASS', result)

    def test_local_transitive_install_and_bad_path(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp)
            for name, deps in [('tc_target', ['tc_middle']), ('tc_middle', ['tc_leaf']), ('tc_leaf', ['base']), ('tc_unused', ['nonexistent_tc'])]:
                addon = root / name
                addon.mkdir()
                (addon / '__init__.py').write_text('')
                (addon / '__manifest__.py').write_text(repr({'name': name, 'version': '13.0.1.0.0', 'depends': deps, 'installable': True}))
            cmd = [sys.executable, str(SKILL / 'scripts/run_test.py'), '--repo', str(root), '--odoo-version', '13', '--module', 'tc_target', '--mode', 'install', '--timeout', '240', '--trust-addons']
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertTrue(run.stdout.strip(), run.stderr)
            result = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertEqual(run.returncode, 1, result)
            self.assertEqual(result.get('result'), 'UNKNOWN_ERROR', result)
            self.assertEqual(result.get('phase'), 'target_evaluated', result)
            self.assertEqual(result.get('provisional_evidence'), 'OBSERVED_SUCCESS_NOT_VERIFIED', result)
            self.assertEqual(result.get('cleanup'), 'PASS', result)
            self.assertTrue(result.get('trusted_addons'), result)
            (root / 'tc_middle' / '__manifest__.py').write_text(repr({'depends': ['../escape']}))
            bad = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertTrue(bad.stdout.strip(), bad.stderr)
            blocked = json.loads(bad.stdout.strip().splitlines()[-1])
            self.assertEqual(bad.returncode, 2, blocked)
            self.assertEqual(blocked, {'status': 'BLOCKED', 'reason': 'invalid addon or baseline'})
            self.skipTest('NOT VERIFIED: dependency installation effects and addon origins not observed in the same run; result=%s' % result.get('result'))
