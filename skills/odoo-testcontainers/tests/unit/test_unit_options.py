import pathlib
import subprocess
import sys
import unittest


SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'run_test.py'


class UnitOptionTests(unittest.TestCase):
    def test_rejects_invalid_unit_options_before_provisioning(self):
        base = [sys.executable, str(SCRIPT), '--repo', '/tmp', '--module', 'demo']
        cases = [
            ['--mode', 'install', '--coverage'],
            ['--mode', 'unit', '--coverage-min', '70'],
            ['--mode', 'unit', '--coverage', '--coverage-min', '101'],
            ['--mode', 'unit', '--coverage', '--coverage-min', 'nan'],
            ['--mode', 'unit', '--python-version', '3.9'],
            ['--mode', 'unit', '--build-context', '/nonexistent/odoo-context'],
            ['--mode', 'integration', '--base-image', 'odoo:16.0'],
        ]
        for args in cases:
            with self.subTest(args=args):
                result = subprocess.run(base + args, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn('error:', result.stderr)


if __name__ == '__main__':
    unittest.main()
