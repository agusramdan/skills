import pathlib
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from lib.image_addons import image_addon_names


class ImageAddonTests(unittest.TestCase):
    def test_inspects_standard_image_addon_paths_without_network(self):
        calls = {}

        class Probe:
            attrs = {'Image': 'sha256:' + '1' * 64}

            def start(self):
                calls['started'] = True

            def wait(self, timeout):
                calls['timeout'] = timeout
                return {'StatusCode': 0}

            def logs(self, stdout=True, stderr=True):
                return b'["base", "mail"]\n'

            def remove(self, force=False):
                calls['removed'] = force

        class Containers:
            def create(self, image, **kwargs):
                calls['image'] = image
                calls['kwargs'] = kwargs
                return Probe()

        client = SimpleNamespace(
            images=SimpleNamespace(get=lambda image: SimpleNamespace(id='sha256:' + '1' * 64)),
            containers=Containers(),
        )

        names = image_addon_names(client, 'odoo:16.0', '16', {'managed-by': 'odoo-testcontainers'})

        self.assertEqual(names, {'base', 'mail'})
        self.assertTrue(calls['started'])
        self.assertTrue(calls['removed'])
        self.assertEqual(calls['timeout'], 60)
        self.assertEqual(calls['kwargs']['network_mode'], 'none')
        self.assertTrue(calls['kwargs']['read_only'])
        self.assertEqual(calls['kwargs']['entrypoint'], ['python3'])


if __name__ == '__main__':
    unittest.main()
