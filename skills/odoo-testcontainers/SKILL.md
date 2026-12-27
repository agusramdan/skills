---
name: odoo-testcontainers
description: Run isolated Odoo addon tests using Docker, PostgreSQL and Testcontainers.
---

# Odoo Testcontainers

Use this skill to execute addon tests. `odoo-acceptance` owns acceptance-case authoring and approval; this skill owns execution for every test mode.

## Run tests

Accept requests in the form `/odoo-testcontainers <unit|integration|acceptance> <addon> [selector]`. Validate the addon and mode against the repository and its Odoo version. Unit and integration use `.odoo-testcontainers.yaml`; acceptance reads the Odoo version from each approved case. Keep the shared PostgreSQL and runner settings from the project configuration.

If the selector is present, run it directly using that mode's native selector:

- **unit:** a pytest node ID;
- **integration:** an Odoo test selector such as `/<addon>:<Class>.<method>`, mapped to `--test-tags` with all tags enabled when the selector omits a tag. Add an explicit tag prefix when a tag filter is intended;
- **acceptance:** a case slug.

If the selector is absent, ask whether to run all runnable tests or choose one. For one test, show the discovered list and ask which entry to run. Unit discovery uses pytest collection only. Integration discovery imports the addon's registered Odoo test modules and builds suites without running test methods; include methods with any Odoo test tag. Acceptance discovery lists Approved specs with a same-slug TypeScript test as runnable and every other case as skipped with its reason.

“All” means all runnable tests. Run acceptance cases sequentially, each with a fresh database and the configured shared PostgreSQL settings. Continue to the next case after an assertion failure and summarize every case and its artifacts. Each case gets an independent run result. Automated acceptance uses Playwright and records traces with `retain-on-failure`; keep trace files in that run's artifact directory. See [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer-intro). Do not substitute a manual browser session for an automated verdict.

For integration “all,” pass `--selector '*'`; the runner maps it to `*/<addon>` so Odoo includes every registered method, including nonstandard test tags. Odoo's default selector `/module` runs only standard tests.

Manual acceptance is an explicit, separate workflow. It may display generated credentials in the local terminal only. Never put credentials in chat, Markdown, logs, or reports.

For unit and integration, use `scripts/run_test.sh --mode <mode> --module <addon> --repo <repo>`. The shell entrypoint starts the CLI in its Docker image; host Python is not required. Add `--selector <native-selector>` for one test or `--list-tests` for discovery. For acceptance, use `scripts/run_acceptance.mjs --repo <repo> --module <addon> --list-cases` to list runnable and skipped cases, then `--case <slug>` to run one case. When running all acceptance cases, invoke each runnable slug separately and continue after failures; each invocation creates its own database and artifact directory. Stop clearly when the selected mode is unsupported for the addon or configured Odoo version; do not silently fall back to another mode.

Acceptance Playwright configs write JSON to `test-results/report.json` and artifacts to `test-results/artifacts`, with `use.trace: 'retain-on-failure'`. The runner sanitizes generated passwords from trace ZIPs before saving artifacts and requires a replay trace for assertion failures. Manual acceptance is separate: generated credentials may appear in the local terminal only, never in chat, Markdown, logs, or reports.

Examples from the repository root:

```sh
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module <addon> --mode unit --list-tests
sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh \
  --repo . --module <addon> --mode integration --list-tests
node ~/.agents/skills/odoo-testcontainers/scripts/run_acceptance.mjs \
  --repo . --module <addon> --list-cases
```

## Runner limitations and safety

A preliminary doctor and runner provision PostgreSQL and Odoo through Testcontainers, using an internal network
and Docker API archive upload into the container filesystem. Only the selected
addon and local transitive dependencies absent from the selected Odoo image are
copied. Dependency discovery
searches the repository and addon roots configured under `odoo.addons_paths`;
relative roots resolve from the repository root and absolute local paths are
accepted. The runner inspects standard addon paths inside the selected image and
uploads only the target plus local dependencies that the image does not provide.
Configured addon sources are not baked into the image. Symlinked
directories and symlinks in addon trees are rejected, as are hardlinks and
special files in copied addons. Unrelated file symlinks outside addon trees are
ignored and never uploaded. The copy is not read-only. Discovery searches the
repository and configured roots recursively, treating each directory with an
addon manifest as the boundary of one addon; nested manifests inside it are not
separate addon sources. Duplicate addon names across sources are rejected. Missing
local dependencies are left for the Odoo image to resolve and can fail installation.
For upgrade using `--baseline-dir`, baseline dependency discovery is limited to the baseline parent. `--baseline-git REF` uses committed addon and dependency files from the resolved local commit within `--repo`, without fetching or changing the checkout. The target uses the repository working tree. Baseline-only
local dependencies remain available during upgrade. Shared dependencies must be
identical or the run is blocked; only the target addon may differ.
Archive addon names conflicting with the standard image paths
`/usr/lib/python3/dist-packages/odoo/addons`, `/var/lib/odoo/addons/<version>.0`,
or `/mnt/extra-addons` (including `.zip` files) are rejected as
`ADDON_ORIGIN_CONFLICT` before upload. Dynamic or altered image paths are not
verified; this check does not prove the origin actually loaded. Successful runs return UNKNOWN_ERROR, including
with `--trust-addons`, because loaded origins are not verified. Addon-controlled logs and
SQL state cannot establish trustworthy results against hostile code. Even after origin
verification, PASS requires all loaded addon code, dependencies, images and the
Docker daemon to be trusted not to manipulate those signals. This is not an
independent observer or a security boundary; even accidental log imitation may
mislead it. Never use this flag for untrusted code or as a security guarantee.
Report directories must resolve within the repository's `.runtime/test-results` root or the legacy `.test-results` root;
configuration validation is not safe against concurrent filesystem replacement by
an adversary. Cleanup is NOT_VERIFIED if resource creation had an uncertain outcome.
Reports default to `.runtime/test-results/{run_id}`; JUnit is synthetic session-level,
not individual test cases. Logs are withheld, not redacted, because addon output
can contain arbitrary secrets. Reports and diagnostics remain incomplete. Upgrade
accepts `--mode upgrade --baseline-dir /path/to/addon` or `--baseline-git REF`; it installs that baseline,
then updates the target on the same database and runs target native tests. Baseline
and target must have the same technical name. Baseline signals are provisional;
upgrade runs cannot return PASS, even with `--trust-addons`: migration-script
logs and generic test counts do not establish migration effects. An explicit
migration-effect verification mechanism is required before enabling upgrade PASS.
Logs and database state are not independent evidence.
Git baseline references resolve locally to an immutable commit, reported as `baseline_git_commit`. The Git tree must not contain symlinks or submodules within the scanned repository scope. Git LFS pointers are not expanded. Config supports only `odoo.version`, `odoo.addons_paths`, `postgres.version`,
`testing.timeout_seconds`, `testing.keep_on_failure`, `testing.ryuk_disabled`, `testing.check_cleanup`, `testing.capture_logs`, and `reports.directory`;
unknown keys fail validation. Defaults are Odoo 13 and PostgreSQL 10; YAML version values must be strings.
`--keep-on-failure` is rejected because Ryuk would remove retained containers.
List labeled resources with `scripts/list_sessions.sh`; automated manual cleanup
is disabled because no authenticated ownership inventory exists. Inspect and
remove resources independently using trusted Docker administration procedures.
Labels are spoofable and cannot prove ownership. SIGINT, SIGTERM and the
provisioning deadline trigger best-effort cleanup; validation and cleanup are
outside the deadline, and abrupt termination or Docker failures can leave
resources behind. Ryuk requires Docker socket access and may not track every
resource created through the Docker API. Set `testing.ryuk_disabled: true` when Ryuk cannot start, such as when a rootless Docker daemon cannot expose its socket to the helper. The runner then relies on direct cleanup in its `finally` path; abrupt termination may leave resources behind. Labels can be spoofed by another
Docker daemon user; they are not sufficient authorization to delete resources.

Skill assets are resolved from the installed skill directory, normally
`~/.agents/skills/odoo-testcontainers`; the target repo is passed with `--repo`.
See [README.md](README.md) for global setup and discovery details. Docker daemon access is privileged;
containers are not a sandbox for untrusted addons.

Docker logs are read through the SDK's streamed HTTP response with bounded application
reads and frame-length checks. The application limit does not prove bounds on HTTP
library or transport buffering, nor an absolute deadline inside every transport.
The runner is a standalone CLI and requires exclusive use of SIGALRM and ITIMER_REAL;
embedding main() in a process with an existing alarm is unsupported. The cleanup helper
rejects an active ITIMER_REAL rather than replacing it, and requires exclusive SIGALRM
use in the main thread during cleanup.
The shell entrypoint requires a local Unix-socket Docker endpoint. TCP, TLS, SSH,
proxies and other SDK/library versions are NOT VERIFIED. Incomplete responses,
timeouts and oversized frames fail closed; the session alarm is best effort.
Trusting addons does not establish log completeness. Do not treat this mechanism
as a security or resource-exhaustion boundary.

Run preliminary unit tests from the repository root:

```sh
python3 -m unittest discover -s ~/.agents/skills/odoo-testcontainers/tests/unit -v
```

Odoo 13–20 can be selected with `--odoo-version`; PostgreSQL 10–18 can be selected with `--postgres-version`. Odoo 13 defaults to PostgreSQL 10 and newer versions default to PostgreSQL 15. One shared unit/integration Dockerfile and a separate native browser Dockerfile are available under `dockerfiles/<version>/` for every Odoo version from 13 through 20. Remote Selenium uses the shared Odoo image. Availability does not establish end-to-end support: Odoo 14–20 and unverified version/mode combinations remain experimental. Odoo 13 integration and Odoo 16 unit mode have been exercised; verify PostgreSQL compatibility and image availability for each combination.

Unit and integration use the shared version-specific skill Dockerfile; the runner does not automatically select per-mode unit or integration Dockerfiles from the repository. Use `--dockerfile` for a project-specific image. Native HttpCase browser mode requires `--test-tags` and can use an explicit local `--browser-image`; it enables HTTP and runs native tests in the Odoo container, using the separate browser Dockerfile by default. The separate Selenium pytest path uses the shared Odoo Dockerfile and does not accept `--test-tags`. `install` and `upgrade` use the selected Odoo image unless the matching repository Dockerfile or an explicit image/Dockerfile is provided. Generic native test counts do not establish browser execution and cannot produce provisional browser success. Before provisioning, the runner resolves both local image IDs and pins them for container creation; reports include those IDs and the SHA-256 of the uploaded addon archive. Image IDs are config digests, not registry manifest digests or proof of provenance. The archive hash identifies copied local bytes, not image-provided dependencies or loaded origins. Upgrade reports also include the baseline archive SHA-256. Native upgrade has been exercised with Docker and reported image IDs and archive hashes; the separate Selenium path remains unverified with a real browser. Image resolution uses the Testcontainers network client; container clients must report the same nonempty daemon ID before creation. Created container image IDs, including PostgreSQL, are checked before start; PostgreSQL uses Docker create rather than run to prevent an automatic image pull. Daemon IDs are daemon-reported, not authenticated, and do not protect against a hostile daemon or endpoint replacement. In upgrade mode `addon_archive_id` hashes the combined target upload, including baseline-only dependencies; `baseline_archive_id` hashes the separate baseline upload. Image provenance and browser execution are not independently verified. Raw logs are withheld by default and can be captured explicitly; screenshots are not collected. No video, retention, browser failure classification or browser-specific no-tests guarantee is implemented. A real project selector returned UNKNOWN_ERROR, native count 1 and cleanup PASS; this does not prove browser execution. Odoo 13 integration and Odoo 16 unit mode have been exercised; other version and mode combinations remain experimental.

Skill-specific Docker integration tests are available at `tests/integration`; run them
only when authorized. Current integration verification is NOT RUN, not PASS. Historical probes do not establish the current
result. Provisional evidence assumes trusted logs and state; it does not verify addon
origins or migration effects. Infrastructure or cleanup failures fail the tests.

Default skill-managed Odoo image builds install project dependencies from the repository-root `requirements.txt` and, when present, `test-requirements.txt` into the Odoo Python environment. The optional file is not scaffolded and is separate from the skill's own unit-test requirements.

Default skill-managed Odoo image builds install project dependencies from the repository-root `requirements.txt`, optional `test-requirements.txt`, and each additional repository's root `requirements.txt`. The runner reads root `oca_dependencies.txt` and `dependencies.txt` before doctor, unit, integration, install, and upgrade work; acceptance reads the same files before building or running. Use one repository per line as `repo-name [git-url [branch [commit]]]`; blank lines and `#` comments are ignored. The URL defaults to `https://github.com/OCA/<repo-name>.git`, the branch defaults to the configured Odoo major plus `.0`, and an optional commit pins the checkout. Both manifests are merged, and conflicting entries for a repository stop the run. Checkouts are stored under `.runtime/oca-dependencies/repos/` and added to `odoo.addons_paths`. A custom or prebuilt Odoo image must provide these repositories' Python requirements itself. The optional test file is not scaffolded and remains separate from the skill's own unit-test requirements.

Use `--dockerfile /path/to/Dockerfile` to build the Odoo image from a trusted Dockerfile. Its parent directory is the build context. For native HttpCase browser mode the image must contain Chromium and websocket-client. PostgreSQL is required outside unit mode. The built image remains in the Docker image cache.

`--mode unit` runs the bundled runner for the selected addon's `tests/unit` in a network-disabled container, without PostgreSQL. Unit and integration modes share `dockerfiles/<version>/Dockerfile`, which installs the addon requirements, pytest, and coverage. `--dockerfile` selects another Dockerfile and `--build-context` overrides the context in unit mode. `--base-image` passes `ODOO_BASE_IMAGE` to the version-specific skill Dockerfile, allowing a verified digest to be selected. Odoo 13 defaults to Python 3.7.3; later versions require Python 3.8 or newer. `--python-version X.Y.Z` requires an exact runtime. The bundled scripts, Odoo mocks, examples and testing guidance are under [unit/](unit/README.md). Results are provisional and successful execution still yields `UNKNOWN_ERROR`, as addon output is not independently attested. Unit mode does not support Odoo `--test-tags`.

Use `--coverage [--coverage-min PERCENT]` in unit mode to measure addon Python statements, excluding `tests/` and `__pycache__/`; the default minimum is 70%. With `--trust-addons`, the summary can include the observed Python version and coverage totals parsed from logs, and a below-threshold run is reported as `COVERAGE_BELOW_THRESHOLD`. These observations are addon-controlled and not independently verified. `testing.capture_logs: true` saves the full bounded unit log as `tests.log`. `--pythonpath` adds container paths for imports; the target addon and local dependencies absent from the selected Odoo image are uploaded from the repository and configured addon roots. For a complete repository mount or additional shared fixtures, use the bundled direct Docker runner described in [unit/README.md](unit/README.md).

For separate Selenium Remote browser tests, use `--mode browser` and either `--selenium-image LOCAL_IMAGE` or `--selenium-dockerfile /path/to/Dockerfile`. Select the Odoo image separately using `--dockerfile` or `--odoo-image` (also spelled `--browser-image`); the shared version Dockerfile is the default Odoo image. The Selenium image must start a Selenium server on port 4444 and contain Python 3, pytest, and the selenium Python package. The runner starts Odoo, PostgreSQL, Selenium and a pytest container on an internal network, runs `<addon>/tests/browser/`, and supplies `ODOO_URL`, `ODOO_DATABASE`, and `SELENIUM_REMOTE_URL`. Its readiness checks do not verify the addon installation state. Tests must use those values and manage their own login and fixtures. This pytest path does not run native HttpCase tests or accept `--test-tags`. It is experimental and results are provisional; see README.md for details.

For addon-scoped Odoo UI acceptance cases, use `node scripts/run_acceptance.mjs` with the addon's `tests/acceptance/specs/test_scenario_<slug>.md`, paired `tests/test_scenario_<slug>.ts`, and Node fixture under `fixtures/`. A human must mark the Markdown case `Approved` before any runner provisions containers. The Node runner creates a disposable database, installs the addon, calls the fixture through Odoo HTTP/JSON-RPC, starts Odoo in the same container, runs Playwright in a separate container, saves reports/artifacts, stops Odoo and drops the database. It uses the same `odoo.addons_paths` sources, inspects the Odoo image, and uploads the target plus local dependencies absent from that image. Acceptance execution does not invoke a host Python runner, `odoo shell`, or custom Python fixture; Odoo itself still requires Python internally. Add `--manual` for a terminal-controlled session used by a human, `playwright-cli`, or the shared Playwright Test Agents; it publishes Odoo on localhost, prints temporary credentials locally, and records only `MANUAL_SESSION`, not a testcase verdict. The ready message reports whether the published port is reachable from the runner; the Test Agent bridge uses the internal Odoo address through the active Playwright container. `--trust-addons` is required to report `PASS`; without it, successful automated test output remains provisional. Existing native HttpCase and Selenium browser modes are unchanged. See README.md for options and evidence limits.

Both runner and doctor support `--report-dir` and honor `reports.directory`; doctor validates the path without writing reports. Doctor supports `--mode`, `--dockerfile`, `--build-context` for unit mode, `--odoo-image`/`--browser-image`, `--selenium-image`, and `--selenium-dockerfile`. Supply the same mode and image choices as the runner. A runner blocked by doctor includes its result with failed checks, required images, missing inputs, and suggested actions. Argument and configuration failures may stop before doctor runs. Build contexts and resulting images are not verified by preflight. Host and readable cgroup v2 memory are checked; Docker storage may be unknown, and a local Docker-root path observation does not prove daemon storage capacity. See README.md for details.

The sanitized `diagnostic` field identifies the operation active when an infrastructure exception occurred. Log retrieval failures use `LOG_READ_FAILED` with a bounded `log_read_error` reason and, when available, `runner_location` with the skill file and line reached by the exception. In trusted unit mode, `INVALID_RUNTIME` and `DEPENDENCY_MISSING` identify wrapper-observed Python or pytest prerequisites. In unit and Selenium pytest modes a trusted pytest failure summary is required for `TEST_ASSERTION_FAILED`, and collection errors may be marked `TEST_COLLECTION_FAILED`. Raw logs are withheld unless `testing.capture_logs: true`; captured logs are bounded to 4 MiB and written with owner-only permissions. When capture is enabled and a run fails, `error_context` publishes five available lines around the first recognized error in the printed JSON and reports, with one-based log line numbers, an exception detail, and a source file and line when found. If reading failed after receiving a prefix, the prefix may be saved with `log_incomplete: true`; it is not used to evaluate the outcome. Log excerpts can contain secrets. Odoo's final aggregate test line is parsed into observed total, failure, error counts, and status, but these are addon-controlled log observations and do not independently verify a passing result. Raw infrastructure exception messages remain withheld. See README.md.


## Odoo 13–20 version selection

Use `--odoo-version` with a major version from 13 through 20. Odoo 13 defaults to PostgreSQL 10; versions 14–20 default to PostgreSQL 15. Override with `--postgres-version` (10–18) when appropriate for your installation. The selected PostgreSQL image must already be local. Install and upgrade require the matching local `odoo:<version>.0` image unless a Dockerfile is supplied. Unit and integration share `dockerfiles/<version>/Dockerfile`; native HttpCase browser mode uses `Dockerfile.browser`, which includes Chromium and websocket-client. Recipes exist for all versions, but runtime verification remains limited to the combinations explicitly exercised; the rest remain experimental/unverified. Select compatible addon dependencies and test each target version. Existing result and trust limitations continue to apply.

Example: `sh ~/.agents/skills/odoo-testcontainers/scripts/run_test.sh --repo . --module amr_approval --mode integration --odoo-version 16 --postgres-version 15`

Set `testing.ryuk_disabled: true` to skip the Ryuk helper while retaining direct cleanup on normal runner exit. Abrupt runner or host failure may leave resources behind.

The runner requests a 512 MiB memory limit for each PostgreSQL, Odoo, unit-test, and Selenium/test container it creates. This is per container, not a total session limit; concurrent containers can collectively use more. Enforcement depends on the Docker daemon and cgroup delegation, especially in rootless mode. The Testcontainers Ryuk helper is managed separately. The doctor retains its 1 GiB available-memory check.

When the default `.odoo-testcontainers.yaml` is missing and no explicit `--config` is supplied, runner and doctor warn on stderr and offer to create it in an interactive terminal. Accepted creation uses the CLI-selected versions or defaults and never overwrites an existing file. Noninteractive runs warn but do not prompt or create the file; stdout remains JSON.

Project option `testing.check_cleanup: false` makes cleanup status advisory: the runner still attempts direct cleanup on normal exit, ignores Ryuk startup failure, omits cleanup status from the test summary, and does not mark synthetic JUnit as failed solely for cleanup. Tests and setup errors still affect the result.

Set `testing.capture_logs: true` to save bounded raw Odoo logs under the session report directory. The default is false. Captured logs can contain secrets; files are created with owner-only permissions. For integration runs, the Odoo container log is saved as `odoo.log`.
