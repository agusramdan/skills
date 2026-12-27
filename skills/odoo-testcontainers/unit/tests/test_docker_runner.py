import os
from pathlib import Path
import subprocess
import tempfile
import unittest


RUNNER = Path(os.environ.get(
    'ODOO_UNIT_RUNNER',
    Path(__file__).resolve().parents[1] / 'scripts' / 'run_tests_in_docker.sh',
))


class DockerRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.skill = self.repo / '.agents' / 'skills' / 'odoo-testcontainers' / 'unit' / 'scripts'
        self.skill.mkdir(parents=True)
        (self.skill / 'run_tests.py').write_text('pass\n')
        self.testcontainers = self.repo / '.agents' / 'skills' / 'odoo-testcontainers'
        for version in ('13', '16'):
            version_dir = self.testcontainers / 'dockerfiles' / version
            version_dir.mkdir(parents=True, exist_ok=True)
            (version_dir / 'Dockerfile').write_text('FROM example\n')
        (self.repo / 'example_addon' / 'tests' / 'unit').mkdir(parents=True)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'docker.log'
        docker = self.bin / 'docker'
        docker.write_text('''#!/bin/sh
{
  printf 'CALL\\n'
  for arg do printf '<%s>\\n' "$arg"; done
  printf 'END\\n'
} >> "$FAKE_DOCKER_LOG"
case "$1" in
  info) exit "${FAKE_INFO_EXIT:-0}" ;;
  build) exit "${FAKE_BUILD_EXIT:-0}" ;;
  run)
    case " $* " in
      *' run_tests.py '*) exit "${FAKE_TEST_EXIT:-0}" ;;
      *'/scripts/run_tests.py '*) exit "${FAKE_TEST_EXIT:-0}" ;;
      *) exit "${FAKE_PREFLIGHT_EXIT:-0}" ;;
    esac ;;
esac
exit 1
''')
        docker.chmod(0o755)
        self.env = os.environ.copy()
        for key in list(self.env):
            if key.startswith('ODOO_UNIT_TEST_') or key.startswith('FAKE_'):
                self.env.pop(key)
        self.env.update(PATH=str(self.bin) + os.pathsep + self.env['PATH'],
                        FAKE_DOCKER_LOG=str(self.log))

    def run_runner(self, *args, **extra_env):
        return subprocess.run(['sh', str(RUNNER), *args], cwd=self.repo,
                              env=dict(self.env, **extra_env), text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def calls(self):
        if not self.log.exists():
            return []
        calls = []
        for block in self.log.read_text().split('CALL\n')[1:]:
            lines = block.splitlines()
            self.assertEqual(lines[-1], 'END')
            calls.append([line[1:-1] for line in lines[:-1]])
        return calls

    def test_default_legacy_version_with_coverage_and_daemon_path(self):
        result = self.run_runner('--coverage-min', '80', '--addon', 'example_addon',
                                 '--coverage', '--host-repo', '/docker-host/repo')
        self.assertEqual(result.returncode, 0, result.stderr)
        info, build, check, run = self.calls()
        self.assertEqual(info, ['info'])
        self.assertIn(str(self.testcontainers / 'dockerfiles' / '13' / 'Dockerfile'), build)
        self.assertEqual(build[build.index('--memory') + 1], '512m')
        self.assertEqual(build[-1], str(self.repo))
        self.assertIn('ODOO_VERSION=13', build)
        self.assertEqual(check[-3:], ['13', '3.7.3', '1'])
        self.assertIn('type=bind,source=/docker-host/repo,target=/workspace,readonly', run)
        self.assertIn('--network', run)
        self.assertEqual(run[run.index('--network') + 1], 'none')
        self.assertEqual(run[run.index('--memory') + 1], '512m')
        self.assertEqual(run[-5:], ['--coverage', '--coverage-min', '80',
                                    '--addon', '/workspace/example_addon'])

    def test_odoo_16_uses_version_specific_dockerfile(self):
        result = self.run_runner('--odoo-version', '16', '--addon', 'example_addon')
        self.assertEqual(result.returncode, 0, result.stderr)
        _, build, check, run = self.calls()
        self.assertIn(str(self.testcontainers / 'dockerfiles' / '16' / 'Dockerfile'), build)
        self.assertIn('ODOO_VERSION=16', build)
        self.assertIn('unittest:odoo16', build)
        self.assertEqual(check[-3:], ['16', '', ''])
        self.assertIn('type=bind,source=' + str(self.repo) + ',target=/workspace,readonly', run)

    def test_legacy_repository_dockerfile_is_not_selected_automatically(self):
        dockerfile = self.repo / 'tests' / 'Dockerfile.unit'
        dockerfile.parent.mkdir()
        dockerfile.write_text('FROM example\n')
        result = self.run_runner('--odoo-version', '16')
        self.assertEqual(result.returncode, 0, result.stderr)
        _, build, _, _ = self.calls()
        self.assertIn(str(self.testcontainers / 'dockerfiles' / '16' / 'Dockerfile'), build)
        self.assertEqual(build[-1], str(self.repo))

    def test_explicit_dockerfile_context_runtime_and_pythonpath(self):
        dockerfile = self.root / 'custom' / 'Dockerfile'
        dockerfile.parent.mkdir()
        dockerfile.write_text('FROM example\n')
        context = self.root / 'context'
        context.mkdir()
        result = self.run_runner('--odoo-version', '16', '--dockerfile', str(dockerfile),
                                 '--build-context', str(context), '--python-version', '3.9.2',
                                 '--base-image', 'odoo@sha256:test-only',
                                 '--pythonpath', '/workspace/helpers:/opt/pytest-packages',
                                 ODOO_UNIT_TEST_IMAGE='custom:unit',
                                 ODOO_UNIT_TEST_HOST_REPO='/host/project')
        self.assertEqual(result.returncode, 0, result.stderr)
        _, build, check, run = self.calls()
        self.assertIn(str(dockerfile), build)
        self.assertEqual(build[-1], str(context))
        self.assertIn('custom:unit', build)
        self.assertIn('ODOO_BASE_IMAGE=odoo@sha256:test-only', build)
        self.assertEqual(check[-3:], ['16', '3.9.2', ''])
        self.assertIn('PYTHONPATH=/workspace/helpers:/opt/pytest-packages', check)
        self.assertIn('PYTHONPATH=/workspace/helpers:/opt/pytest-packages', run)
        self.assertIn('type=bind,source=/host/project,target=/workspace,readonly', run)

    def test_explicit_dockerfile_defaults_to_its_parent_context(self):
        dockerfile = self.root / 'custom' / 'Dockerfile'
        dockerfile.parent.mkdir()
        dockerfile.write_text('FROM example\n')
        result = self.run_runner('--dockerfile', str(dockerfile))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[1][-1], str(dockerfile.parent))

    def test_bad_inputs_fail_before_docker_runs(self):
        for args in [('--odoo-version', '21'), ('--coverage',),
                     ('--coverage-min', '80'), ('--host-repo', 'relative'),
                     ('--addon', str(self.root)), ('--addon', 'missing'),
                     ('--dockerfile', 'missing'), ('--addon',)]:
            with self.subTest(args=args):
                result = self.run_runner(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(self.calls(), [])

    def test_reports_build_and_preflight_failures_and_preserves_test_exit(self):
        for variable, code, expected in [('FAKE_BUILD_EXIT', '17', 17),
                                         ('FAKE_PREFLIGHT_EXIT', '17', 2),
                                         ('FAKE_TEST_EXIT', '17', 17)]:
            with self.subTest(variable=variable):
                if self.log.exists():
                    self.log.unlink()
                result = self.run_runner('--addon', 'example_addon', **{variable: code})
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_help_works_without_docker(self):
        result = self.run_runner('--help')
        self.assertEqual(result.returncode, 0)
        self.assertIn('--odoo-version', result.stdout)
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
