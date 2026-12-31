# Odoo Agent Skills

Agent Skills for developing, testing, and documenting Odoo addons.

The Odoo skills are maintained in the [GitHub repository](https://github.com/agusramdan/skills), under [`skills/`](https://github.com/agusramdan/skills/tree/main/skills).

## Install

Install the skills with the [`skills` CLI](https://www.skills.sh/docs/cli), which runs through `npx` and does not need a separate install. Node.js and npm are required.

### Install globally

Run this from any directory to make the skills available across projects:

```sh
npx skills add agusramdan/skills \
  --skill odoo-acceptance odoo-devenv odoo-oca-guidelines odoo-test odoo-testcontainers odoo-user-guide \
  --global
```

The CLI installs the skills for the selected agent. Add `--agent codex` to target Codex explicitly.

### Install into an Odoo project

To make the skills available only in one project, run this from the root of the Odoo project:

```sh
npx skills add agusramdan/skills \
  --skill odoo-acceptance odoo-devenv odoo-oca-guidelines odoo-test odoo-testcontainers odoo-user-guide
```

Project scope is the default. Commit the installed skill files and `skills-lock.json` in the Odoo project to share the selected versions with collaborators.

Invoke a skill through your agent's skill interface. For example, from inside the target Git worktree:

```text
$odoo-devenv setup 16
```

This creates the Odoo 16 worktree scaffold. It does not start services. See the [worktree guide](skills/odoo-devenv/references/worktree-guide.md) for setup and operations.

## Skills

| Skill | Use it for | Documentation |
|---|---|---|
| [`odoo-acceptance`](skills/odoo-acceptance/SKILL.md) | Authoring, reviewing, approving, and running per-addon Odoo UI acceptance cases with a native Docker and Playwright runner. | [Case format](skills/odoo-acceptance/references/testcase-format.md) |
| [`odoo-devenv`](skills/odoo-devenv/SKILL.md) | Scaffolding and managing a worktree-specific Odoo development stack. Templates cover Odoo 13–20; this repository validates Odoo 16. | [Worktree guide](skills/odoo-devenv/references/worktree-guide.md) |
| [`odoo-oca-guidelines`](skills/odoo-oca-guidelines/SKILL.md) | Applying OCA contribution conventions to Odoo addon code, tests, dependencies, and pull request reviews. | [Official OCA guide](https://github.com/OCA/odoo-community.org/blob/master/website/Contribution/CONTRIBUTING.rst) |
| [`odoo-test`](skills/odoo-test/SKILL.md) | Running Odoo addon installation and integration tests directly with Docker CLI and PostgreSQL, without Testcontainers. | — |
| [`odoo-testcontainers`](skills/odoo-testcontainers/SKILL.md) | Running isolated addon unit and integration tests with Docker and PostgreSQL; its acceptance command is a compatibility wrapper. | [Runner guide](skills/odoo-testcontainers/README.md) |
| [`odoo-user-guide`](skills/odoo-user-guide/SKILL.md) | Writing source-grounded operational guides for an Odoo feature, addon, or repository. | — |

## Repository checks

The repository includes an `npm run check-frontmatter` script for validating skill frontmatter. GitHub Actions is configured to run it for pull requests and pushes to `main`.

## Project scope

Read [SCOPE.md](SCOPE.md) before proposing or filing a skill change. It describes the project's curation bar and links to previously rejected ideas in [`.out-of-scope/`](.out-of-scope/).
