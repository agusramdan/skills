import ast
from pathlib import Path
import unittest


FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures' / 'tc_service_test'


class FixtureAddonTest(unittest.TestCase):
    def test_addon_declares_web_and_imports_browser_tests(self):
        manifest = ast.literal_eval((FIXTURE / '__manifest__.py').read_text())
        self.assertIn('web', manifest['depends'])
        self.assertIn('test_browser', (FIXTURE / 'tests' / '__init__.py').read_text())
        browser = ast.parse((FIXTURE / 'tests' / 'test_browser.py').read_text())
        self.assertTrue(any(isinstance(node, ast.ClassDef) and node.name == 'TestBrowser' for node in browser.body))

    def test_fixture_exercises_form_save_and_permissions(self):
        browser = (FIXTURE / 'tests' / 'test_browser.py').read_text()
        self.assertIn('tc.service.record', browser)
        self.assertIn("with_user(portal).create({", browser)
        self.assertIn('AccessError', browser)
        self.assertIn('o_form_button_save', browser)
        self.assertIn('search_count', browser)
        manifest = ast.literal_eval((FIXTURE / '__manifest__.py').read_text())
        self.assertIn('security/ir.model.access.csv', manifest['data'])
        self.assertIn('views/tc_service_record_views.xml', manifest['data'])
