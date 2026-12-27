# Odoo acceptance testcase format

Use one Markdown file for one business journey. Store it at `<addon>/tests/acceptance/specs/test_scenario_<slug>.md`; store the matching Playwright implementation at `<addon>/tests/acceptance/tests/test_scenario_<slug>.ts`.

```markdown
# <Case title>

- Case ID: <stable addon-scoped ID>
- Addon / Odoo version: <technical name> / <major version>
- References: <requirement or issue links, if available>
- Approval: Draft | Approved

## Goal and actor
...

## Preconditions
...

## Exploration boundaries
...

## Acceptance criteria
1. ...

## Evidence and reporting
For each criterion, identify the visible result or record identifier that proves it. Name useful screenshots or traces and their storage location. Never include credentials or unrelated personal data.
```

Describe the required starting database state. Keep the fixture implementation under `tests/acceptance/fixtures/`; have the Node runner invoke it against a disposable Odoo database. Never use production data. Give test data a unique run marker and remove it by dropping the disposable database after evidence is collected.
