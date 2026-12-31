# Changelog

## Unreleased

- Replace the Python CLI and Docker orchestration with Node.js 22.22+ and Testcontainers for Node; retain Python only inside Odoo and addon-test runtimes.
- Generate the CLI image from a locked npm dependency set and add Node coverage for daemon-visible worktree bind preflight and core runner behavior.
- Detect and forward the daemon-visible socket for rootless Docker without extra per-repository configuration.
- Add an explicit direct-Docker fallback with repository-derived, per-run resource names and scoped cleanup.
- Name primary, bootstrap, and acceptance networks with the repository-derived run prefix used by the fallback.
- Default PostgreSQL to two major versions below Odoo across the native runner, Docker fallback, and generated Testcontainers config.
- Use one shared unit/integration Dockerfile and one browser Dockerfile per Odoo version from 13 through 20.
- Read configured addon roots from `odoo.addons_paths` and package only target addons and their local dependency closure for Python and Node acceptance modes.
- Default reports to `.runtime/test-results` and expose `--report-dir` in doctor; keep the legacy `.test-results` root available.
- Add an addon-scoped Playwright acceptance runner with paired Markdown/TypeScript cases, per-case databases, and trace artifacts.
- Move acceptance cases into per-addon `specs/`, `tests/`, and `fixtures/` directories; replace Python acceptance orchestration and seeding with Node.
- Separate acceptance authoring and approval from execution with the `odoo-acceptance` skill.
- Delegate automated acceptance runs to `odoo-acceptance`, which owns its Docker CLI runner, configuration, versioned Odoo recipes, and scoped image cleanup.

- Add unit mode and default Dockerfiles for unit, integration, and native browser tests.
- Add optional separate Selenium Remote and pytest containers.
- Accept a local Git revision as an upgrade baseline and report its resolved commit.
- Make doctor mode-aware and include its checks in blocked runner results.
- Report sanitized infrastructure diagnostics and distinguish observed pytest results from runtime failures.
- Expand the usage guide and document verification and cleanup limits.

## 0.1.0 (experimental)

- Package the existing standalone runner and doctor as Python CLI entry points.
- Document agent discovery, installation and current limitations.
- Runner remains incomplete and must not be used as a test gate.
