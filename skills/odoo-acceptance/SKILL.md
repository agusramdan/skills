---
name: odoo-acceptance
description: Author, review, and approve per-addon Odoo UI acceptance specifications and their Playwright implementations.
---

# Odoo Acceptance

Use this skill only to author, review, and approve acceptance cases. It may be installed globally at `~/.agents/skills/odoo-acceptance`; keep its references and helper scripts with that installation. Acceptance cases belong in the target repository under the selected addon's `tests/acceptance/` directory. Resolve the target root with `git rev-parse --show-toplevel` from the task's current working directory; if Git cannot find a worktree, stop and ask for the target repository. Run cases with `odoo-testcontainers`.

Each addon owns its acceptance files:

```text
<addon>/tests/acceptance/
├── specs/test_scenario_<slug>.md
├── tests/test_scenario_<slug>.ts
├── fixtures/<fixture>.mjs        # optional, declared by the spec
├── playwright.config.ts
└── package.json
```

The Markdown specification is the source of truth. Its slug matches the TypeScript test. A case is runnable only when its approval status is `Approved` and the paired TypeScript file exists.

## Author a case

Write one business journey per file. Include:

- Case ID, addon, Odoo version, and relevant requirement or issue references.
- Goal and observable acceptance criteria.
- UI actors, preconditions, and exploration boundaries.
- An optional fixture path when setup requires addon-specific data.
- Evidence needed to assess each criterion.

List only users that log into or act in the UI in the actor table. Users created only as business data belong in Preconditions. The fixture is responsible for creating actor users and assigning their groups. The runner creates a unique random password for each actor on every run and passes credentials to the test runtime; never put passwords or credentials in Markdown, TypeScript, fixture output, or reports.

Use this template:

```markdown
# <Case ID>: <business outcome>

- Addon: <technical addon name>
- Odoo version: <supported version>
- Approval: Draft
- Fixture: fixtures/seed_<slug>.mjs  <!-- omit when no fixture is needed -->

## Goal
<Business outcome>

## Actors

| role in test | username | groups |
| --- | --- | --- |
| <role> | <login> | <group xml IDs or names> |

## Preconditions
- <Required company, configuration, or business data>

## Exploration boundaries
- Allowed: <actions and records>
- Prohibited: <actions and records>

## Acceptance criteria
1. <Observable result in the UI or business state>

## Evidence
- <Visible identifier or state for each criterion>
```

The fixture line is optional. If present, its path is relative to the addon's `tests/acceptance/` directory and must resolve inside `fixtures/`. Use a Node.js fixture that prepares preconditions through Odoo's supported interfaces. Do not put actor passwords in fixture source.

When the test needs fixture-created identifiers, the fixture may print one `ACCEPTANCE_METADATA=<JSON object>` line. The runner forwards that object as `ACCEPTANCE_METADATA_JSON` to the paired test. Do not include credentials in fixture metadata.

## Review and approval

Check that the criteria are independently observable, the actors match the journey, Preconditions contain data-only users, and the fixture only prepares stated preconditions. Check the paired TypeScript test against every criterion and boundary. Prefer accessible roles, labels, and visible text. Keep UI actions in the test and setup in the fixture.

Only a human may change `Approval: Draft` to `Approval: Approved`. Review every generated or repaired specification before approval. A healer may update the TypeScript implementation but must not weaken approved criteria or silently change fixture behavior.

The Playwright config must write its JSON report to `test-results/report.json` and its output artifacts to `test-results/artifacts`. Set `use.trace` to `retain-on-failure`. The runner strips generated passwords from saved trace ZIPs before storing the artifacts and requires a trace when a test assertion fails. Never copy credentials into chat or reports.
