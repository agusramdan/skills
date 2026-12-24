from odoo.tests.common import TransactionCase, tagged


class TestNative(TransactionCase):
    def test_success(self):
        partner = self.env['res.partner'].create({'name': 'Service Test Partner'})
        self.assertEqual(partner.name, 'Service Test Partner')


@tagged('-standard', 'tc_controlled_failure')
class TestNativeFailure(TransactionCase):
    def test_failure(self):
        self.fail('Controlled failure for runner verification')
