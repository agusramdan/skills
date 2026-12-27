import os
import pathlib
import subprocess
import tempfile
import unittest


SKILL = pathlib.Path(__file__).resolve().parents[2]


class DistributionTest(unittest.TestCase):
    def test_wheel_entrypoints_work_outside_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            env = pathlib.Path(temp) / 'env'
            subprocess.run(['uv', 'venv', str(env)], check=True, capture_output=True)
            site = subprocess.check_output([str(env / 'bin/python'), '-c', 'import site; print(site.getsitepackages()[0])'], text=True).strip()
            for name in ('lib', 'scripts'):
                package = pathlib.Path(site) / name
                package.mkdir(exist_ok=True)
                (package / '__init__.py').write_text("MARKER = 'unrelated'\n")
            (pathlib.Path(site) / 'doctor.py').write_text("MARKER = 'unrelated'\n")
            subprocess.run(['uv', 'pip', 'install', '--python', str(env / 'bin/python'), '--no-deps', str(SKILL)], check=True, capture_output=True)
            subprocess.run([str(env / 'bin/python'), '-c', "import lib, scripts, doctor; assert all(x.MARKER == 'unrelated' for x in (lib, scripts, doctor))"], cwd=temp, check=True, capture_output=True)
            result = subprocess.run([str(env / 'bin/odoo-testcontainers'), '--help'], cwd=temp, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--module', result.stdout)
            result = subprocess.run([str(env / 'bin/odoo-testcontainers-doctor'), '--help'], cwd=temp, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--repo', result.stdout)
