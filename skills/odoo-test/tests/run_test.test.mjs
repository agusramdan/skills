import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const runner = fileURLToPath(new URL('../scripts/run_test.sh', import.meta.url));
const odooSummary = (count) =>
  `2026-12-31 00:22:47,582 6 INFO db odoo.tests.result: 0 failed, 0 error(s) of ${count} tests when loading database 'demo_test'`;

function runRunner({ moduleState, testCount, odooExitCode = 0, omitSummary = false }) {
  const root = mkdtempSync(path.join(tmpdir(), 'odoo-test-cli-'));
  try {
    const addon = path.join(root, 'demo');
    const fakeBin = path.join(root, 'bin');
    mkdirSync(addon);
    mkdirSync(fakeBin);
    writeFileSync(path.join(addon, '__manifest__.py'), "{'name': 'Demo'}\n");

    const docker = `#!/usr/bin/env bash
set -euo pipefail
operation=\${1-}
shift || true
case \"$operation\" in
  info) exit 0 ;;
  image)
    [[ \${1-} == inspect ]] && exit 0
    ;;
  network)
    case \${1-} in
      create) printf 'network-id\\n'; exit 0 ;;
      inspect|rm) exit 0 ;;
    esac
    ;;
  run) printf 'container-id\\n'; exit 0 ;;
  cp) exit 0 ;;
  exec)
    shift
    case \${1-} in
      pg_isready) exit 0 ;;
      odoo)
        printf '%s\\n' \"\$ODOO_OUTPUT\"
        exit \"\$ODOO_EXIT_CODE\"
        ;;
      psql) printf '%s\\n' \"\$MODULE_STATE\"; exit 0 ;;
    esac
    ;;
  container)
    case \${1-} in inspect|rm) exit 0 ;; esac
    ;;
esac
printf 'Unexpected fake docker invocation: %s\\n' \"\$operation\" >&2
exit 2
`;
    const dockerPath = path.join(fakeBin, 'docker');
    writeFileSync(dockerPath, docker);
    chmodSync(dockerPath, 0o755);

    const output = [
      ...(omitSummary ? [] : [odooSummary(testCount)]),
    ].join('\n');
    const result = spawnSync('bash', [runner, '--repo', root, '--module', 'demo'], {
      cwd: root,
      encoding: 'utf8',
      env: {
        ...process.env,
        PATH: `${fakeBin}${path.delimiter}${process.env.PATH}`,
        MODULE_STATE: moduleState,
        ODOO_EXIT_CODE: String(odooExitCode),
        ODOO_OUTPUT: output,
      },
    });
    return result;
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

test('fails when the selected addon did not install', () => {
  const result = runRunner({ moduleState: 'uninstalled', testCount: 0 });
  assert.notEqual(result.status, 0, result.stdout);
  assert.match(result.stderr, /did not install addon 'demo'/);
});

test('fails when Odoo reports that no tests ran', () => {
  const result = runRunner({ moduleState: 'installed', testCount: 0 });
  assert.notEqual(result.status, 0, result.stdout);
  assert.match(result.stderr, /Odoo ran zero tests/);
});

test('fails when Odoo does not emit a parseable test summary', () => {
  const result = runRunner({ moduleState: 'installed', testCount: 0, omitSummary: true });
  assert.notEqual(result.status, 0, result.stdout);
  assert.match(result.stderr, /could not verify that Odoo ran tests/);
});

test('succeeds when the addon is installed and Odoo reports executed tests', () => {
  const result = runRunner({ moduleState: 'installed', testCount: 1 });
  assert.equal(result.status, 0, result.stderr || result.stdout);
  assert.match(result.stdout, /Odoo tests executed: 1/);
  assert.match(result.stdout, /Cleanup: complete/);
});
