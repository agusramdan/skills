from odoo import fields, models


class TcServiceRecord(models.Model):
    _name = 'tc.service.record'
    _description = 'Service Test Record'

    name = fields.Char(required=True)
