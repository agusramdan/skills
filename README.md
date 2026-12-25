# Odoo Agent Skills

Agent Skills for developing, testing, and documenting Odoo addons.

## Install

Each skill is a complete directory under `skills/`. Install the directories you need in your agent's global skills directory. For agents using `.agents`, the global directory is `~/.agents/skills/`.

For a fresh global install, run this from the repository root:

```sh
mkdir -p ~/.agents/skills
cp -a skills/odoo-acceptance skills/odoo-devenv \
  skills/odoo-testcontainers skills/odoo-user-guide ~/.agents/skills/
```

Keep each directory intact so its references, scripts, and templates remain beside `SKILL.md`. Before updating a skill that already exists globally, review its local changes and sync it intentionally.

Invoke a skill through your agent's skill interface. For example, from inside the target Git worktree:

```text
$odoo-devenv setup 16
```

This creates the Odoo 16 worktree scaffold. It does not start services. See the [worktree guide](skills/odoo-devenv/references/worktree-guide.md) for setup and operations.

## Skills

| Skill | Use it for | Documentation |
|---|---|---|
| [`odoo-acceptance`](skills/odoo-acceptance/SKILL.md) | Authoring, reviewing, and approving per-addon Odoo UI acceptance cases with paired Playwright tests. Run approved cases with `odoo-testcontainers`. | [Case format](skills/odoo-acceptance/references/testcase-format.md) |
| [`odoo-devenv`](skills/odoo-devenv/SKILL.md) | Scaffolding and managing a worktree-specific Odoo development stack. Templates cover Odoo 13–20; this repository validates Odoo 16. | [Worktree guide](skills/odoo-devenv/references/worktree-guide.md) |
| [`odoo-testcontainers`](skills/odoo-testcontainers/SKILL.md) | Running isolated addon unit, integration, and acceptance tests with Docker and PostgreSQL. | [Runner guide](skills/odoo-testcontainers/README.md) |
| [`odoo-user-guide`](skills/odoo-user-guide/SKILL.md) | Writing source-grounded operational guides for an Odoo feature, addon, or repository. | — |

## Repository checks

The repository includes an `npm run check-frontmatter` script for validating skill frontmatter. GitHub Actions is configured to run it for pull requests and pushes to `main`.

## Project scope

Read [SCOPE.md](SCOPE.md) before proposing or filing a skill change. It describes the project's curation bar and links to previously rejected ideas in [`.out-of-scope/`](.out-of-scope/).
