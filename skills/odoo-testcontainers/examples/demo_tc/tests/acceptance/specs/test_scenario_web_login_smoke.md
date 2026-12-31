# DEMO-TC-AC-001: Odoo login page is available after addon installation

- Addon: demo_tc
- Odoo version: 13
- Approval: Approved

## Goal
Smoke-check that the acceptance runner can install `demo_tc` and serve its Odoo database to a browser.

## Actors

| role in test | username | groups |
| --- | --- | --- |
| Anonymous browser visitor | public_visitor | base.group_public |

## Preconditions
- The acceptance runner creates a fresh database and installs `demo_tc`.

## Exploration boundaries
- Allowed: open the database login page and inspect its visible form.
- Prohibited: submit credentials or access authenticated records.

## Acceptance criteria
1. The database login page loads and displays login and password fields.

## Evidence
- The Odoo login form and both credential fields are visible in the browser.
