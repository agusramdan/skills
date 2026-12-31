#!/usr/bin/env node
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const scriptDirectory = path.dirname(fileURLToPath(import.meta.url));
const skillDirectory = path.dirname(scriptDirectory);
const repository = process.cwd();
const candidates = [
  process.env.ODOO_ACCEPTANCE_RUNNER,
  path.join(repository, '.agents', 'skills', 'odoo-acceptance', 'scripts', 'run_acceptance.mjs'),
  path.join(os.homedir(), '.agents', 'skills', 'odoo-acceptance', 'scripts', 'run_acceptance.mjs'),
  path.resolve(skillDirectory, '..', 'odoo-acceptance', 'scripts', 'run_acceptance.mjs'),
].filter(Boolean);

let runner;
for (const candidate of candidates) {
  try {
    const info = await fs.stat(candidate);
    if (info.isFile()) { runner = candidate; break; }
  } catch { /* try next installed scope */ }
}

if (!runner) {
  console.error(JSON.stringify({
    status: 'BLOCKED',
    reason: 'ODOO_ACCEPTANCE_SKILL_NOT_INSTALLED',
    action: 'Install odoo-acceptance or set ODOO_ACCEPTANCE_RUNNER.',
  }));
  process.exitCode = 2;
} else {
  const child = spawn(process.execPath, [runner, ...process.argv.slice(2)], { stdio: 'inherit' });
  child.once('error', () => {
    console.error(JSON.stringify({ status: 'BLOCKED', reason: 'ODOO_ACCEPTANCE_RUNNER_COULD_NOT_START' }));
    process.exitCode = 2;
  });
  child.once('close', (code, signal) => {
    process.exitCode = code ?? (signal ? 1 : 0);
  });
}
