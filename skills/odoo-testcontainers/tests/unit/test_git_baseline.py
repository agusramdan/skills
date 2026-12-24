import io
import contextlib
import json
import pathlib
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.archive import git_dependency_archive, upgrade_archive, dependency_archive


class GitBaselineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = pathlib.Path(self.temporary.name)
        self.git('init', '-q')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        for name, depends in [('demo', ['dependency']), ('dependency', ['base'])]:
            addon = self.repo / 'addons' / name
            addon.mkdir(parents=True)
            (addon / '__manifest__.py').write_text(repr({'name': name, 'depends': depends}))
            (addon / 'data.txt').write_text('baseline-' + name)
        self.git('add', '.')
        self.git('commit', '-qm', 'baseline')
        self.commit = self.git('rev-parse', 'HEAD').strip()
        self.git('tag', 'baseline-v1')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)

    def test_commit_and_tag_use_committed_dependencies_not_worktree(self):
        (self.repo / 'addons/demo/data.txt').write_text('uncommitted change')
        (self.repo / 'addons/demo/untracked.txt').write_text('untracked')
        for revision in ('baseline-v1', self.commit):
            with self.subTest(revision=revision):
                commit, data = git_dependency_archive(self.repo, revision, 'demo')
                self.assertEqual(commit, self.commit)
                with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                    self.assertEqual(archive.extractfile('demo/data.txt').read(), b'baseline-demo')
                    self.assertEqual(archive.extractfile('dependency/data.txt').read(), b'baseline-dependency')
                    self.assertNotIn('demo/untracked.txt', archive.getnames())
                with self.assertRaisesRegex(ValueError, 'conflicting baseline dependency'):
                    (self.repo / 'addons/dependency/data.txt').write_text('changed dependency')
                    upgrade_archive(data, dependency_archive(self.repo, 'demo'), 'demo')

    def test_repository_subdirectory_limits_discovery(self):
        commit, data = git_dependency_archive(self.repo / 'addons', self.commit, 'demo')
        self.assertEqual(commit, self.commit)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            self.assertIn('dependency/__manifest__.py', archive.getnames())

    def test_missing_revision_and_symlink_are_rejected(self):
        with self.assertRaises(ValueError):
            git_dependency_archive(self.repo, '--bad', 'demo')
        with self.assertRaises(ValueError):
            git_dependency_archive(self.repo, 'missing-revision', 'demo')
        (self.repo / 'addons/demo/link').symlink_to('data.txt')
        self.git('add', 'addons/demo/link')
        self.git('commit', '-qm', 'link')
        with self.assertRaises(ValueError):
            git_dependency_archive(self.repo, 'HEAD', 'demo')

    def test_cli_upgrade_accepts_git_baseline_without_changing_checkout(self):
        from odoo_testcontainers.scripts import run_test
        argv = ['run_test', '--repo', str(self.repo), '--module', 'demo', '--mode', 'upgrade',
                '--baseline-git', 'baseline-v1', '--dry-run']
        before = self.git('status', '--porcelain')
        with patch.object(sys, 'argv', argv), patch.object(run_test, 'doctor', return_value={'ok': True}), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(run_test.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {'status': 'NOT_RUN'})
        self.assertEqual(self.git('status', '--porcelain'), before)

    def test_report_includes_immutable_baseline_commit(self):
        from odoo_testcontainers.lib.reporter import safe_summary
        summary = safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR',
                                'baseline_git_commit': self.commit})
        self.assertEqual(summary['baseline_git_commit'], self.commit)


if __name__ == '__main__':
    unittest.main()
