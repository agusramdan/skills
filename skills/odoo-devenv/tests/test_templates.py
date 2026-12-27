import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


class TemplateRequirementsTests(unittest.TestCase):
    def test_all_odoo_templates_install_optional_test_requirements(self):
        for version in range(13, 21):
            with self.subTest(version=version):
                dockerfile = ROOT / 'templates' / str(version) / 'Dockerfile'
                content = dockerfile.read_text()
                self.assertIn('COPY *requirements.txt /tmp/', content)
                self.assertIn('/tmp/test-requirements.txt', content)

    def test_test_requirements_are_not_scaffolded(self):
        self.assertFalse(any(ROOT.glob('templates/*/test-requirements.txt')))


if __name__ == '__main__':
    unittest.main()
