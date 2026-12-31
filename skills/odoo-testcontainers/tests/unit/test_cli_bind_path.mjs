import assert from 'node:assert/strict';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import test from 'node:test';

const skill = path.resolve(import.meta.dirname, '../..');
const launcher = path.join(skill, 'scripts', 'run_cli.sh');

async function fixture(callback) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'odoo testcontainers bind test '));
  const repo = path.join(root, 'repo with spaces');
  fs.mkdirSync(repo);
  const socketPath = path.join(root, 'docker.sock');
  const server = net.createServer();
  await new Promise((resolve, reject) => server.once('error', reject).listen(socketPath, resolve));
  const fakeBin = path.join(root, 'bin');
  fs.mkdirSync(fakeBin);
  const logPath = path.join(root, 'docker-args.log');
  const fakeDocker = path.join(fakeBin, 'docker');
  fs.writeFileSync(fakeDocker, `#!/usr/bin/env bash
printf "%s\\0" "$@" >> "$FAKE_DOCKER_LOG"
printf "\\n---\\n" >> "$FAKE_DOCKER_LOG"
if [[ "$1" == run && " $* " == *" --entrypoint /bin/sh "* && "${'${FAIL_PROBE:-0}'}" == 1 ]]; then
  printf "%s\\n" "bind source path does not exist" >&2
  exit 42
fi
if [[ "$1" == info && "${'${FAKE_ROOTLESS:-0}'}" == 1 ]]; then
  printf "%s\\n" '["name=rootless"]'
  exit 0
fi
if [[ "$1" == run && "$*" == *find_docker_socket.mjs* ]]; then
  if [[ "${'${FAKE_ROOTLESS_SOCKET_MISSING:-0}'}" == 1 ]]; then exit 2; fi
  printf "%s\\n" "${'${FAKE_ROOTLESS_SOCKET:-/run/user/1002/docker.sock}'}"
  exit 0
fi
exit 0
`);
  fs.chmodSync(fakeDocker, 0o755);
  const daemonRepo = "/daemon worktrees/branch's repo";
  const env = {
    ...process.env,
    DOCKER: fakeDocker,
    DOCKER_HOST: `unix://${socketPath}`,
    ODOO_TESTCONTAINERS_RUNNER_IMAGE: 'runner:test',
    FAKE_DOCKER_LOG: logPath,
  };
  const calls = () => {
    if (!fs.existsSync(logPath)) return [];
    return fs.readFileSync(logPath).toString().split('\n---\n').filter(Boolean)
      .map((call) => call.split('\0').filter(Boolean));
  };
  try { await callback({ root, repo, socketPath, logPath, fakeDocker, daemonRepo, env, calls }); }
  finally {
    await new Promise((resolve) => server.close(resolve));
    fs.rmSync(root, { recursive: true, force: true });
  }
}

function setConfig(repo, hostPath) {
  const quoted = hostPath.replaceAll("'", "''");
  fs.writeFileSync(path.join(repo, '.odoo-testcontainers.yaml'),
    `odoo:\n  version: "20"\npostgres:\n  version: "15"\ndocker:\n  host_repo_path: '${quoted}'\n`);
}

function run({ repo, env, failProbe = false, script = 'run_test.mjs' }) {
  return spawnSync('bash', [launcher, script, ...(script === 'list_sessions.mjs' ? [] : ['--repo', repo, '--module', 'demo_addon', '--mode', 'unit'])], {
    cwd: repo,
    env: { ...env, FAIL_PROBE: failProbe ? '1' : '0' },
    encoding: 'utf8',
  });
}

test('preflights the daemon path and keeps the worktree as the runner mount target', async () => {
  await fixture(({ repo, daemonRepo, env, calls }) => {
    setConfig(repo, daemonRepo);
    const result = run({ repo, env });
    assert.equal(result.status, 0, result.stderr);
    const runs = calls().filter(([command]) => command === 'run');
    assert.equal(runs.length, 2);
    const [probe, runner] = runs;
    assert.ok(probe.includes('--network') && probe.includes('none'));
    assert.ok(probe.includes('--read-only'));
    assert.ok(probe.includes(`type=bind,source=${daemonRepo},target=/__odoo_testcontainers_repo_probe,readonly`));
    assert.ok(runner.includes(`type=bind,source=${daemonRepo},target=${repo}`));
    assert.ok(runner.includes(repo));
  });
});

test('stops before the runner container when the daemon path probe fails', async () => {
  await fixture(({ repo, daemonRepo, env, calls }) => {
    setConfig(repo, daemonRepo);
    const result = run({ repo, env, failProbe: true });
    assert.equal(result.status, 2);
    assert.match(result.stderr, /Docker daemon cannot bind or read/);
    assert.match(result.stderr, new RegExp(daemonRepo.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    assert.equal(calls().filter(([command]) => command === 'run').length, 1);
  });
});

test('rejects invalid daemon paths before starting a container', async () => {
  await fixture(({ repo, env, calls }) => {
    for (const hostPath of ['relative/path', '/', '/bad,path']) {
      setConfig(repo, hostPath);
      fs.rmSync(path.join(path.dirname(repo), 'docker-args.log'), { force: true });
      const result = run({ repo, env });
      assert.equal(result.status, 2);
      assert.match(result.stderr, /docker\.host_repo_path/);
      assert.deepEqual(calls().filter(([command]) => command === 'run'), []);
    }
  });
});

test('uses the current repository path when no daemon path is configured', async () => {
  await fixture(({ repo, env, calls }) => {
    const result = run({ repo, env });
    assert.equal(result.status, 0, result.stderr);
    const runs = calls().filter(([command]) => command === 'run');
    assert.equal(runs.length, 2);
    assert.ok(runs[0].includes(`type=bind,source=${repo},target=/__odoo_testcontainers_repo_probe,readonly`));
    assert.ok(runs[1].includes(`type=bind,source=${repo},target=${repo}`));
  });
});

test('preflights and mounts the worktree read-only for session listing', async () => {
  await fixture(({ repo, daemonRepo, env, calls }) => {
    setConfig(repo, daemonRepo);
    const result = run({ repo, env, script: 'list_sessions.mjs' });
    assert.equal(result.status, 0, result.stderr);
    const runs = calls().filter(([command]) => command === 'run');
    assert.equal(runs.length, 2);
    assert.ok(runs[0].includes(`type=bind,source=${daemonRepo},target=/__odoo_testcontainers_repo_probe,readonly`));
    assert.ok(runs[1].includes(`type=bind,source=${daemonRepo},target=${repo},readonly`));
  });
});

test('uses the daemon-visible socket when Docker runs rootless', async () => {
  await fixture(({ repo, daemonRepo, env, calls }) => {
    const daemonSocket = '/run/user/1002/docker.sock';
    setConfig(repo, daemonRepo);
    env.FAKE_ROOTLESS = '1';
    env.FAKE_ROOTLESS_SOCKET = daemonSocket;
    const result = run({ repo, env });
    assert.equal(result.status, 0, result.stderr);
    const runs = calls().filter(([command]) => command === 'run');
    assert.equal(runs.length, 3);
    assert.ok(runs[1].some((argument) => argument.includes('find_docker_socket.mjs')));
    assert.ok(runs[1].includes('type=bind,source=/run/user,target=/run/user,readonly'));
    const runner = runs[2];
    assert.ok(runner.includes('DOCKER_HOST=unix:///var/run/docker.sock'));
    assert.ok(runner.includes(`TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=${daemonSocket}`));
    assert.ok(runner.includes(`type=bind,source=${daemonSocket},target=/var/run/docker.sock`));
    assert.equal(runner.includes('--user'), false);
    assert.equal(runner.includes('--group-add'), false);
  });
});

test('stops when the rootless Docker socket cannot be found', async () => {
  await fixture(({ repo, daemonRepo, env, calls }) => {
    setConfig(repo, daemonRepo);
    env.FAKE_ROOTLESS = '1';
    env.FAKE_ROOTLESS_SOCKET_MISSING = '1';
    const result = run({ repo, env });
    assert.equal(result.status, 2);
    assert.match(result.stderr, /Could not find a Docker socket for the rootless daemon/);
    assert.equal(calls().filter(([command]) => command === 'run').length, 2);
  });
});
