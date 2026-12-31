# ADR-0001: Native Docker acceptance runner

The `odoo-acceptance` skill owns automated Odoo UI acceptance execution through a Node.js runner that calls the Docker CLI directly, with versioned Odoo image recipes, optional `.odoo-acceptance.yaml` settings, per-case PostgreSQL defaulting to the Odoo major minus two, and scoped cleanup of images built for each run; the former `odoo-testcontainers` acceptance command remains an automated compatibility wrapper, while manual browser sessions are removed.
