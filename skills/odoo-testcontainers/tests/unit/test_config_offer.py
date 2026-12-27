import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from odoo_testcontainers.lib.config import load_config, offer_default_config


class Terminal(io.StringIO):
    def isatty(self):
        return True


class ConfigOfferTests(unittest.TestCase):
    def test_accept_creates_requested_versions(self):
        with tempfile.TemporaryDirectory() as repo:
            output = io.StringIO()
            offer_default_config(repo, odoo_version='16', stdin=Terminal('y\n'), stderr=output)
            config = load_config(repo)
            self.assertEqual((config['odoo_version'], config['postgres_version']), ('16', '15'))
            self.assertIn('Created', output.getvalue())

    def test_decline_and_noninteractive_do_not_create(self):
        with tempfile.TemporaryDirectory() as repo:
            for stream in (Terminal('n\n'), io.StringIO('yes\n')):
                output = io.StringIO()
                offer_default_config(repo, stdin=stream, stderr=output)
                self.assertIn('not found', output.getvalue())
                self.assertFalse((Path(repo) / '.odoo-testcontainers.yaml').exists())

    def test_existing_file_and_explicit_path_not_overwritten(self):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo) / '.odoo-testcontainers.yaml'
            path.write_text('original')
            offer_default_config(repo, stdin=Terminal('y\n'), stderr=io.StringIO())
            self.assertEqual(path.read_text(), 'original')
            path.unlink()
            offer_default_config(repo, explicit='other.yaml', stdin=Terminal('y\n'), stderr=io.StringIO())
            self.assertFalse(path.exists())

    def test_race_does_not_overwrite_created_file(self):
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo) / '.odoo-testcontainers.yaml'
            class RacingInput(Terminal):
                def readline(self, *args):
                    path.write_text('other writer')
                    return 'y\n'
            output = io.StringIO()
            offer_default_config(repo, stdin=RacingInput(), stderr=output)
            self.assertEqual(path.read_text(), 'other writer')
            self.assertIn('not overwritten', output.getvalue())
