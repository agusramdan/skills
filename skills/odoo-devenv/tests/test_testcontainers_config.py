import os
import pathlib
import pty
import select
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
HELPER = ROOT / 'odoo-ctl.sh'


class TestcontainersConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.temp.name)
        self.repo = self.base / "worktree's checkout"
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        self.bash_env = self.base / 'bash-env'
        self.bash_env.write_text(
            'findmnt() {\n'
            '  case "$*" in\n'
            '    *TARGET*) printf "%s\\n" "$FAKE_MOUNT_TARGET" ;;\n'
            '    *SOURCE*) printf "/dev/mock[%s]\\n" "$FAKE_HOST_ROOT" ;;\n'
            '    *) return 1 ;;\n'
            '  esac\n'
            '}\n'
        )
        self.host_path = "/docker-worktrees/worktree's checkout"

    def tearDown(self):
        self.temp.cleanup()

    def run_helper(self, *args, input_text=None, mount_target=None):
        env = os.environ.copy()
        env['BASH_ENV'] = str(self.bash_env)
        env['FAKE_MOUNT_TARGET'] = str(mount_target or self.base)
        env['FAKE_HOST_ROOT'] = '/docker-worktrees'
        return subprocess.run(
            ['bash', str(HELPER), *args], cwd=self.repo, env=env,
            input=input_text, capture_output=True, text=True,
        )

    def run_helper_tty(self, *args, answers):
        env = os.environ.copy()
        env['BASH_ENV'] = str(self.bash_env)
        env['FAKE_MOUNT_TARGET'] = str(self.base)
        env['FAKE_HOST_ROOT'] = '/docker-worktrees'
        master, slave = pty.openpty()
        process = subprocess.Popen(
            ['bash', str(HELPER), *args], cwd=self.repo, env=env,
            stdin=slave, stdout=slave, stderr=slave,
        )
        os.close(slave)
        output = bytearray()
        sent = 0
        try:
            while process.poll() is None:
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    try:
                        output.extend(os.read(master, 4096))
                    except OSError:
                        break
                prompt_count = output.count(b'[y/N]')
                while sent < min(prompt_count, len(answers)):
                    os.write(master, (answers[sent] + '\n').encode())
                    sent += 1
            while True:
                ready, _, _ = select.select([master], [], [], 0)
                if not ready:
                    break
                try:
                    output.extend(os.read(master, 4096))
                except OSError:
                    break
            return process.wait(), output.decode(errors='replace')
        finally:
            os.close(master)

    def test_create_generates_worktree_config_with_version_defaults(self):
        result = self.run_helper('testcontainers-config', '20')
        config = self.repo / '.odoo-testcontainers.yaml'
        yaml_host_path = self.host_path.replace("'", "''")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            config.read_text(),
            'odoo:\n  version: "20"\npostgres:\n  version: "18"\n'
            f"docker:\n  host_repo_path: '{yaml_host_path}'\n",
        )
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)

    def test_create_uses_postgres_two_versions_below_odoo(self):
        result = self.run_helper('testcontainers-config', '13')
        config = self.repo / '.odoo-testcontainers.yaml'
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('version: "13"\npostgres:\n  version: "11"', config.read_text())

    def test_create_refuses_to_overwrite_existing_config(self):
        config = self.repo / '.odoo-testcontainers.yaml'
        config.write_text('testing:\n  timeout_seconds: 40\n')
        result = self.run_helper('testcontainers-config', '20')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(config.read_text(), 'testing:\n  timeout_seconds: 40\n')

    def test_create_maps_worktree_when_findmnt_mount_target_is_root(self):
        result = self.run_helper('testcontainers-config', '16', mount_target='/')
        config = self.repo / '.odoo-testcontainers.yaml'
        expected_path = '/docker-worktrees/' + str(self.repo).lstrip('/')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            f"host_repo_path: '{expected_path.replace(chr(39), chr(39) * 2)}'",
            config.read_text(),
        )

    def test_update_changes_only_accepted_managed_keys(self):
        config = self.repo / '.odoo-testcontainers.yaml'
        yaml_host_path = self.host_path.replace("'", "''")
        config.write_text(
            'odoo:\n  version: "16"\n  addons_paths: []\n'
            'postgres:\n  version: "14"\n'
            'testing:\n  timeout_seconds: 50\n'
        )
        result, output = self.run_helper_tty(
            'testcontainers-config', 'update', '20', answers=['y', 'n', 'y'],
        )
        self.assertEqual(result, 0, output)
        updated = config.read_text()
        self.assertIn('  version: "20"', updated)
        self.assertIn('  addons_paths: []', updated)
        self.assertIn('postgres:\n  version: "14"', updated)
        self.assertIn(
            f"docker:\n  host_repo_path: '{yaml_host_path}'", updated,
        )
        self.assertIn('timeout_seconds: 50', updated)

    def test_noninteractive_update_leaves_existing_config_unchanged(self):
        config = self.repo / '.odoo-testcontainers.yaml'
        original = 'odoo:\n  version: "16"\n'
        config.write_text(original)
        result = self.run_helper('testcontainers-config', 'update', '20')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('interactive terminal', result.stderr)
        self.assertEqual(config.read_text(), original)

    def test_acceptance_config_create_omits_postgres_override(self):
        result = self.run_helper('acceptance-config')
        config = self.repo / '.odoo-acceptance.yaml'
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            config.read_text(),
            'odoo:\n  addons_paths: []\n'
            'testing:\n  timeout_seconds: 900\n  capture_logs: false\n'
            '  keep_on_failure: false\n  check_cleanup: true\n'
            'reports:\n  directory: .runtime/test-results\n',
        )
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)

    def test_acceptance_config_create_refuses_to_overwrite(self):
        config = self.repo / '.odoo-acceptance.yaml'
        original = 'testing:\n  timeout_seconds: 17\n'
        config.write_text(original)
        result = self.run_helper('acceptance-config')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(config.read_text(), original)

    def test_acceptance_update_prompts_per_key_and_adds_only_requested_postgres(self):
        config = self.repo / '.odoo-acceptance.yaml'
        original = (
            'odoo:\n  addons_paths:\n    - ../extra-addons\n'
            'testing:\n  timeout_seconds: 120\n  capture_logs: false\n'
            '  keep_on_failure: false\n  check_cleanup: true\n'
            'reports:\n  directory: .runtime/test-results\n'
        )
        config.write_text(original)
        result, output = self.run_helper_tty(
            'acceptance-config', 'update', '--postgres-version', '18',
            answers=['n', 'n', 'n', 'n', 'n', 'n', 'y'],
        )
        self.assertEqual(result, 0, output)
        self.assertIn('odoo:\n  addons_paths:\n    - ../extra-addons', config.read_text())
        self.assertIn('timeout_seconds: 120', config.read_text())
        self.assertIn('postgres:\n  version: "18"', config.read_text())

    def test_acceptance_update_without_postgres_option_leaves_case_default(self):
        config = self.repo / '.odoo-acceptance.yaml'
        original = 'odoo:\n  addons_paths: []\n'
        config.write_text(original)
        result, output = self.run_helper_tty(
            'acceptance-config', 'update', answers=['n', 'n', 'n', 'n', 'n', 'n'],
        )
        self.assertEqual(result, 0, output)
        self.assertEqual(config.read_text(), original)
        self.assertNotIn('postgres:', config.read_text())


if __name__ == '__main__':
    unittest.main()
