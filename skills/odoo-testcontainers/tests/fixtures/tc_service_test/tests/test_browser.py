from odoo.exceptions import AccessError
from odoo.tests.common import HttpCase, tagged


@tagged('-at_install', 'post_install')
class TestBrowser(HttpCase):
    def test_portal_create_denied_orm(self):
        portal = self.env['res.users'].create({
            'name': 'Service Test Portal',
            'login': 'tc_service_portal',
            'groups_id': [(6, 0, [self.env.ref('base.group_portal').id])],
        })
        with self.assertRaises(AccessError):
            self.env['tc.service.record'].with_user(portal).create({
                'name': 'Forbidden Service Record',
            })

    def test_authenticated_web_client(self):
        self.env['res.users'].create({
            'name': 'Service Test User',
            'login': 'tc_service_user',
            'password': 'tc_service_user',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        action = self.env.ref('tc_service_test.tc_service_record_action')
        self.browser_js('/web#action=%s' % action.id, """
            function wait(selector, callback) {
                var timer = setInterval(function () {
                    var element = document.querySelector(selector);
                    if (element) { clearInterval(timer); callback(element); }
                }, 100);
            }
            wait('.o_list_button_add', function (button) {
                button.click();
                wait('.o_form_view input[name="name"]', function (input) {
                    input.value = 'Browser Service Record';
                    input.dispatchEvent(new Event('input', {bubbles: true}));
                    input.dispatchEvent(new Event('change', {bubbles: true}));
                    document.querySelector('.o_form_button_save').click();
                    wait('.o_form_view.o_form_readonly', function () {
                        console.log('test successful');
                    });
                });
            });
        """, login='tc_service_user', timeout=60)
        self.env.invalidate_all()
        self.assertEqual(self.env['tc.service.record'].search_count([
            ('name', '=', 'Browser Service Record'),
        ]), 1)
