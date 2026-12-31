# Odoo Testcontainers

This experimental skill runs selected Odoo addon checks in disposable Docker containers. It supports isolated Python unit tests, Odoo installation and native integration tests, upgrades, Odoo `HttpCase` browser tests, and pytest tests using a separate Selenium Remote server. The `odoo-acceptance` skill owns addon-scoped Playwright acceptance runs. Use `/odoo-testcontainers <unit|integration> <addon> [selector]` for this skill's test workflow.

Successful execution currently returns `UNKNOWN_ERROR` and exit code 1 because the runner cannot independently verify the origins and behavior of all loaded addon code. Its reports are diagnostic evidence and cannot establish a passing test gate. Read [SKILL.md](SKILL.md) for the verification, cleanup, and trust boundaries.

## Requirements and setup

- Bash, the Docker CLI, a local Unix-socket Docker Engine, and enough disk and memory for the selected images. The runner checks for at least 1 GiB of available disk and memory. The CLI image supplies Node.js 22.22 or later and Testcontainers for Node; unit and integration shell launchers need no host Python or Node.js. The legacy acceptance wrapper needs host Node.js and delegates to the separately installed `odoo-acceptance` skill.
- Trusted addon code, dependencies, Dockerfiles, images, and Docker daemon. Docker access is privileged and the containers do not provide a security boundary for hostile code.
- The global skill installation at `~/.agents/skills/odoo-testcontainers` contains the versioned Dockerfiles, unit runner, mock helpers and example requirements. The selected repository supplies the addon, project configuration, and `requirements.txt` used by default image builds; a root `test-requirements.txt` is included when present.
- Odoo 13 with PostgreSQL 10 has historical test evidence. Odoo 16 unit mode has been exercised; Odoo 14–20 and their other version-specific combinations remain experimental. PostgreSQL is required for every mode except `unit`. The selected PostgreSQL image must already exist. `install` and `upgrade` also require the selected local Odoo image unless `--dockerfile` is supplied.
- Default Dockerfiles use a temporary build context populated with the selected repository's `requirements.txt`, its optional `test-requirements.txt`, and the globally installed skill assets. Custom Dockerfiles use the Dockerfile's parent directory by default; unit mode accepts `--build-context` for the requirements source. A build can access its context and the network. Built images remain in Docker's image cache.

The shell launchers `run_test.sh`, `doctor.sh`, and `list_sessions.sh` first use the runner image to verify that Docker can bind and read the repository path. The probe is short-lived, read-only, and has no network. Set `docker.host_repo_path` in `.odoo-testcontainers.yaml` when the Docker daemon sees the worktree under a different absolute path than the current shell. The launcher keeps the current repository path as the container target and uses this setting as the bind source. It reports a bind failure before invoking the CLI runner. Rootless Docker socket forwarding is detected automatically and needs no extra configuration. The Node acceptance runner does not use this bind mount.

Build the CLI image once after installing the skill. Docker provides the runner's Node.js and Testcontainers environment:

```sh
cd ~/.agents/skills/odoo-testcontainers
sh ./scripts/bootstrap.sh
cd /path/to/repository
```

Run the bootstrap again after updating the skill to rebuild the image. Remove `odoo-testcontainers/runner:0.2.1` from Docker to uninstall the CLI image. Odoo and Python addon tests continue to run with Python inside their test containers. The Playwright acceptance runner uses Node.js on the host.

Check the host and run the CLI from the repository root:

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/doctor.sh \
  --repo . --odoo-version 13 --module amr_service_client --mode integration
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode integration
```

Doctor accepts `--report-dir`, `--mode`, and the same image selectors as the runner: `--dockerfile`, `--odoo-image` (or `--browser-image`), `--selenium-image`, and `--selenium-dockerfile`. Specify the same mode and selectors for equivalent image and build-input checks. Without `--mode`, doctor preserves the general check for local `odoo:13.0` and `postgres:11`.

For example, verify a separate Selenium setup with:

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/doctor.sh \
  --repo . --module amr_resource --mode browser \
  --odoo-image odoo-test:local --selenium-image selenium-test:local
```

Doctor returns boolean `checks` and `details` as JSON. `details.images` lists required local images, missing or unavailable images, and whether they were checked. `details.build` lists missing input files and indicates `not_built`: doctor does not build images, parse custom Dockerfiles, verify `.dockerignore` contents, install dependencies, or prove a build can succeed. `details.reports` contains the validated report directory and its `validated_not_written` status; doctor does not create reports. `details.suggested_actions` explains failed checks. When doctor blocks a run, the runner includes the same result under its `doctor` field. CLI argument errors and configuration validation can stop the runner before doctor is called.

Memory checks use the lower of host available memory and remaining cgroup v2 memory when readable. A readable finite limit is marked `observed`. An unreadable or unlimited cgroup reading is marked `unknown_or_unlimited`. Unreadable ancestor limits can leave the observed value incomplete. Docker storage is `unknown` unless a local Docker root path can be observed. `local_path_observed` is only a filesystem observation because a Unix socket can be forwarded. Neither an unknown Docker storage location nor a local path observation proves daemon storage capacity. The doctor process does not start Odoo or PostgreSQL; its shell launcher runs the short-lived read-only repository bind probe described above.

The `scripts/run_test.sh`, `scripts/doctor.sh`, and `scripts/list_sessions.sh` entrypoints use the skill's Node.js runner image. UI acceptance is owned by `odoo-acceptance` and runs separately through Node.js on the host.

## Modes

| Mode | Purpose and default image | Test selection |
| --- | --- | --- |
| `unit` | Builds the shared `dockerfiles/<version>/Dockerfile` and runs the bundled isolated unit-test runner without PostgreSQL or a network. | All tests in `<addon>/tests/unit`. |
| `install` | Installs the addon in a fresh database using the selected local Odoo image. | No tests are requested. |
| `integration` | Builds the shared `dockerfiles/<version>/Dockerfile` and installs the addon in a fresh database. | Native Odoo tests default to `/<module>` and can be restricted with `--test-tags`. |
| `upgrade` | Installs a baseline, then upgrades the target on the same database using the selected local Odoo image. | Native Odoo tests default to `/<module>` and can be restricted with `--test-tags`. |
| `browser` | Builds `dockerfiles/<version>/Dockerfile.browser` for Odoo `HttpCase`, or uses separate Odoo and Selenium containers when a Selenium option is given. | HttpCase requires `--test-tags`. Selenium mode runs pytest in `<addon>/tests/browser`. |

Each Odoo version has one shared Dockerfile for unit and integration plus a separate browser Dockerfile for native `HttpCase`. The shared image includes addon requirements, pytest and coverage. Unit and integration use the shared skill Dockerfile; a per-mode `tests/Dockerfile.unit` or `tests/Dockerfile.integration` is not selected automatically. Use `--dockerfile` for a project-specific image. Native browser mode may use `tests/Dockerfile.browser`; remote Selenium mode uses the shared Odoo image. Install and upgrade use the selected local Odoo image unless a matching repository Dockerfile or explicit image/Dockerfile is supplied. Odoo 13 shared and browser files retain their digest-pinned base. Unit mode defaults to Python 3.7.3 for Odoo 13 and requires Python 3.8+ for later versions; `--python-version` enforces an exact version. It uses the bundled isolation hook and mock helpers; see [unit/README.md](unit/README.md).

## Direct Docker fallback

When Testcontainers cannot provision an integration run, use `scripts/run_docker_fallback.sh` to compare the same flow through the Docker CLI. This is a manual diagnostic path; it does not create a Testcontainers report or an independently verified test verdict. It still creates an internal Docker network, so it can distinguish a Testcontainers setup failure from a Docker daemon network failure but cannot bypass the latter. The selected Odoo and PostgreSQL images must already be local.

The fallback derives a sanitized prefix from the resolved repository directory name and adds a per-run suffix to its database, network, and container names. When `--postgres-version` is omitted, it uses the Odoo major version minus two. Its cleanup removes only resources created by that invocation. Addon source is transferred with `docker cp`, so the Docker daemon does not need to bind-mount the worktree. The target module is copied automatically; use `--copy-addon` for local dependencies and `--addons-path` for addon roots outside the repository root.

The primary Testcontainers runner now uses the same repository-derived prefix for its internal network. Its temporary bootstrap network uses the same prefix with a `-bootstrap` suffix. Acceptance uses that prefix for its internal and optional host network, plus its session containers.

```sh
bash ~/.agents/skills/odoo-testcontainers/scripts/run_docker_fallback.sh \
  --repo . --module amr_testcontainers_smoke \
  --odoo-version 20 --postgres-version 18
```

### Additional addon sources

The runner also reads repository-root `oca_dependencies.txt` and `dependencies.txt` using the [OCA contribution guide's repository format](https://github.com/OCA/odoo-community.org/blob/master/website/Contribution/CONTRIBUTING.rst): one repository per line as `repo-name [git-url [branch [commit]]]`. Blank lines and `#` comments are ignored. The URL defaults to `https://github.com/OCA/<repo-name>.git`; the branch defaults to the configured Odoo major plus `.0`; an optional commit pins the checkout. Both manifests are merged, and conflicting entries for the same repository stop the run. Repositories are checked out under `.runtime/oca-dependencies/repos/` and added to `odoo.addons_paths`. The default skill-managed image also installs each repository's root `requirements.txt`; custom or prebuilt images need those Python packages already installed.

Set `odoo.addons_paths` in `.odoo-testcontainers.yaml` to provide local addon roots that are not in the repository:

```yaml
odoo:
  version: "16"
  addons_paths:
    - ../odoo-enterprise/addons
    - /opt/odoo/custom-addons
```

Relative paths resolve from the repository root. Roots must exist and be directories. The runner searches these roots together with the repository for manifest dependencies, then uploads the selected addon and local dependencies that the selected Odoo image does not already provide. Addon source directories are copied into the run container and are not baked into the Odoo image. An addon name found in more than one local source is ambiguous and blocks the run. Dependencies absent from local sources or already present in the image are provided by the selected Odoo image.

## Playwright acceptance compatibility

`odoo-acceptance` owns approved case discovery, the native Docker CLI runner, per-case config, image recipes, and automated Playwright execution. Use `node ~/.agents/skills/odoo-acceptance/scripts/run_acceptance.mjs` for current runs. The legacy `node ~/.agents/skills/odoo-testcontainers/scripts/run_acceptance.mjs` command forwards arguments to the standalone runner and accepts automated cases only. It no longer owns acceptance images, configuration, or browser sessions. See the [odoo-acceptance skill](../odoo-acceptance/SKILL.md) for setup, config, evidence, and cleanup behavior.

Unit mode accepts `--coverage` and `--coverage-min` (default 70%). With
`--trust-addons`, observed coverage totals and the interpreter version can be
reported from the captured test output. They are not independently verified.
A below-threshold result is `COVERAGE_BELOW_THRESHOLD`; a successful run still
returns `UNKNOWN_ERROR` and exit code 1. Enable `testing.capture_logs` to save
the coverage table and test output in `tests.log`. Coverage excludes addon
`tests/` and `__pycache__/`. The runner uploads the selected addon and its local
dependencies; use the bundled direct Docker runner for other shared fixtures.

```sh
# Isolated unit tests
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode unit \
  --coverage --coverage-min 80 --trust-addons

# Native Odoo integration tests, with an explicit selector
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode integration \
  --test-tags /amr_service_client

# Install the addon only
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode install

# Upgrade from a local baseline addon directory
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode upgrade \
  --baseline-dir /path/to/baseline/amr_service_client

# Upgrade from a local Git tag, branch, or commit
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode upgrade \
  --baseline-git origin/main

# Native HttpCase browser test in the Odoo container
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_resource --mode browser \
  --test-tags /amr_resource:TestIssuerBrowser.test_lifecycle
```

For upgrade, choose either `--baseline-dir` or `--baseline-git`. The baseline addon and target must have the same technical name. Directory baseline dependencies are discovered under its parent. A Git baseline resolves a locally available commit, tag, or branch to an immutable commit and discovers baseline dependencies in that commit under `--repo`. It uses committed files only, does not fetch, and does not modify the checkout. Target files come from the current working tree, including local modifications. Fetch any remote ref before invoking the runner. A dependency present in both archives must have identical contents. Baseline-only local dependencies remain available to the target. Symlinks and submodules in the scanned Git tree are rejected. Git LFS pointers are read as committed blobs and LFS objects are not downloaded. The report includes `baseline_git_commit` when a Git baseline was used. Migration effects are not independently verified.

The runner locates addon directories recursively in the repository and configured addon roots, then copies the selected addon and local transitive dependencies not already available in the selected image into the run container. A directory with an addon manifest is treated as one addon; manifests nested inside it are not treated as additional addon sources. The runner inspects the image's standard addon paths and excludes image-provided modules from the runtime upload. Ambiguous addon names, invalid roots, symlinked directories, symlinks in copied addon trees, hardlinks in copied addons, and special files can block discovery or archiving. Unrelated file symlinks outside addon trees are ignored and never uploaded. Dependencies not found locally are left for the image to provide. The copied files are writable in the container. Conflicts with addon names in standard Odoo image paths cause `ADDON_ORIGIN_CONFLICT`; other image paths and the actual loaded origins are not verified.

## Separate Selenium browser container

Select Selenium Remote with one of `--selenium-image LOCAL_IMAGE` or `--selenium-dockerfile /path/to/Dockerfile`. The runner starts PostgreSQL, Odoo, a Selenium server, and a pytest container on an internal network. Select the Odoo image independently with `--odoo-image LOCAL_IMAGE` or `--dockerfile /path/to/Dockerfile`. Without either, the runner builds the selected version's shared `dockerfiles/<version>/Dockerfile` for Odoo. `--browser-image` is an alias of `--odoo-image` retained for compatibility.

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module my_addon --mode browser \
  --odoo-image odoo-test:local \
  --selenium-image selenium-test:local

# Build Odoo and Selenium images from separate custom Dockerfiles
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module my_addon --mode browser \
  --dockerfile /path/to/odoo/Dockerfile \
  --selenium-dockerfile /path/to/selenium/Dockerfile
```

The Selenium image must start a Selenium server on port 4444 and contain `python3`, pytest, and the Python `selenium` package. A second container from that image runs all pytest tests in `<addon>/tests/browser`. Tests receive `ODOO_URL`, `ODOO_DATABASE`, and `SELENIUM_REMOTE_URL`. They must use those values, select the database where necessary, and manage their own login and fixtures. This mode does not accept `--test-tags`. Existing native `HttpCase` tests require separate pytest/Selenium tests for this path.

A minimal Selenium pytest test can use the provided connection values:

```python
import os
from selenium import webdriver
from selenium.webdriver.chrome.options import Options


def test_login_page():
    driver = webdriver.Remote(
        command_executor=os.environ['SELENIUM_REMOTE_URL'],
        options=Options(),
    )
    try:
        driver.get(os.environ['ODOO_URL'] + '/web/login?db=' + os.environ['ODOO_DATABASE'])
        assert driver.find_element('name', 'login').is_displayed()
    finally:
        driver.quit()
```

Readiness checks verify the Odoo login endpoint and Selenium status, but do not independently verify that the addon is installed or that its expected browser test was collected. The separate Selenium workflow is experimental and has only been exercised with mocked Docker operations. A real Selenium image download was stopped because the environment's Docker storage grew rapidly, so real browser execution remains unverified.

## CLI options

| Option | Meaning |
| --- | --- |
| `--repo PATH` | Required repository root used for addon discovery, configuration, reports, and default build contexts. |
| `--module NAME` | Required addon technical name. |
| `--mode MODE` | Required `unit`, `install`, `integration`, `upgrade`, or `browser`. |
| `--odoo-version`, `--postgres-version` | Select Odoo 13–20 and PostgreSQL 10–18. PostgreSQL defaults to two major versions below the selected Odoo version. |
| `--config PATH` | Read an explicit YAML configuration file. Otherwise use `.odoo-testcontainers.yaml` at the repository root when present. |
| `--dockerfile PATH` | Build the Odoo or unit-test image from this file using its parent as context. Mutually exclusive with `--odoo-image` and `--browser-image`. |
| `--build-context PATH` | Override the unit Dockerfile build context. Doctor accepts the same option. |
| `--base-image IMAGE` | Override `ODOO_BASE_IMAGE` in a compatible unit Dockerfile, including the skill defaults. |
| `--python-version X.Y.Z` | Require an exact interpreter version in unit mode. |
| `--pythonpath PATHS` | Add colon-separated container paths for unit test imports. |
| `--coverage`, `--coverage-min PERCENT` | Measure unit coverage and optionally set the minimum from 0 to 100. |
| `--odoo-image IMAGE`, `--browser-image IMAGE` | Aliases for a local Odoo image in browser mode. In native HttpCase mode it must include Chromium and Python websocket-client. |
| `--selenium-image IMAGE` | Use a local image for the separate Selenium server and pytest containers. Browser mode only. |
| `--selenium-dockerfile PATH` | Build that Selenium image from a Dockerfile using its parent as context. Mutually exclusive with `--selenium-image`. |
| `--baseline-dir PATH` | Baseline addon directory for `upgrade`. Mutually exclusive with `--baseline-git`. |
| `--baseline-git REF` | Locally available Git commit, tag, or branch used as the upgrade baseline. Mutually exclusive with `--baseline-dir`. |
| `--test-tags SELECTOR` | Odoo native test selector for `integration`, `upgrade`, or HttpCase browser mode. Not accepted in Selenium mode. |
| `--timeout SECONDS` | Provisioning and execution deadline, from 1 to 3600 seconds. Default 900. Validation and cleanup have separate timing. |
| `--report-dir PATH` | Report directory within the repository's `.runtime/test-results` or legacy `.test-results` root. Default `.runtime/test-results`. Doctor accepts the same option. |
| `--dry-run` | Run doctor and validate addon discovery and archive, then return `NOT_RUN` without building or starting test containers. Docker and doctor prerequisites are still required. The preflight checks local Selenium image availability and required unit-runner scripts, but does not build images or inspect custom build contexts. |
| `--trust-addons` | Permit provisional interpretation of trusted test output and exit status. Use only when all loaded code, images, and the daemon are trusted. It does not enable verified PASS. |
| `--keep-on-failure` | Currently rejected because retained containers conflict with Ryuk cleanup. |

## Configuration

Configuration defaults to Odoo `13`, PostgreSQL `11`, a 900-second timeout, `.runtime/test-results` for reports, `keep_on_failure: false`, `ryuk_disabled: false`, `check_cleanup: true`, and `capture_logs: false`. Version values must be strings. Unsupported keys and invalid values are rejected. CLI values override YAML values. The optional `docker.host_repo_path` must be an absolute path as seen by the Docker daemon and cannot contain commas or control whitespace. `odoo-devenv testcontainers-config <version>` creates a config with the detected worktree mapping; `odoo-devenv testcontainers-config update <version>` prompts per managed key and preserves unselected values.

```yaml
odoo:
  version: "20"
postgres:
  version: "18"
docker:
  host_repo_path: '/docker-visible/worktrees/my-worktree'
```

Both `run_test.sh` and `doctor.sh` accept `--report-dir PATH`. Relative paths are interpreted from the repository root. The report directory must resolve within `.runtime/test-results` or the legacy `.test-results` directory; the latter remains available for existing configuration. Existing reports are not moved. A symlink at a selected report root is rejected. When using `.runtime/test-results`, `.runtime` must also be a real directory. As with other path validation, concurrent filesystem replacement is not prevented.

For example, check and then run unit tests using the same custom report directory:

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/doctor.sh \
  --repo . --module amr_service_client --mode unit \
  --report-dir .runtime/test-results/service-client

sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module amr_service_client --mode unit \
  --report-dir .runtime/test-results/service-client
```

Doctor reports the resolved directory in `details.reports.directory` with status `validated_not_written`. A run writes each session beneath the selected directory as `<run_id>`. Omitting `--report-dir` uses `reports.directory` from YAML when configured, otherwise `.runtime/test-results`.

```yaml
odoo:
  version: '13'
postgres:
  version: '10'
testing:
  timeout_seconds: 900
  keep_on_failure: false
  ryuk_disabled: false
  check_cleanup: true
  capture_logs: false
reports:
  directory: .runtime/test-results
```

## Results and cleanup

Inspect `result`, `provisional_evidence`, `diagnostic`, and `cleanup` together. A typical trusted unit run with an incompatible Python image can return:

```json
{
  "result": "UNKNOWN_ERROR",
  "phase": "target",
  "diagnostic": "INVALID_RUNTIME",
  "provisional_evidence": "UNKNOWN_ERROR",
  "cleanup": "PASS"
}
```

`INVALID_RUNTIME` identifies a wrapper-observed version mismatch; pytest was not reached. Without `--trust-addons`, test-controlled exit codes and output are not classified as runtime or test evidence. A successful pytest run can instead report `OBSERVED_SUCCESS_NOT_VERIFIED` while `result` remains `UNKNOWN_ERROR`.

The runner prints JSON and normally writes `.runtime/test-results/<run_id>/summary.json`, `environment.json`, `diagnostics.json`, `report.md`, and a synthetic `junit.xml` containing one session-level case. By default, `odoo.log` and `postgres.log` contain placeholders. Set `testing.capture_logs: true` to save collected bounded logs; for integration this writes the Odoo container log to `odoo.log`. Captured logs may contain secrets and are created with owner-only permissions. Odoo's aggregate test summary is parsed into `observed_test_count`, `observed_failure_count`, `observed_error_count`, and `observed_test_status` in JSON and Markdown reports. These are observations from addon-controlled logs, not independently verified results. Screenshots, videos, and individual JUnit test cases are not collected. `native_test_count` remains reserved for the runner's existing trusted-evidence path. Image IDs and archive hashes identify selected bytes, not provenance or loaded addon origins.

When log capture is enabled and a test fails, `error_context` includes five available lines around the first recognized error, the one-based start line in `odoo.log` or `tests.log`, the exception detail and its log line when recognized, and the source file and line when a traceback or pytest location can be parsed. If fewer than five lines are available, all available lines are shown; when no error marker is recognized, the excerpt starts at the beginning and is labeled accordingly. The excerpt also appears in the printed JSON and report, so it can contain sensitive output. If reading a log fails after receiving a prefix, the prefix is retained and marked `log_incomplete`; the runner does not use it to determine the test outcome.

When Docker log retrieval fails, `diagnostic` is `LOG_READ_FAILED` and `log_read_error` identifies the expected log and a bounded reason, such as `TIMEOUT`, `TOO_LARGE`, `INVALID_FRAME`, `TRUNCATED_FRAME`, `HTTP_ERROR`, or `CONNECTION_ERROR`. `runner_location`, when available, identifies the skill source file and line reached by the exception; it is not necessarily the underlying Docker fault. If no log content was received, no excerpt can be shown. Raw exception messages remain withheld.

`UNKNOWN_ERROR` can represent successful but unverified execution, an infrastructure failure, or an ambiguous test outcome. When an operation raises an exception, `diagnostic` identifies the operation being attempted with a bounded category such as `IMAGE_BUILD_FAILED`, `IMAGE_RESOLUTION_FAILED`, `NETWORK_SETUP_FAILED`, `DATABASE_READINESS_FAILED`, `BROWSER_READINESS_FAILED`, `BASELINE_SETUP_FAILED`, `CONTAINER_OPERATION_FAILED`, or `RESULT_EVALUATION_FAILED`. These categories indicate where a failure was observed; they do not identify the underlying cause. The same field is included in `diagnostics.json`; it can be absent from the printed summary and is `null` in the diagnostics file when no category is assigned. Raw exception messages are withheld. With `--trust-addons`, `provisional_evidence` may report `OBSERVED_SUCCESS_NOT_VERIFIED`, `TEST_ASSERTION_FAILED`, or `NO_TESTS_EXECUTED`; these rely on trusted process output and are not independent verification. For unit mode, `INVALID_RUNTIME` and `DEPENDENCY_MISSING` diagnostics require `--trust-addons` and identify the wrapper-observed Python version or pytest dependency. Selenium mode can report `DEPENDENCY_MISSING` when a trusted pytest process reports that pytest cannot be imported. With trusted logs, `TEST_COLLECTION_FAILED` identifies an observed pytest collection error. For unit and Selenium modes, `TEST_ASSERTION_FAILED` requires exit code 1 and a recognized pytest failure summary; an unrecognized failure remains `UNKNOWN_ERROR`. These observations are not independently attested. Other possible results include `ADDON_ORIGIN_CONFLICT`, `MODULE_INSTALL_FAILED`, `MODULE_UPGRADE_FAILED`, and `TIMEOUT`. `cleanup` reports `PASS`, `CLEANUP_FAILED`, or `NOT_VERIFIED`. A blocked preflight returns status `BLOCKED` and exit code 2. A normal run returns exit code 0 only for a verified `PASS`, successful cleanup, and successful report writing. Currently, observed successes remain unverified and return exit code 1. `--dry-run` returns exit code 0 with `NOT_RUN`.

Resources are cleaned up on a best-effort basis. Interrupted or uncertain Docker operations may leave resources behind. List labeled resources with:

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/list_sessions.sh
```

The automated cleanup command is disabled because labels do not authenticate ownership. Inspect and remove leftover resources through trusted Docker administration procedures. The runner relies on exclusive `SIGALRM` and `ITIMER_REAL` use in the main thread. Raw Docker logs can contain sensitive test data and should be handled accordingly.

## Troubleshooting and validation

- `INVALID_CONFIGURATION` can mean an unsupported key, an unquoted numeric version, an invalid timeout, or a report path outside the permitted report roots.
- `DOCTOR_FAILED` can result from missing host dependencies, Docker access, disk or memory, image availability, module discovery, or configuration. Inspect the included `doctor` checks and suggested actions, or run standalone doctor with the same mode and image options.
- A failed `build_inputs` check identifies missing Dockerfiles or required default build and unit-runner files. The `not_built` status does not confirm that the Dockerfile or dependencies can be built.
- Default Odoo images contain an older Python trust store. In environments using a TLS-intercepting proxy, pip can fail certificate verification. Configure the build with the environment's trusted CA and keep TLS verification enabled. Browser image builds additionally need access to `archive.debian.org` for Debian Buster packages. In the current cloud environment, that destination returned HTTP 403 under the restricted network policy.
- `UNKNOWN_ERROR` and `TIMEOUT` can have several causes. Check `diagnostic` and any `log_read_error` or `runner_location`, the selected image, repository requirements, image build and daemon availability. Enable `testing.capture_logs` to retain bounded output and an error excerpt for inspection.

Maintainer-only Python unit tests require Python and the skill's development dependencies on the host. They are separate from the shell CLI:

```sh
python -m unittest discover -s ~/.agents/skills/odoo-testcontainers/tests/unit -v
```

Tests under `tests/integration` use Docker. Verify the target image, network policy, and resources before running them. The current separate Selenium path has not been validated with a real browser. Native upgrade has been exercised with a Git baseline and a single Odoo test, with provisional evidence and cleanup PASS; migration effects remain unverified. Odoo 13 integration and Odoo 16 unit mode have been exercised.

## Agent discovery

Install the skill directory at `~/.agents/skills/odoo-testcontainers` for global agent discovery. Its shell entrypoints resolve Dockerfiles and unit helpers from that installation and accept the target repository through `--repo`. The compatibility acceptance wrapper locates the separate `odoo-acceptance` installation. A project-local copy under `.agents/skills/odoo-testcontainers` is also supported.

- Codex discovers global skills under `~/.agents/skills` and repository skills under `.agents/skills` between the working directory and Git root. Restart the session after installing or changing the skill. [Codex skills](https://developers.openai.com/codex/skills/)
- Hermes project discovery uses `hermes skills trust /path/to/project` and a session restart. This trusts project skills generally. `hermes skills untrust /path/to/project` revokes it. The active profile can also have its own skills directory. Hermes detected but quarantined this skill in a prior security scan, so Hermes loading remains unverified. [Hermes documentation](https://hermes-agent.nousresearch.com/docs/)


## Odoo 13–20 version selection

Use `--odoo-version` with a major version from 13 through 20. PostgreSQL defaults to two major versions below Odoo. Override with `--postgres-version` (10–18) when appropriate for your installation. The selected PostgreSQL image must already be local. Install and upgrade require the matching local `odoo:<version>.0` image unless a Dockerfile is supplied. Unit and integration share one default Dockerfile for each version under `dockerfiles/<version>/`; native browser mode has its own Dockerfile. Remote Selenium uses the shared Odoo image. Their availability does not establish end-to-end support: runtime verification remains specific to the combinations actually exercised. Odoo 14–20 and unverified version/mode combinations remain experimental; select compatible addon dependencies and test each target combination. Existing result and trust limitations continue to apply.

Example: `sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh --repo . --module amr_approval --mode integration --odoo-version 16 --postgres-version 15`

Set `testing.ryuk_disabled: true` when Ryuk cannot mount the rootless Docker socket. The runner skips Ryuk and still attempts direct cleanup in its `finally` path. An abrupt runner or host failure can leave resources behind, so inspect labeled resources after such interruptions.

The runner requests a 512 MiB memory limit for each PostgreSQL, Odoo, unit-test, and Selenium/test container it creates. This is per container, not a total session limit; concurrent containers can collectively use more. Enforcement depends on the Docker daemon and cgroup delegation, especially in rootless mode. The Testcontainers Ryuk helper is managed separately. The doctor retains its 1 GiB available-memory check.

If `.odoo-testcontainers.yaml` is missing and `--config` was not specified, the runner and doctor print a warning to stderr. In an interactive terminal they offer to create it with the versions selected on the command line, or the defaults (Odoo 13 and PostgreSQL 11). Accept with `y` or `yes`; creation never overwrites an existing file. In noninteractive runs, no prompt or file creation occurs and stdout remains JSON. Use `--odoo-version` and `--postgres-version` to choose versions before accepting the offer.

Project option `testing.check_cleanup: false` makes cleanup status advisory: the runner still attempts direct cleanup on normal exit, ignores Ryuk startup failure, omits cleanup status from the test summary, and does not mark synthetic JUnit as failed solely for cleanup. Tests and setup errors still affect the result.
