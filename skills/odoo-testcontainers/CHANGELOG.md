# Changelog

## Unreleased

- Use one shared unit/integration Dockerfile and one browser Dockerfile per Odoo version from 13 through 20.
- Read configured addon roots from `odoo.addons_paths` and package only target addons and their local dependency closure for Python and Node acceptance modes.
- Default reports to `.runtime/test-results` and expose `--report-dir` in doctor; keep the legacy `.test-results` root available.
- Add an addon-scoped Playwright acceptance runner with paired Markdown/TypeScript cases, per-case databases, and trace artifacts.
- Move acceptance cases into per-addon `specs/`, `tests/`, and `fixtures/` directories; replace Python acceptance orchestration and seeding with Node.
- Separate acceptance authoring and approval from execution with the `odoo-acceptance` skill.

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
