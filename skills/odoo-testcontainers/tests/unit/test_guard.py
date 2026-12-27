import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))


class GuardTests(unittest.TestCase):
    def test_database_names_are_unique_and_bounded(self):
        from lib.guard import database_name
        first = database_name('13', 'a' * 100)
        second = database_name('13', 'a' * 100)
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith('test_odoo13_'))
        self.assertLessEqual(len(first), 63)

    def test_invalid_module_rejected(self):
        from lib.guard import database_name
        with self.assertRaises(ValueError):
            database_name('13', '../../prod')

    def test_manifest_is_never_executed(self):
        from lib.guard import read_manifest
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / '__manifest__.py'
            marker = pathlib.Path(temp) / 'executed'
            path.write_text("__import__('pathlib').Path(%r).touch()" % str(marker))
            with self.assertRaises(ValueError):
                read_manifest(path)
            self.assertFalse(marker.exists())

    def test_cleanup_ownership_requires_both_labels(self):
        from lib.guard import owned_by
        self.assertTrue(owned_by({'managed-by': 'odoo-testcontainers', 'test-session': 'a' * 32}, 'a' * 32))
        self.assertFalse(owned_by({'managed-by': 'other', 'test-session': 'a' * 32}, 'a' * 32))
        self.assertFalse(owned_by({'managed-by': 'odoo-testcontainers', 'test-session': 'b' * 32}, 'a' * 32))


if __name__ == '__main__':
    unittest.main()
