from odoo.tests.common import TransactionCase


class TestDemo(TransactionCase):
    def test_registry(self):
        self.assertTrue(self.env['res.users'].search_count([]))
