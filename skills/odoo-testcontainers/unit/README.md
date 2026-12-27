# Isolated unit test helpers

These helpers are bundled with `odoo-testcontainers` for isolated Odoo addon tests without PostgreSQL, a registry, or an Odoo server. They were designed for Odoo 13; verify mocked APIs against other Odoo versions. The examples use both `unittest` / `unittest.mock` and pytest.

## Install and run

For local development of these bundled examples, use a Python environment with pytest installed:

```sh
python -m pip install -r requirements.txt
python scripts/run_tests.py
python scripts/run_tests.py -- examples/test_pure.py
```

The runner defaults to all examples, invokes pytest, and installs the database/network guard before pytest imports tests. A missing pytest or failed test produces a nonzero exit code. See [isolation](references/isolation.md) for scope and limitations. Run only trusted code: this guard is a testing aid, not a security sandbox.

## Contents and limitations

`scripts/mock_odoo.py` supplies MockOdooEnv, MockModel, MockRecordset, MockFactory and a scoped Odoo import shim. Examples cover model, wizard, controller, cron, approval and API. `templates/` contains a starting point. These are intentionally small, fail-fast doubles, not Odoo: no database, computed fields, record rules, transactions, field descriptors, onchange, route dispatch or real ORM behavior. Validate those separately with Odoo integration tests. Adapt code imports and mock contracts to the addon being tested.

## License

GNU Lesser General Public License version 3.0 only (LGPL-3.0-only). See [LICENSE](LICENSE). Third-party dependencies retain their own licenses.

## Unit tests for each addon

Keep unit tests with their addon in `<addon>/tests/unit/`, with files named `test_*.py`. Run from any directory using the skill's runner:

```sh
sh ~/.agents/skills/odoo-testcontainers/unit/scripts/run_tests_in_docker.sh --addon /path/to/my_addon
```

The runner adds its own `scripts/` directory to the Python path, so tests can import `mock_odoo`. It sets the pytest root to the unit directory, restricts conftest discovery above it, and selects importlib mode. See [addon layout](references/addon-layout.md) for an example and collection limitations. The default command without `--addon` still runs the packaged examples.

## Testcontainers unit mode

From the repository root, run a selected addon through Testcontainers:

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_approval --mode unit --odoo-version 16 \
  --coverage --coverage-min 80 --trust-addons
```

Successful execution remains `UNKNOWN_ERROR`; when addons are trusted, the
summary can include provisional results and observed coverage from test logs.
Use the Testcontainers configuration to enable captured logs. Only the target
addon and its local dependencies are uploaded.

## Direct Docker runner

From the repository root, run an addon's isolated tests with a selected Odoo
version. Odoo 13 is the default; versions 14-20 are experimental and require
a compatible image and addon dependencies.

```sh
sh ~/.agents/skills/odoo-testcontainers/unit/scripts/run_tests_in_docker.sh \
  --odoo-version 16 --addon amr_approval

sh ~/.agents/skills/odoo-testcontainers/unit/scripts/run_tests_in_docker.sh \
  --odoo-version 16 --coverage --coverage-min 80 --addon amr_approval
```

The runner uses the globally installed skill's shared Odoo Dockerfile for the
chosen version, which also serves integration mode. It prepares a temporary
build context from the repository requirements and global skill assets. The
direct Docker runner accepts a custom Dockerfile for a project-local skill
installation; with a global installation, use `scripts/run_test.sh` for custom
Dockerfiles. An explicitly selected Dockerfile's parent is the default context.
Supply `--python-version X.Y.Z` to require an
exact interpreter version; otherwise Odoo 13 requires 3.7.3 and versions 14-20
require at least Python 3.8. The selected image must supply pytest, coverage
when requested, and the addon's dependencies. Its base image and dependencies
must be verified before treating results as a gate. Use `--base-image` to pin
the skill Dockerfile's base to a verified image digest; a custom Dockerfile must
also declare `ARG ODOO_BASE_IMAGE` to accept that override.

If Docker runs on another host or behind a socket mounted into a container,
pass `--host-repo PATH` with the repository's absolute path on the Docker
daemon host. The runner mounts that path read-only at `/workspace`; make sure
it identifies the same checkout. `--pythonpath` sets container paths needed by
project imports. If using the skill's Dockerfile, include
`/opt/pytest-packages` in that value. The image build and test containers request
a 512 MiB memory limit; the test container has no network. Use `--help` for environment-variable
alternatives. The runner does not read `.odoo-testcontainers.yaml`; pass the
version explicitly when it differs from 13.
