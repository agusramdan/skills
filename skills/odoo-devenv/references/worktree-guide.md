# Odoo Worktree Development Stack and Setup Templates

**Repository:** agusramdan/community-odoo-addons · Odoo 16 + Postgres 15 · **Last updated:** 2026-12-20

This guide covers the repository's Odoo 16 worktree stack and the per-version scaffolds provided by the [`odoo-devenv` skill](../SKILL.md). Odoo 13–20 templates are available; this repository is validated only with Odoo 16, so other versions are scaffolds only.

## Overview

The main project stack runs permanently (`community-odoo-addons`, ports `18169`/`18172`). Every worktree gets its own temporary stack with an isolated Compose project, alias, IP, ports, and database. When a worktree is done, its stack can be removed to free RAM.

The skill keeps a separate five-file template bundle under `templates/<major>/` for each Odoo version from 13 through 20. Setup creates root runtime files from that bundle and fills `.env.compose` with values for the active worktree.

The template bundles use this PostgreSQL mapping:

| Odoo | PostgreSQL |
|---:|---:|
| 13 | 10 |
| 14 | 12 |
| 15 | 12 |
| 16 | 15 |
| 17 | 15 |
| 18 | 15 |
| 19 | 15 |
| 20 | 16 |

## Quick start

For agent-assisted use, scaffold Odoo 16 files, review the generated `.env.compose`, then initialize:

```text
$odoo-devenv setup 16
$odoo-devenv init
```

The skill and helper can be installed globally, separately from each project. From a shell inside the intended worktree, the helper resolves the project root with `git rev-parse --show-toplevel`. If the current directory is outside a Git worktree, it stops without changing files or services. For the standard global `.agents` installation, call:

```bash
~/.agents/skills/odoo-devenv/odoo-ctl.sh init
```

`setup` creates `Dockerfile`, `compose.yaml`, `odoo.conf`, `requirements.txt`, and `.env.compose` in the active worktree root. It derives `STACK_NAME` and `STACK_ALIAS` from the worktree, chooses an IP and port pair not reserved by other worktree env files or listening local ports, and uses the host-side path reported by `findmnt` when available. It also checks the `paseo_default` network when Docker permits inspection. The Odoo 16 requirements file contains this repository's existing Python dependencies; the other version templates start without package entries and can be customized. The Dockerfile installs packages from this file and from an optional repository-root `test-requirements.txt` when present. Setup does not create `test-requirements.txt`. Setup may inspect Docker network state but does not start services or initialize Odoo. Review the generated values before running another command. The helper writes `.env.compose` with mode `0600`.

To create a local Testcontainers config from the same worktree path mapping, run `$odoo-devenv testcontainers-config <version>`. This creates `.odoo-testcontainers.yaml` with `odoo.version`, the PostgreSQL major version two below Odoo, and `docker.host_repo_path` (for example, Odoo 20 uses PostgreSQL 18). Creation fails without changing an existing config. Use `$odoo-devenv testcontainers-config update <version>` to review each managed key and choose which values to add or replace. Each prompt defaults to keeping the existing value. This update command requires an interactive terminal and preserves unrelated config sections.

To create the standalone acceptance runner config, run `$odoo-devenv acceptance-config`. It creates `.odoo-acceptance.yaml` with addon paths, timeout, log capture, cleanup, and report defaults. It omits `postgres.version`, so each approved case uses PostgreSQL two major versions below the Odoo version in its spec. Creation fails without changing an existing config. Run `$odoo-devenv acceptance-config update --postgres-version 18` to prompt for managed values and offer an explicit PostgreSQL override. Each prompt defaults to keeping the existing value. Without that option, the update does not add or change `postgres.version`; a config without that key remains case-derived. The update requires an interactive terminal and preserves unrelated config sections.

If one or more target files already exist, the helper lists their names and asks once: `Overwrite all? [y/N]`. The default is no. A no, empty answer, EOF, or non-interactive invocation makes no changes. A yes replaces all existing targets and creates missing ones.

After reviewing the generated values, the first `init` starts the stack, creates the database, and installs `base,web` without demo data. It prints the Odoo URL, normally `http://odoo-<slug>:8069` inside the ADE container.

The database name is derived automatically from the worktree folder name (the branch slug); no database-name edit is needed.

## Command reference

Before Odoo commands that start or use the stack, `odoo-ctl` reads root `oca_dependencies.txt` and `dependencies.txt`, checks out each listed repository under `.runtime/oca-dependencies/repos/`, and exposes its addon directories to Odoo. Use one repository per line as `repo-name [git-url [branch [commit]]]`; blank lines and `#` comments are ignored. The URL defaults to `https://github.com/OCA/<repo-name>.git` and the branch defaults to the configured Odoo major plus `.0`. Both files are merged, and conflicting entries for the same repository stop the command. Repository `requirements.txt` files are combined and installed by the generated Dockerfile.

| Command | Behavior |
|---|---|
| `setup <13|13.0|...|20|20.0>` | Creates five root runtime files, including `requirements.txt` and populated `.env.compose`, from the selected version bundle; may ask once before replacing existing files. |
| `testcontainers-config <version>` | Creates `.odoo-testcontainers.yaml` for the selected Odoo version and Docker-visible worktree path; refuses to overwrite. |
| `testcontainers-config update <version>` | Prompts per managed config key and updates only accepted values. |
| `acceptance-config` | Creates `.odoo-acceptance.yaml` without a PostgreSQL override. |
| `acceptance-config update [--postgres-version N]` | Prompts per managed key; offers PostgreSQL only with an explicit override and otherwise leaves it untouched. |
| `dbname` | Prints the database name derived from the worktree root directory. |
| `start` | Starts all Compose services and prints the Odoo URL. Existing database data is reused. |
| `stop` | Stops all services and preserves volumes and database data. |
| `down` | Stops the stack and deletes Compose volumes, including database data. |
| `restart` | Restarts only the `odoo` service. |
| `status` | Shows the Compose service status. |
| `init` | Initializes the database with `base,web` without demo data, then starts all services. Use for first-time initialization. |
| `install <module1,module2,...>` | Installs a comma-separated addon list, then starts all services. Pass the list as one argument. |
| `upgrade <module1,module2,...>` or `upgrade all` | Upgrades the comma-separated addon list or every module, then starts all services. |
| `update-list` | Refreshes the Apps list by updating `base`; use after adding addon files to the addons path. |
| `reset` | Deletes Compose volumes, then initializes the database from scratch. |
| `logs` | Follows the last 100 lines of Odoo logs. Stop following with Ctrl-C; this does not stop the stack. |

Daily flow:

```text
first time  : $odoo-devenv init      (~1–2 min)
leaving     : $odoo-devenv stop      (data safe)
next day    : $odoo-devenv start     (~5 s)
done for good: $odoo-devenv down     (frees RAM, deletes database volume)
```

Direct shell examples:

```bash
~/.agents/skills/odoo-devenv/odoo-ctl.sh install addon_one,addon_two
~/.agents/skills/odoo-devenv/odoo-ctl.sh upgrade addon_one
~/.agents/skills/odoo-devenv/odoo-ctl.sh acceptance-config
~/.agents/skills/odoo-devenv/odoo-ctl.sh acceptance-config update --postgres-version 18
```

The skill applies the impact rules in [`SKILL.md`](../SKILL.md): `down` and `reset` require an explicit request; ask which modules when an upgrade scope is unclear.

## Configuration files

| File | Purpose | Location |
|---|---|---|
| `~/.agents/skills/odoo-devenv/SKILL.md` | Skill invocation, preflight, CLI behavior, and impact rules. | Global skill installation |
| `~/.agents/skills/odoo-devenv/odoo-ctl.sh` | Canonical worktree stack helper. | Global skill installation |
| `~/.agents/skills/odoo-devenv/templates/<major>/` | Version-specific Dockerfile, Compose, Odoo config, Python requirements, and private-env scaffold templates for Odoo 13–20. | Global skill installation |
| `~/.agents/skills/odoo-devenv/templates/.gitignore` | Keeps the bundled `.env.compose` templates tracked in the skill source. | Global skill installation |
| `~/.agents/skills/odoo-devenv/references/worktree-guide.md` | This setup and operations guide. | Global skill installation |
| `.paseo/compose.yaml` | Parametric Odoo 16 + Postgres 15 Compose recipe. | Target worktree (tracked) |
| `.paseo/odoo.conf` | Odoo 16 configuration recipe. | Target worktree (tracked) |
| `.paseo/env.compose.example` | Example for the Paseo base stack; use `setup <version>` for a worktree scaffold. | Target worktree (tracked) |
| `.paseo/project.paseo.json` | Paseo worktree setup and teardown hooks. | Target worktree (tracked) |
| `.env.compose` | Host-specific stack values. Keep private with mode `0600`; never commit it. | Target worktree (private, untracked) |
| `compose.yaml`, `odoo.conf` at the worktree root | Runtime configuration used by Compose. | Target worktree (tracked in this repository) |

The former root and `.paseo/` `odoo-ctl.sh` entry points are removed. From a shell, call the helper in the global skill installation while your current directory is inside the target worktree.

### Directory layout

```text
Global skill installation:
~/.agents/skills/odoo-devenv/
├── SKILL.md
├── odoo-ctl.sh
├── templates/
│   ├── .gitignore     <- tracks bundled .env.compose files
│   └── 13/ ... 20/    <- one five-file bundle per Odoo major version
└── references/worktree-guide.md

Active Git worktree:
worktree/
├── .env.compose           <- private, untracked, mode 0600
├── .odoo-testcontainers.yaml <- optional local Testcontainers config
├── .odoo-acceptance.yaml     <- optional native Docker acceptance config
├── compose.yaml           <- root runtime configuration
├── odoo.conf              <- root runtime configuration
└── .paseo/                <- tracked stack recipe
    ├── compose.yaml
    ├── odoo.conf
    ├── env.compose.example
    └── project.paseo.json
```

### `.env.compose` keys

| Key | Example (worktree `approval-00001`) | Note |
|---|---|---|
| `STACK_NAME` | `approval-00001` | Unique Compose project name; never reuse the main stack's name. |
| `STACK_ALIAS` | `odoo-approval-00001` | Hostname alias inside the Paseo network. |
| `PASEO_IP` | `172.18.0.53` | First unreserved address in the worktree range. |
| `ODOO_HTTP_PORT` / `ODOO_LP_PORT` | `18269` / `18272` | First available pair in the worktree range, loopback only. |
| `HOST_PROJECT_PATH` | Derived from `findmnt` | Host path for bind mounts. |
| `DB_USER` / `DB_PASSWORD` | `odoo` / `odoo` | Optional overrides. |

## Resource isolation

The main project stack runs permanently; each worktree gets a temporary, isolated stack.

| Resource | Main project | Worktree `approval-00001` |
|---|---|---|
| Compose project | `community-odoo-addons` | `approval-00001` (`STACK_NAME`) |
| Alias | `community-odoo-addons` | `odoo-approval-00001` |
| Loopback IP | `172.18.0.52` | `172.18.0.53` |
| Ports | `18169` / `18172` | `18269` / `18272` |
| Database | Per project | `approval-00001` (automatic) |

The VPS supports about 4–5 concurrent stacks, depending on available RAM.

## Spinning up a new worktree

1. Create the worktree from your branch in the Paseo app.
2. Ensure the global `odoo-devenv` skill is installed and available to the agent.
3. From inside the new worktree, run `$odoo-devenv setup <version>`; use `16` for this repository's validated stack. Other supported versions are scaffolds only.
4. Review the automatically generated `STACK_NAME`, `STACK_ALIAS`, `PASEO_IP`, ports, and `HOST_PROJECT_PATH` in `.env.compose`. Keep the file private (`chmod 600 .env.compose`).
5. Start the first-time database with `$odoo-devenv init`.

## Git rules

- Never push without an explicit per-instance instruction from the owner. Default to a local commit only. If wording such as “push so I can handle it” is ambiguous, the owner pushes; ask first.
- Never push directly to organization `master` or `main`; use a separate branch and PR.
- The reusable stack recipe and skill are bundled with the skill source and can be installed globally. `.env.compose` contains VPS-specific paths and remains untracked in the target worktree. Root `compose.yaml` and `odoo.conf` are tracked in this repository.

## Troubleshooting

- **`.env.compose` is missing:** run `$odoo-devenv setup <version>` to create the root scaffold and generate worktree-specific values.
- **Starting a stack replaced the main project's containers:** set a unique `STACK_NAME` in `.env.compose`.
- **Port or IP already in use:** choose the next free port pair and IP.
- **Primary access:** from inside the ADE container (terminal, curl, or tests), use `http://odoo-<slug>:8069`; it resolves on the Paseo network. Browser access from Windows is secondary.
- **Browser cannot reach `http://odoo-<slug>:8069`:** the alias only resolves inside the Paseo container network. From Windows, use the loopback port via an SSH tunnel (for example `127.0.0.1:18269`) or the Paseo app preview.
- **Database corrupted:** `$odoo-devenv reset` (deletes volumes and database data).
- **Low RAM:** `$odoo-devenv down` on idle worktrees; `stop` preserves data while `down` deletes the volume.

## Production safety

- Production includes 10 rootful containers (including `addons13-v2-*`, `odoo13_app`, and `odoo13_db`); worktree development stacks must not touch them.
- Networks `caddy_net`, `ai_net`, and `monitoring` are protected from the nightly prune at 01:00 WIB.
- All development stack ports bind to `127.0.0.1` only.
