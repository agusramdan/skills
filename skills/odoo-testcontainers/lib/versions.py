"""Experimentally configurable Odoo and PostgreSQL major versions."""
ODOO_VERSIONS = tuple(str(version) for version in range(13, 21))
POSTGRES_VERSIONS = tuple(str(version) for version in range(10, 19))

def default_postgres(odoo_version):
    return '10' if odoo_version == '13' else '15'
