import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.runner import odoo_command


class SelectionTests(unittest.TestCase):
    def test_unit_and_integration_share_per_version_dockerfile(self):
        import tempfile
        from lib.dockerfile_selection import default_dockerfile
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            skill = repo / '.agents/skills/odoo-testcontainers'
            shared = skill / 'dockerfiles/13/Dockerfile'
            shared.parent.mkdir(parents=True)
            shared.write_text('FROM skill\n')
            (repo / 'tests').mkdir()
            for mode in ('unit', 'integration'):
                (repo / 'tests' / ('Dockerfile.' + mode)).write_text('FROM legacy-project\n')
                selected, is_default, source = default_dockerfile(repo, mode)
                self.assertEqual(selected, shared)
                self.assertTrue(is_default)
                self.assertEqual(source, 'skill')

    def test_missing_repository_dockerfile_uses_skill_default(self):
        import tempfile
        from lib.dockerfile_selection import default_dockerfile
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            skill = repo / '.agents/skills/odoo-testcontainers'
            skill_file = skill / 'dockerfiles/20/Dockerfile'
            skill_file.parent.mkdir(parents=True)
            skill_file.write_text('FROM skill\n')
            for mode in ('unit', 'integration'):
                selected, is_default, source = default_dockerfile(repo, mode, version='20')
                self.assertEqual(selected, skill_file)
                self.assertTrue(is_default)
                self.assertEqual(source, 'skill')

    def test_skill_build_context_stages_optional_test_requirements(self):
        import tempfile
        from lib.dockerfile_selection import skill_build_context
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            repo = root / 'repo'
            repo.mkdir()
            (repo / 'requirements.txt').write_text('base-package\n')
            skill = root / 'installed' / 'odoo-testcontainers'
            dockerfile = skill / 'dockerfiles' / '16' / 'Dockerfile'
            dockerfile.parent.mkdir(parents=True)
            dockerfile.write_text('FROM example\n')
            for directory_name in ('scripts', 'examples'):
                (skill / 'unit' / directory_name).mkdir(parents=True)

            optional = repo / 'test-requirements.txt'
            for present in (False, True):
                with self.subTest(present=present):
                    if present:
                        optional.write_text('test-package\n')
                    else:
                        optional.unlink(missing_ok=True)
                    with skill_build_context(repo, dockerfile) as (context, staged_dockerfile):
                        self.assertEqual(staged_dockerfile, 'Dockerfile')
                        self.assertEqual((context / 'requirements.txt').read_text(), 'base-package\n')
                        staged_optional = context / 'test-requirements.txt'
                        self.assertEqual(staged_optional.is_file(), present)
                        if present:
                            self.assertEqual(staged_optional.read_text(), 'test-package\n')

    def test_remote_browser_uses_shared_versioned_dockerfile(self):
        import tempfile
        from lib.dockerfile_selection import default_dockerfile
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            shared = repo / '.agents/skills/odoo-testcontainers/dockerfiles/16/Dockerfile'
            shared.parent.mkdir(parents=True)
            shared.write_text('FROM shared\n')
            selected, is_default, source = default_dockerfile(
                repo, 'browser', remote_browser=True, version='16',
            )
            self.assertEqual(selected, shared)
            self.assertTrue(is_default)
            self.assertEqual(source, 'skill')

    def test_native_browser_keeps_browser_dockerfile(self):
        import tempfile
        from lib.dockerfile_selection import default_dockerfile
        with tempfile.TemporaryDirectory() as directory:
            repo = pathlib.Path(directory)
            browser = repo / '.agents/skills/odoo-testcontainers/dockerfiles/16/Dockerfile.browser'
            browser.parent.mkdir(parents=True)
            browser.write_text('FROM browser\n')
            selected, is_default, source = default_dockerfile(repo, 'browser', version='16')
            self.assertEqual(selected, browser)
            self.assertTrue(is_default)
            self.assertEqual(source, 'skill')

    def test_browser_evaluate_never_accepts_generic_native_count(self):
        from lib.runner import evaluate
        log = ('odoo.modules.loading: Modules loaded.\n'
               'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\n'
               'odoo.modules.module: Ran 1 test in 0.01s\n'
               'odoo.service.server: All post-tested in 0.01s')
        self.assertNotEqual(evaluate(0, log, 'browser', 'installed', 'demo', True, True), 'PASS')

    def test_browser_generic_test_count_is_not_browser_success(self):
        from lib.runner import target_evidence
        log = ('odoo.modules.loading: Modules loaded.\n'
               'odoo.modules.module: odoo.addons.demo.tests.test_x running tests.\n'
               'odoo.modules.module: Ran 1 test in 0.01s\n'
               'odoo.service.server: All post-tested in 0.01s')
        result, evidence, count = target_evidence(0, log, 'browser', 'installed', 'demo', True, log_complete=True)
        self.assertEqual(result, 'UNKNOWN_ERROR')
        self.assertEqual(evidence, 'UNKNOWN_ERROR')
        self.assertEqual(count, 1)  # Native count is not a browser count.

    def test_cli_exposes_test_tags(self):
        import subprocess
        result = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parents[2] / 'scripts/run_test.py'), '--help'], capture_output=True, text=True)
        self.assertIn('--test-tags', result.stdout)
        self.assertIn('--selenium-image', result.stdout)
        self.assertIn('--selenium-dockerfile', result.stdout)

    def test_selenium_options_require_browser_and_reject_native_tags(self):
        import subprocess
        script = str(pathlib.Path(__file__).resolve().parents[2] / 'scripts/run_test.py')
        base = [sys.executable, script, '--repo', '/tmp', '--module', 'demo']
        for extra in (['--mode', 'unit', '--selenium-image', 'test:local'],
                      ['--mode', 'browser', '--selenium-image', 'test:local', '--test-tags', '/demo'],
                      ['--mode', 'browser', '--selenium-image', 'test:local', '--selenium-dockerfile', '/tmp/Dockerfile']):
            with self.subTest(options=extra):
                result = subprocess.run(base + extra, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn('error:', result.stderr)

    def test_browser_requires_selector_and_enables_http(self):
        with self.assertRaises(ValueError):
            odoo_command('test_odoo13_demo_123', 'demo', 'browser')
        command = odoo_command('test_odoo13_demo_123', 'demo', 'browser', '/demo:TestUI')
        self.assertNotIn('--no-http', command)
        self.assertIn('--test-tags=/demo:TestUI', command)
        self.assertIn('--test-enable', command)

    def test_install_rejects_selector(self):
        with self.assertRaises(ValueError):
            odoo_command('test_odoo13_demo_123', 'demo', 'install', '/demo')

    def test_explicit_tags_passed_as_single_argument(self):
        command = odoo_command('test_odoo13_demo_123', 'demo', 'integration', '/demo:TestDemo.test_case')
        self.assertIn('--test-tags=/demo:TestDemo.test_case', command)
        self.assertNotIn('--test-tags=/demo', command)
