"""Odoo Testcontainers package."""

from pathlib import Path

# The source checkout keeps CLI scripts and library modules next to this package.
_source = Path(__file__).resolve().parent.parent
if (_source / 'pyproject.toml').is_file():
    __path__.append(str(_source))
