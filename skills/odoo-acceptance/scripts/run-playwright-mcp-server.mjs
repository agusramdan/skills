#!/usr/bin/env node
import { spawn } from 'node:child_process';

function runDocker(args) {
  return new Promise((resolve, reject) => {
    const child = spawn('docker', args, { stdio: ['ignore', 'pipe', 'ignore'] });
    const stdout = [];
    let size = 0;
    child.stdout.on('data', (chunk) => {
      size += chunk.length;
      if (size <= 64 * 1024) stdout.push(chunk);
    });
    child.on('error', () => reject(new Error('Docker CLI could not be started')));
    child.on('close', (code) => resolve({ code: code ?? 1, stdout: Buffer.concat(stdout).toString('utf8') }));
  });
}

async function selectedContainer() {
  const explicit = process.env.ODOO_ACCEPTANCE_CONTAINER;
  const filters = [
    '--filter', 'label=managed-by=odoo-testcontainers',
    '--filter', 'label=acceptance-mode=manual',
    '--filter', 'label=acceptance-role=playwright',
  ];
  if (explicit) filters.push('--filter', `name=^/${explicit}$`);
  const result = await runDocker(['ps', '--format', '{{.Names}}', ...filters]);
  if (result.code !== 0) throw new Error('Docker is unavailable');
  const names = result.stdout.split(/\r?\n/).map((name) => name.trim()).filter(Boolean);
  if (names.length === 0) throw new Error('Start one Odoo acceptance --manual session before using Playwright Test Agents');
  if (names.length > 1) {
    throw new Error(`More than one manual Playwright container is active; set ODOO_ACCEPTANCE_CONTAINER to one of: ${names.join(', ')}`);
  }
  if (explicit && names[0] !== explicit) throw new Error('Selected acceptance container is not an active manual Playwright container');
  return names[0];
}

async function main() {
  let container;
  try { container = await selectedContainer(); }
  catch (error) {
    console.error(error.message);
    process.exitCode = 1;
    return;
  }

  const command = [
    'exec', '--interactive', '--user', 'pwuser', container,
    'sh', '-c',
    'set -a; . /tmp/odoo_acceptance_agent.env; set +a; exec node /workspace/node_modules/@playwright/test/cli.js run-test-mcp-server --config /workspace/playwright.config.ts',
  ];
  const child = spawn('docker', command, { stdio: 'inherit' });
  child.on('error', () => {
    console.error('Unable to start the Playwright MCP server in the selected container');
    process.exitCode = 1;
  });
  child.on('close', (code, signal) => {
    process.exitCode = signal ? 1 : (code ?? 1);
  });
}

main().catch(() => {
  console.error('Unable to start the Playwright MCP server');
  process.exitCode = 1;
});
