---
name: odoo-acceptance
description: Author, review, approve, and run per-addon Odoo UI acceptance cases with Playwright and native Docker.
---

# Odoo Acceptance

Use this skill to author, review, approve, and run addon-scoped Odoo UI acceptance cases. It may be installed globally at `~/.agents/skills/odoo-acceptance`; keep its references, versioned image recipes, and runner with that installation. Acceptance cases belong in the target repository under the selected addon's `tests/acceptance/` directory. Resolve the target root with `git rev-parse --show-toplevel` from the task's current working directory; if Git cannot find a worktree, stop and ask for the target repository.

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

## Run approved cases

Run only cases with `Approval: Approved`. The standalone runner uses Node.js and the Docker CLI on the host; Odoo runs inside its normal Python image. It does not depend on Testcontainers or mount the repository into containers.

```sh
node ~/.agents/skills/odoo-acceptance/scripts/run_acceptance.mjs \
  --repo . --module my_addon --list-cases

node ~/.agents/skills/odoo-acceptance/scripts/run_acceptance.mjs \
  --repo . --module my_addon --case customer_invoice_flow
```

Run all runnable slugs sequentially, one runner invocation per case. Each run creates a fresh PostgreSQL database, installs the addon, starts Odoo and Playwright on an internal Docker network, invokes the optional Node fixture, and executes the paired Playwright test. Reports are written under `.runtime/test-results/<run-id>/`. The `odoo-testcontainers` acceptance command remains as a compatibility wrapper and forwards automated runs to this runner. Acceptance execution is automated Playwright only; it does not create a manual browser session or expose generated credentials in the terminal.

## Configuration and cleanup

`.odoo-acceptance.yaml` is optional. Without a PostgreSQL override, the runner uses the Odoo major version from the approved case minus two (Odoo 20 uses PostgreSQL 18). The PostgreSQL image must already be available to the Docker daemon. The runner does not read or migrate `.odoo-testcontainers.yaml`.

```yaml
odoo:
  addons_paths: []
testing:
  timeout_seconds: 900
  capture_logs: false
  keep_on_failure: false
  check_cleanup: true
reports:
  directory: .runtime/test-results
```

`postgres.version` is optional. CLI options override config: `--postgres-version`, `--timeout`, `--report-dir`, and `--capture-logs`. Use `--trust-addons` only when addon code, images, and the daemon are trusted; it allows observed Playwright success to return `PASS` but does not verify loaded code or output independently.

Create the config from a worktree with the `odoo-devenv` helper:

```sh
~/.agents/skills/odoo-devenv/odoo-ctl.sh acceptance-config
~/.agents/skills/odoo-devenv/odoo-ctl.sh acceptance-config update --postgres-version 18
```

Creation is create-only. `update` prompts per managed key and keeps the current value by default. It offers `postgres.version` only when `--postgres-version N` is supplied; without that option it does not add or change the key. A config without `postgres.version` remains case-derived. Use `--odoo-image` or `--playwright-image` to select an existing local image. Otherwise the runner builds uniquely tagged Odoo and Playwright images and removes those run-built tags during cleanup. Shared base images and Docker build cache stay. With `keep_on_failure: true`, failed runs retain containers and network for inspection; run-built image tags are still removed.

The skill owns versioned Odoo image recipes for Odoo 13–20 under `dockerfiles/`. The addon supplies its Playwright Dockerfile and dependencies. Image builds use project `requirements.txt`, optional `test-requirements.txt`, and synced OCA dependency requirements when present. Addon sources are copied with `docker cp`; the Docker daemon does not need a host-visible worktree mount.

Each run writes `summary.json` and safe Playwright artifacts under its run directory. Successful Playwright output is provisional unless `--trust-addons` is supplied. Inspect `result`, `provisional_evidence`, `diagnostic`, and `cleanup` together; addon-controlled test output cannot establish a result against hostile code.
