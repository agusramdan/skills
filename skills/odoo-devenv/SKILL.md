---
name: odoo-devenv
description: Scaffold Odoo 13–20 worktree files and manage the current worktree's Odoo development stack through odoo-ctl.sh. This repository is tested with Odoo 16; other versions are scaffold templates only.
---

# Odoo Worktree Development Environment

Use this skill to manage the Odoo development stack belonging to the active Git worktree. Invoke it as `$odoo-devenv <command> [parameters...]`; the skill runs the helper stored beside its installed `SKILL.md`. The helper and templates can live in the global skill installation, separate from the target worktree. It resolves the worktree root from the caller's current working directory with `git rev-parse --show-toplevel`.

## Before running a command

1. Resolve the active worktree root by running `git rev-parse --show-toplevel` from the task's current working directory. Use that returned path as the project root and confirm it is the intended worktree before any command that writes files or changes services. If Git cannot find a worktree from the current directory, stop and report that; do not guess from the skill's location or a folder name. The helper performs the same lookup and stops if it fails.
2. For `setup <version>`, use the matching bundle under `templates/<major>/`. Setup accepts `13`, `13.0`, through `20`, `20.0`; only Odoo 16 is validated against this repository. Other versions receive a scaffold only.
3. `setup` writes only `Dockerfile`, `compose.yaml`, `odoo.conf`, `requirements.txt`, and `.env.compose` at the active worktree root. It generates worktree-specific stack and alias names, allocates an IP and port pair from local reservations, and maps the worktree path through `findmnt` when available. It may inspect the `paseo_default` Docker network but never starts Docker services or initializes Odoo. If any target exists, the helper lists its filename and asks one `Overwrite all? [y/N]` question. Do not answer yes without the user's explicit approval; no, empty input, EOF, or non-interactive use must leave every target unchanged.
   An optional repository-root `test-requirements.txt` is installed by the generated Dockerfile when present; setup does not create it.
4. After setup, review the generated values in `.env.compose`. The helper creates this file with mode `0600`. Never print credentials or copy them into chat.
5. For stack commands, require `.env.compose`, `compose.yaml`, and `odoo.conf` at the root. Check only non-secret env values and ensure `STACK_NAME`, `STACK_ALIAS`, `PASEO_IP`, ports, and `HOST_PROJECT_PATH` are filled and unique to this worktree. The `testcontainers-config` and `acceptance-config` commands operate independently of the Odoo Compose scaffold.

The setup steps and required values are documented in [`references/worktree-guide.md`](references/worktree-guide.md). Keep the root `.env.compose` private and untracked; the bundled template files under `templates/` are tracked.

## Invoke the CLI

Before Odoo commands that start or use the stack, `odoo-ctl` syncs repositories listed in root `oca_dependencies.txt` or `dependencies.txt`. Use one repository per line: `repo-name [git-url [branch [commit]]]`; blank lines and `#` comments are ignored. The URL defaults to `https://github.com/OCA/<repo-name>.git`, and the branch defaults to the configured Odoo major plus `.0`. Both manifests are merged; conflicting entries for one repository stop the command. Checkouts and combined repository `requirements.txt` live under `.runtime/oca-dependencies/`. Their addon directories are exposed through Odoo's addons path, and repository Python requirements are installed by the generated Dockerfile.

Treat the first token after the skill name as the CLI command and pass only parameters supported by that command. Preserve argument boundaries; for `setup`, pass one version token, and for `install` and `upgrade`, pass the comma-separated addon list as one argument.

For the standard global `.agents` installation, invoke the helper from anywhere inside the target worktree with:

```bash
~/.agents/skills/odoo-devenv/odoo-ctl.sh status
```

If this skill is installed in another global location, use the sibling `odoo-ctl.sh` from that installation. Keep the shell's current directory inside the intended worktree; the helper selects the target from that directory.

Run the helper directly through its Bash shebang or prefix the command with `bash`. Do not invoke it with `sh`; the helper uses Bash array syntax.

Run the helper for stack operations so it consistently selects the current worktree's Compose environment and database. Do not use the removed root or `.paseo/` helper paths, and do not replace it with hand-written Compose commands.

```bash
~/.agents/skills/odoo-devenv/odoo-ctl.sh install addon_one,addon_two
```

## Commands

| Command | Behavior |
|---|---|
| `setup <13|13.0|...|20|20.0>` | Creates five root scaffold files from that version's template, including an automatically populated `.env.compose`. If any target exists, requires one interactive overwrite confirmation. May inspect `paseo_default`; does not start Docker services or initialize Odoo. |
| `testcontainers-config <13|13.0|...|20|20.0>` | Creates `.odoo-testcontainers.yaml` with Odoo/PostgreSQL versions and the Docker-visible worktree path from `findmnt`. Fails without changing an existing file. |
| `testcontainers-config update <13|13.0|...|20|20.0>` | Prompts to add or replace each generated config key individually. The default is to keep the current value. Requires an interactive terminal. |
| `acceptance-config` | Creates `.odoo-acceptance.yaml` with acceptance runtime, addon-path, and report defaults. It omits `postgres.version`, so the runner uses each approved case's Odoo version minus two. Fails without changing an existing file. |
| `acceptance-config update [--postgres-version 10..18]` | Prompts per managed key and updates only accepted values. PostgreSQL is offered only when an explicit version is supplied; without it the command does not add or change that key. Requires an interactive terminal. |
| `dbname` | Prints the database name derived from the worktree root directory. |
| `start` | Starts all Compose services and prints the Odoo URL. Existing database data is reused. |
| `stop` | Stops all services and preserves volumes and database data. |
| `down` | Stops the stack and deletes Compose volumes, including database data. |
| `restart` | Restarts only the `odoo` service. |
| `status` | Shows the Compose service status. |
| `init` | Initializes the database with `base,web` without demo data, then starts all services. Use for first-time initialization. |
| `install <module1,module2,...>` | Installs the comma-separated addon list, then starts all services. Pass the list as one argument. |
| `upgrade <module1,module2,...> or upgrade all` | Upgrades the comma-separated addon list or every module, then starts all services. |
| `update-list` | Refreshes the Apps list by updating `base`; use after adding addon files to the addons path. |
| `reset` | Deletes Compose volumes, then initializes the database from scratch. |
| `logs` | Follows the last 100 lines of Odoo logs. Stop following with Ctrl-C; this does not stop the stack. |

Examples:

```bash
~/.agents/skills/odoo-devenv/odoo-ctl.sh install addon_one,addon_two
~/.agents/skills/odoo-devenv/odoo-ctl.sh upgrade addon_one
~/.agents/skills/odoo-devenv/odoo-ctl.sh testcontainers-config 20
~/.agents/skills/odoo-devenv/odoo-ctl.sh testcontainers-config update 20
~/.agents/skills/odoo-devenv/odoo-ctl.sh acceptance-config
~/.agents/skills/odoo-devenv/odoo-ctl.sh acceptance-config update --postgres-version 18
```

The generated Testcontainers file uses `docker.host_repo_path` for the host-side bind source. Its default PostgreSQL major version is two below Odoo's (for example, Odoo 20 pairs with PostgreSQL 18). Keep the worktree-specific file local. To change an existing config, use the `update` form and accept only the keys you want changed; unselected values and other config sections are preserved.

## Impact and ambiguity

- Run `down` or `reset` only when the user explicitly asks for that action. First state that it deletes volumes and database data, then proceed without asking for a second confirmation.
- Run `upgrade all` only when the user clearly asks to upgrade all modules. If the module scope is unclear, ask which modules to upgrade.
- Do not infer `down`, `reset`, or `upgrade all` from vague requests such as “clean up”, “start over”, or “upgrade everything” when the intended scope is unclear. Ask first.
- Use `init` only for a first-time database initialization or when the user explicitly requests reinitialization. If the current database state is unclear, ask before initializing.

After each command, report the command run, the current worktree target, and its result. Include the URL printed by `start` or `init` when available. For errors, report the relevant output and stop before trying a different stack or modifying configuration.
