import io
import pathlib
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.archive import addon_archive


class ArchiveTests(unittest.TestCase):
    def test_archive_size_limit(self):
        from lib.archive import BoundedArchive
        output = BoundedArchive()
        output.seek(64 * 1024 * 1024)
        with self.assertRaises(ValueError):
            output.write(b'x')

    def test_confined_archive_and_reject_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            addon = root / 'demo'
            addon.mkdir()
            (addon / '__manifest__.py').write_text('{}')
            with tarfile.open(fileobj=io.BytesIO(addon_archive(root, 'demo'))) as tar:
                self.assertEqual(tar.getnames(), ['demo', 'demo/__manifest__.py'])
                self.assertTrue(all(m.isfile() or m.isdir() for m in tar))
            fixture = root / 'outside.txt'
            fixture.write_text('fixture')
            (addon / 'escape').symlink_to(fixture)
            with self.assertRaises(ValueError):
                addon_archive(root, 'demo')
            with self.assertRaises(ValueError):
                addon_archive(root, '../demo')
