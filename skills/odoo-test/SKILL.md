---
name: odoo-test
description: Run Odoo addon installation and integration tests through the Docker CLI with PostgreSQL, without Testcontainers.
---

# Odoo Test

Use this skill when the user chooses a direct Docker CLI workflow for Odoo addon integration tests, including when Testcontainers cannot provision containers. It creates a fresh database and runs Odoo's native test runner. Use `odoo-testcontainers` when the user requests its unit, browser, acceptance, or Testcontainers workflow.

## Run an integration test

Find the repository root and the addon's technical name from its `__manifest__.py`. If the addon or selector is ambiguous, ask which one to run. Without a selector, run all tests registered for the addon. With a selector, pass it as Odoo's `--test-tags` value.

Run the bundled Bash script from the installed skill directory:

```sh
bash ~/.agents/skills/odoo-test/scripts/run_test.sh \
  --repo . --module my_addon \
  --odoo-version 20 --postgres-version 18
```

The script uses locally available Odoo and PostgreSQL images and never pulls them. By default, the PostgreSQL major version is two below the Odoo major version (for example, Odoo 20 uses PostgreSQL 18). Pass versions explicitly when matching a project setup. Odoo 13 accepts PostgreSQL 10 and later, while Odoo 20 requires PostgreSQL 16 or later, so the corresponding defaults of 11 and 18 meet those documented minimums. See the [Odoo 13 installation guide](https://www.odoo.com/documentation/13.0/administration/deployment/install.html) and [current source installation guide](https://www.odoo.com/documentation/master/administration/on_premise/source.html).

The runner verifies that Odoo installed the selected addon and reports a positive test count. It exits with an error if the addon remains uninstalled, Odoo reports zero tests, or Odoo does not emit a test summary. This catches incompatible addons and selectors that otherwise can return a successful Odoo process exit without running tests.

Use `--test-tags` for a selected class or method. For example:

```sh
bash ~/.agents/skills/odoo-test/scripts/run_test.sh \
  --repo . --module my_addon \
  --test-tags '/my_addon:TestExample.test_case'
```

The default selector is `*/<module>`, which asks Odoo to run every tagged test in that addon. If the target depends on local addons outside the standard Odoo image, pass each dependency with `--copy-addon`. Use `--addons-path` to add directories that contain those addon folders.

## Runtime behavior

The script derives unique network, container, and database names from the resolved repository directory and run ID. It creates an internal Docker network, starts PostgreSQL and the selected Odoo image, copies addon directories into Odoo with `docker cp`, waits for PostgreSQL, then installs the target addon with tests enabled. On every normal exit, including test failures and handled interrupts, it removes the containers and network created by that invocation and prints `Cleanup: complete`. A cleanup failure is reported and changes a successful test exit to failure.

Because addon files are copied through the Docker CLI, the Docker daemon does not need to bind-mount or resolve the host worktree path. Host Python and Node.js are not required. Odoo and addon test code still run inside the Odoo image, which uses Python.

The selected images must already exist in the Docker daemon. If either image is missing, the script stops before creating containers or a network and prints the matching `docker pull` command. The script does not build or pull images, so it does not add a new Odoo image on each run. It keeps shared base images in Docker's cache for reuse; disposable container writable layers and the network are removed after each run. The test network has no external connectivity. The script runs only installation and native Odoo integration tests; it does not provide unit, Selenium, browser, or acceptance modes. Review the Odoo output and exit code directly; this workflow does not create an independently verified test report.

Only run trusted addon code and images with a Docker daemon you trust.
