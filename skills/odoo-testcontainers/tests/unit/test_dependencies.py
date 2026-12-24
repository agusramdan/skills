import io
import pathlib
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.archive import dependency_archive


class DependencyTests(unittest.TestCase):
    def test_transitive_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for name, deps in [('target', ['local', 'base']), ('local', ['leaf']), ('leaf', []), ('unused', [])]:
                addon = root / name
                addon.mkdir()
                (addon / '__manifest__.py').write_text(repr({'depends': deps}))
            with tarfile.open(fileobj=io.BytesIO(dependency_archive(root, 'target'))) as tar:
                self.assertEqual({x.split('/')[0] for x in tar.getnames()}, {'target', 'local', 'leaf'})

    def test_addon_paths_supply_only_required_transitive_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            repo = base / 'repo'
            extra = base / 'enterprise' / 'addons'
            repo.mkdir()
            extra.mkdir(parents=True)
            target = repo / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text("{'depends': ['enterprise_dep', 'base']}")
            dependency = extra / 'enterprise_dep'
            dependency.mkdir()
            (dependency / '__manifest__.py').write_text("{'depends': ['enterprise_leaf']}")
            leaf = extra / 'enterprise_leaf'
            leaf.mkdir()
            (leaf / '__manifest__.py').write_text("{'depends': []}")
            unused = extra / 'unused'
            unused.mkdir()
            (unused / '__manifest__.py').write_text("{'depends': []}")

            with tarfile.open(fileobj=io.BytesIO(dependency_archive(repo, 'target', [extra]))) as tar:
                self.assertEqual({name.split('/')[0] for name in tar.getnames()},
                                 {'target', 'enterprise_dep', 'enterprise_leaf'})

    def test_image_provided_dependency_is_left_out_of_runtime_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            repo = base / 'repo'
            extra = base / 'enterprise' / 'addons'
            repo.mkdir()
            extra.mkdir(parents=True)
            target = repo / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text("{'depends': ['base', 'enterprise_dep']}")
            image_module = extra / 'base'
            image_module.mkdir()
            (image_module / '__manifest__.py').write_text("{'depends': ['large_image_dependency']}")
            large = image_module / 'core.py'
            large.write_bytes(b'x' * 1024 * 1024)
            external = extra / 'enterprise_dep'
            external.mkdir()
            (external / '__manifest__.py').write_text("{'depends': []}")

            archive = dependency_archive(repo, 'target', [extra], {'base'})
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                self.assertEqual({name.split('/')[0] for name in tar.getnames()},
                                 {'target', 'enterprise_dep'})

    def test_ambiguous_dependency_across_addon_paths_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            repo = base / 'repo'
            extra = base / 'enterprise' / 'addons'
            repo.mkdir()
            extra.mkdir(parents=True)
            target = repo / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text("{'depends': ['shared']}")
            for root, version in ((repo, 'repo'), (extra, 'external')):
                shared = root / 'shared'
                shared.mkdir()
                (shared / '__manifest__.py').write_text(repr({'depends': [], 'version': version}))
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                dependency_archive(repo, 'target', [extra])

    def test_ambiguous_unselected_addon_across_configured_sources_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            repo = base / 'repo'
            extra = base / 'enterprise' / 'addons'
            repo.mkdir()
            extra.mkdir(parents=True)
            target = repo / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text("{'depends': []}")
            for root in (repo, extra):
                duplicate = root / 'duplicate'
                duplicate.mkdir()
                (duplicate / '__manifest__.py').write_text("{'depends': []}")
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                dependency_archive(repo, 'target', [extra])

    def test_nested_manifest_inside_addon_is_not_discovered_as_an_addon(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            repo = base / 'repo'
            extra = base / 'enterprise' / 'addons'
            repo.mkdir()
            extra.mkdir(parents=True)
            target = repo / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text("{'depends': ['enterprise_dep']}")
            dependency = extra / 'enterprise_dep'
            dependency.mkdir()
            (dependency / '__manifest__.py').write_text("{'depends': []}")
            pos = extra / 'point_of_sale'
            nested = pos / 'tools' / 'posbox' / 'overwrite_after_init' / 'home' / 'pi' / 'odoo' / 'addons' / 'point_of_sale'
            nested.mkdir(parents=True)
            (pos / '__manifest__.py').write_text("{'depends': []}")
            (nested / '__manifest__.py').write_text("{}")

            with tarfile.open(fileobj=io.BytesIO(dependency_archive(repo, 'target', [extra]))) as tar:
                self.assertEqual({name.split('/')[0] for name in tar.getnames()}, {'target', 'enterprise_dep'})

    def test_linked_directory_makes_discovery_fail_closed(self):
        from lib.runner import discover
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text(repr({'depends': []}))
            (root / 'linked').symlink_to(target, target_is_directory=True)
            with self.assertRaises(ValueError):
                dependency_archive(root, 'target')
            with self.assertRaises(ValueError):
                discover(root, 'target')

    def test_unrelated_file_link_is_not_included_in_archive(self):
        from lib.runner import discover
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / 'target'
            target.mkdir()
            (target / '__manifest__.py').write_text(repr({'depends': []}))
            (root / 'helper.sh').write_text('test-only')
            (root / 'shortcut.sh').symlink_to(root / 'helper.sh')
            self.assertEqual(discover(root, 'target'), target)
            with tarfile.open(fileobj=io.BytesIO(dependency_archive(root, 'target'))) as tar:
                self.assertNotIn('shortcut.sh', tar.getnames())
                self.assertEqual({x.split('/')[0] for x in tar.getnames()}, {'target'})

    def test_link_inside_nested_addon_is_rejected(self):
        from lib.runner import discover
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / 'target'
            (target / 'nested').mkdir(parents=True)
            (target / '__manifest__.py').write_text(repr({'depends': []}))
            (root / 'outside.txt').write_text('test-only')
            (target / 'nested' / 'escape').symlink_to(root / 'outside.txt')
            with self.assertRaises(ValueError):
                discover(root, 'target')
            with self.assertRaises(ValueError):
                dependency_archive(root, 'target')

    def test_upgrade_keeps_baseline_only_dependency(self):
        from lib.archive import upgrade_archive
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for folder, deps in [('old', ['legacy']), ('new', [])]:
                addon = root / folder / 'target'
                addon.mkdir(parents=True)
                (addon / '__manifest__.py').write_text(repr({'depends': deps}))
            legacy = root / 'old' / 'legacy'
            legacy.mkdir()
            (legacy / '__manifest__.py').write_text(repr({'depends': []}))
            merged = upgrade_archive(dependency_archive(root / 'old', 'target'), dependency_archive(root / 'new', 'target'), 'target')
            with tarfile.open(fileobj=io.BytesIO(merged)) as tar:
                self.assertIn('legacy/__manifest__.py', tar.getnames())

    def test_upgrade_rejects_conflicting_shared_dependencies(self):
        from lib.archive import upgrade_archive
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for folder in ('old', 'new'):
                for name in ('target', 'shared'):
                    addon = root / folder / name
                    addon.mkdir(parents=True)
                    (addon / '__manifest__.py').write_text(repr({'depends': ['shared'] if name == 'target' else [], 'version': folder}))
            with self.assertRaises(ValueError):
                upgrade_archive(dependency_archive(root / 'old', 'target'), dependency_archive(root / 'new', 'target'), 'target')

    def test_traversal_error_is_propagated(self):
        from unittest.mock import patch
        def failing_walk(root, followlinks, onerror):
            onerror(PermissionError('unreadable'))
            return iter(())
        with tempfile.TemporaryDirectory() as tmp, patch('lib.archive.os.walk', failing_walk):
            with self.assertRaises(PermissionError):
                dependency_archive(tmp, 'target')

    def test_invalid_dependency_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            addon = pathlib.Path(tmp) / 'target'
            addon.mkdir()
            (addon / '__manifest__.py').write_text(repr({'depends': ['../secret']}))
            with self.assertRaises(ValueError):
                dependency_archive(tmp, 'target')
