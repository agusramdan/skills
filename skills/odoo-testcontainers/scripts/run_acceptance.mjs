#!/usr/bin/env node
import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { deflateRawSync, inflateRawSync } from 'node:zlib';
import { spawn } from 'node:child_process';
import readline from 'node:readline/promises';
import { fileURLToPath } from 'node:url';

const SKILL_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DEFAULT_TIMEOUT = 900;
const MAX_ADDON_BYTES = 64 * 1024 * 1024;
const SKIP_DIRS = new Set(['.git', '.runtime', '.venv', 'node_modules', '__pycache__', '.agents', '.paseo', '.playwright', 'test-results', 'playwright-report']);
const activeChildren = new Set();
let stopSignal = null;
let activeTerminal = null;

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    stopSignal ??= signal;
    for (const child of activeChildren) child.kill('SIGTERM');
    activeTerminal?.close();
  });
}

function parseArgs(argv) {
  const options = {
    manual: false,
    trustAddons: false,
    captureLogs: false,
    dryRun: false,
      timeout: null,
      odooVersion: null,
      postgresVersion: null,
    repo: null,
    module: null,
      case: null,
      listCases: false,
    odooImage: null,
    playwrightImage: null,
    odooDockerfile: null,
    playwrightDockerfile: null,
    reportDir: null,
    hostPort: 0,
  };
  const values = new Map([
      ['--repo', 'repo'], ['--module', 'module'], ['--case', 'case'],
      ['--postgres-version', 'postgresVersion'],
      ['--odoo-version', 'odooVersion'],
    ['--timeout', 'timeout'], ['--odoo-image', 'odooImage'],
    ['--playwright-image', 'playwrightImage'], ['--odoo-dockerfile', 'odooDockerfile'],
    ['--playwright-dockerfile', 'playwrightDockerfile'], ['--report-dir', 'reportDir'],
    ['--host-port', 'hostPort'],
  ]);
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--manual') options.manual = true;
      else if (arg === '--list-cases') options.listCases = true;
    else if (arg === '--trust-addons') options.trustAddons = true;
    else if (arg === '--capture-logs') options.captureLogs = true;
    else if (arg === '--dry-run') options.dryRun = true;
    else if (arg === '--help' || arg === '-h') options.help = true;
    else {
      const [flag, inline] = arg.split(/=(.*)/s, 2);
      const key = values.get(flag);
      if (!key) throw new Error(`Unknown option: ${flag}`);
      const value = inline ?? argv[++i];
      if (value === undefined || value.startsWith('--')) throw new Error(`Missing value for ${flag}`);
      options[key] = key === 'timeout' || key === 'hostPort' ? Number(value) : value;
    }
  }
  if (options.help) return options;
  if (!options.repo || !options.module) throw new Error('--repo and --module are required');
  if (!/^[a-z][a-z0-9_]*$/.test(options.module)) throw new Error('--module must be an Odoo technical addon name');
    if (!options.listCases && !options.case) throw new Error('--case is required unless --list-cases is used');
    if (options.case && !/^[a-z0-9]+(?:_[a-z0-9]+)*$/.test(options.case)) throw new Error('--case must be a lowercase slug');
    if (options.timeout !== null && (!Number.isInteger(options.timeout) || options.timeout < 1 || options.timeout > 3600)) throw new Error('--timeout must be between 1 and 3600 seconds');
  if (!Number.isInteger(options.hostPort) || options.hostPort < 0 || options.hostPort > 65535) throw new Error('--host-port must be between 0 and 65535');
  if (options.manual && !process.stdin.isTTY && !options.dryRun) throw new Error('--manual requires an interactive terminal');
  if (options.odooImage && options.odooDockerfile) throw new Error('Choose --odoo-image or --odoo-dockerfile');
  if (options.playwrightImage && options.playwrightDockerfile) throw new Error('Choose --playwright-image or --playwright-dockerfile');
  return options;
}

function help() {
    return `Run an approved Odoo acceptance case using the spec version and project PostgreSQL settings.\n\nUsage:\n  node scripts/run_acceptance.mjs --repo . --module <addon> --list-cases\n  node scripts/run_acceptance.mjs --repo . --module <addon> --case <slug> [options]\n\nOptions:\n  --list-cases                 List runnable and skipped cases with reasons\n  --case SLUG                  Run one approved case\n  --manual                     Prepare an explicit manual browser session\n  --postgres-version VERSION   Override configured PostgreSQL version\n  --timeout SECONDS            Override configured timeout\n  --report-dir PATH            Artifact root below .runtime/test-results\n  --capture-logs               Capture bounded, redacted logs\n  --trust-addons               Allow provisional test evidence\n  --dry-run                    Validate a selected case without Docker\n`;
}

function run(command, args, { timeout = 120_000, allowFailure = false, input = undefined } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: ['pipe', 'pipe', 'pipe'] });
    activeChildren.add(child);
    const stdout = [];
    const stderr = [];
    let size = 0;
    const limit = 8 * 1024 * 1024;
    const collect = (target) => (chunk) => {
      size += chunk.length;
      if (size <= limit) target.push(chunk);
    };
    child.stdout.on('data', collect(stdout));
    child.stderr.on('data', collect(stderr));
    const timer = timeout > 0 ? setTimeout(() => child.kill('SIGTERM'), timeout) : null;
    child.on('error', () => {
      activeChildren.delete(child);
      if (timer) clearTimeout(timer);
      reject(new Error('required command could not be started'));
    });
    child.on('close', (code, signal) => {
      activeChildren.delete(child);
      if (timer) clearTimeout(timer);
      const output = Buffer.concat(stdout).toString('utf8');
      const error = Buffer.concat(stderr).toString('utf8');
      if (code === 0 || allowFailure) resolve({ code: code ?? 1, signal, stdout: output, stderr: error });
      else reject(new Error('external command failed'));
    });
    if (input !== undefined) child.stdin.end(input);
    else child.stdin.end();
  });
}

const docker = (args, options = {}) => run('docker', args, options);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const isWithin = (root, candidate) => candidate === root || candidate.startsWith(root + path.sep);

async function ensureReportRoot(repo, reportBase) {
  const allowedRoot = path.resolve(repo, '.runtime/test-results');
  if (!isWithin(allowedRoot, reportBase)) throw new Error('report directory is outside .runtime/test-results');
  let current = repo;
  for (const part of path.relative(repo, reportBase).split(path.sep).filter(Boolean)) {
    current = path.join(current, part);
    try {
      const info = await fs.lstat(current);
      if (!info.isDirectory() || info.isSymbolicLink()) throw new Error('report path contains a symlink or non-directory');
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      await fs.mkdir(current, { mode: 0o700 });
    }
  }
}

async function readRegularFile(file, maxBytes = 1024 * 1024) {
  const info = await fs.lstat(file);
  if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || info.size > maxBytes) throw new Error('invalid case file');
  return fs.readFile(file, 'utf8');
}

function parseCaseMetadata(markdown) {
  const approval = /^- Approval:\s*([^\r\n]+)\s*$/m.exec(markdown)?.[1]?.trim() ?? 'Missing';
  const addon = /^- Addon:\s*`?([a-z][a-z0-9_]*)`?\s*$/m.exec(markdown)?.[1]
    ?? /^- Addon \/ Odoo version:\s*`?([a-z][a-z0-9_]*)`?\s*\//m.exec(markdown)?.[1];
  const version = /^- Odoo version:\s*`?(\d{2})`?\s*$/m.exec(markdown)?.[1]
    ?? /^- Addon \/ Odoo version:.*\/\s*`?(\d{2})`?\s*$/m.exec(markdown)?.[1];
  const fixture = /^- Fixture:\s*`?([^\s`]+)`?\s*$/m.exec(markdown)?.[1] ?? null;
  const actorHeading = /^## Actors\s*\r?\n/m.exec(markdown);
  const actorSection = actorHeading
    ? markdown.slice(actorHeading.index + actorHeading[0].length).split(/^##\s/m)[0]
    : '';
  const actors = [];
  for (const row of actorSection.split(/\r?\n/).filter((line) => line.startsWith('|'))) {
    const cells = row.split('|').slice(1, -1).map((cell) => cell.trim().replace(/^`|`$/g, ''));
    if (cells.length < 3 || /^[- :]+$/.test(cells[0])) continue;
    if (cells[0].toLowerCase() === 'role in test') continue;
    const [role, username, groups] = cells;
    if (!role || !/^[A-Za-z0-9_.@+-]+$/.test(username) || !groups) throw new Error('invalid acceptance actor table');
    actors.push({ role, username, groups });
  }
  if (new Set(actors.map((actor) => actor.username)).size !== actors.length) throw new Error('acceptance actor usernames must be unique');
  return { addon, approval, version, fixture, actors };
}

async function acceptanceCases(acceptanceDir, repo, options) {
  const specsDir = path.join(acceptanceDir, 'specs');
  let entries;
  try { entries = await fs.readdir(specsDir, { withFileTypes: true }); }
  catch (error) { if (error.code === 'ENOENT') return []; throw error; }
  const cases = [];
  for (const entry of entries.sort((left, right) => left.name.localeCompare(right.name))) {
    const match = /^test_scenario_([a-z0-9]+(?:_[a-z0-9]+)*)\.md$/.exec(entry.name);
    if (!match) continue;
    const slug = match[1];
    const specPath = path.join(specsDir, entry.name);
    let markdown;
    try { markdown = await readRegularFile(specPath); }
    catch { cases.push({ slug, runnable: false, reasons: ['spec file is missing or invalid'] }); continue; }
    let metadata;
    try { metadata = parseCaseMetadata(markdown); }
    catch { cases.push({ slug, runnable: false, reasons: ['spec actor table is invalid'] }); continue; }
    const testPath = path.join(acceptanceDir, 'tests', `test_scenario_${slug}.ts`);
    const reasons = [];
    if (metadata.approval !== 'Approved') reasons.push(`Approval is ${metadata.approval}`);
    if (metadata.addon !== options.module) reasons.push('addon metadata does not match the selected addon');
    try { await readRegularFile(testPath); }
    catch { reasons.push('paired TypeScript test is missing or invalid'); }
    if (!metadata.addon) reasons.push('addon metadata is missing from the spec');
    if (!metadata.version) reasons.push('Odoo version is missing from the spec');
    else if (!/^(13|14|15|16|17|18|19|20)$/.test(metadata.version)) reasons.push(`Odoo ${metadata.version} is unsupported`);
    if (metadata.actors.length === 0) reasons.push('UI actor table is missing or empty');
    if (metadata.fixture) {
      const fixture = path.resolve(acceptanceDir, metadata.fixture);
      if (!metadata.fixture.startsWith('fixtures/') || !isWithin(path.join(acceptanceDir, 'fixtures'), fixture)) {
        reasons.push('fixture path must be inside fixtures/');
      } else {
        try { await readRegularFile(fixture); }
        catch { reasons.push('declared fixture is missing or invalid'); }
      }
    }
    try { await readRegularFile(path.join(acceptanceDir, 'playwright.config.ts')); }
    catch { reasons.push('Playwright config is missing or invalid'); }
    if (metadata.version && /^(13|14|15|16|17|18|19|20)$/.test(metadata.version)) {
      if (!options.odooImage && !options.odooDockerfile) {
        const versioned = path.join(SKILL_ROOT, 'dockerfiles', metadata.version, 'Dockerfile');
        try { await readRegularFile(versioned); }
        catch { reasons.push(`Odoo ${metadata.version} image recipe or --odoo-image is unavailable`); }
      }
      if (!options.playwrightImage && !options.playwrightDockerfile) {
        try { await readRegularFile(path.join(acceptanceDir, 'Dockerfile')); }
        catch { reasons.push('Playwright Dockerfile or --playwright-image is unavailable'); }
      }
    }
    cases.push({ slug, approval: metadata.approval, version: metadata.version, runnable: reasons.length === 0, reasons });
  }
  return cases;
}

function parseAddonPathScalar(raw) {
  const value = raw.trim();
  const doubleQuoted = /^("(?:\\.|[^"\\])*")\s*(?:#.*)?$/.exec(value);
  if (doubleQuoted) {
    try {
      const parsed = JSON.parse(doubleQuoted[1]);
      if (typeof parsed === 'string' && parsed) return parsed;
    } catch { /* report one configuration error below */ }
    throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
  }
  const singleQuoted = /^'((?:[^']|'')*)'\s*(?:#.*)?$/.exec(value);
  if (singleQuoted) {
    return singleQuoted[1].replaceAll("''", "'");
  }
  if (value.startsWith('"') || value.startsWith("'")) {
    throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
  }
  const plain = value.replace(/\s+#.*$/, '').trim();
  if (!plain) throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
  return plain;
}

async function resolveAddonPaths(repo, configuredPaths) {
  if (!Array.isArray(configuredPaths)) throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
  const resolved = [];
  for (const configuredPath of configuredPaths) {
    if (typeof configuredPath !== 'string' || !configuredPath.trim()) {
      throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
    }
    const input = path.isAbsolute(configuredPath) ? configuredPath : path.resolve(repo, configuredPath);
    const realPath = await fs.realpath(input);
    if (path.parse(realPath).root === realPath || !(await fs.stat(realPath)).isDirectory()) {
      throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
    }
    if (!resolved.includes(realPath)) resolved.push(realPath);
  }
  return resolved;
}

async function readProjectSettings(repo) {
  const settings = {
    postgresVersion: '10', timeoutSeconds: DEFAULT_TIMEOUT,
    captureLogs: false, keepOnFailure: false, checkCleanup: true,
    reportDirectory: '.runtime/test-results', addonPaths: [],
  };
  let source;
  try { source = await readRegularFile(path.join(repo, '.odoo-testcontainers.yaml')); }
  catch (error) { if (error.code === 'ENOENT') return settings; throw error; }
  let section = '';
  let readingAddonPaths = false;
  let addonPathsSeen = false;
  for (const line of source.split(/\r?\n/)) {
    const header = /^(odoo|postgres|testing|reports):\s*$/.exec(line);
    if (header) { section = header[1]; readingAddonPaths = false; continue; }
    if (!line.trim() || /^\s*#/.test(line)) continue;
    if (section === 'odoo') {
      const addonPaths = /^ {2}addons_paths:\s*(.*?)\s*(?:#.*)?$/.exec(line);
      if (addonPaths) {
        if (addonPathsSeen) throw new Error('duplicate odoo.addons_paths in .odoo-testcontainers.yaml');
        addonPathsSeen = true;
        readingAddonPaths = addonPaths[1].trim() === '';
        if (addonPaths[1].trim() === '[]') readingAddonPaths = false;
        else if (addonPaths[1].trim()) {
          let parsed;
          try { parsed = JSON.parse(addonPaths[1].trim()); }
          catch { throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml'); }
          if (!Array.isArray(parsed) || parsed.some((item) => typeof item !== 'string' || !item.trim())) {
            throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
          }
          settings.addonPaths.push(...parsed);
        }
        continue;
      }
      if (readingAddonPaths) {
        const item = /^ {4}-\s*(.*?)\s*$/.exec(line);
        if (item) { settings.addonPaths.push(parseAddonPathScalar(item[1])); continue; }
        if (/^ {4}\S/.test(line)) throw new Error('invalid odoo.addons_paths in .odoo-testcontainers.yaml');
        if (/^ {2}\S/.test(line)) readingAddonPaths = false;
      }
    }
    const item = /^\s+([a-z_]+):\s*(.*?)\s*(?:#.*)?$/.exec(line);
    if (!item) continue;
    const [, key, raw] = item;
    const value = raw.replace(/^(['"])(.*)\1$/, '$2');
    if (section === 'postgres' && key === 'version' && /^\d+$/.test(value)) settings.postgresVersion = value;
    else if (section === 'testing' && key === 'timeout_seconds' && /^\d+$/.test(value)) settings.timeoutSeconds = Number(value);
    else if (section === 'testing' && key === 'capture_logs' && /^(true|false)$/.test(value)) settings.captureLogs = value === 'true';
    else if (section === 'testing' && key === 'keep_on_failure' && /^(true|false)$/.test(value)) settings.keepOnFailure = value === 'true';
    else if (section === 'testing' && key === 'check_cleanup' && /^(true|false)$/.test(value)) settings.checkCleanup = value === 'true';
    else if (section === 'reports' && key === 'directory' && value) settings.reportDirectory = value;
  }
  if (!Number.isInteger(settings.timeoutSeconds) || settings.timeoutSeconds < 1 || settings.timeoutSeconds > 3600) {
    throw new Error('invalid testing.timeout_seconds in .odoo-testcontainers.yaml');
  }
  settings.addonPaths = await resolveAddonPaths(repo, settings.addonPaths);
  return settings;
}

async function discoverAddon(repo, moduleName) {
  const matches = [];
  async function visit(directory) {
    const entries = await fs.readdir(directory, { withFileTypes: true });
    const names = new Set(entries.map((entry) => entry.name));
    if (names.has('__manifest__.py') && path.basename(directory) === moduleName) matches.push(directory);
    for (const entry of entries) {
      if (!entry.isDirectory() || entry.isSymbolicLink() || SKIP_DIRS.has(entry.name)) continue;
      await visit(path.join(directory, entry.name));
    }
  }
  await visit(repo);
  if (matches.length !== 1) throw new Error(matches.length ? 'addon name is ambiguous' : 'addon was not found');
  return matches[0];
}

function manifestDependencies(source) {
  const key = /(['"])depends\1\s*:\s*\[/m.exec(source);
  if (!key) return [];
  let index = key.index + key[0].length;
  const dependencies = [];
  while (index < source.length) {
    while (/\s/.test(source[index] ?? '')) index += 1;
    if (source[index] === '#') {
      while (index < source.length && source[index] !== '\n') index += 1;
      continue;
    }
    if (source[index] === ']') return dependencies;
    if (source[index] === ',') { index += 1; continue; }
    const quote = source[index];
    if (quote !== "'" && quote !== '"') throw new Error('addon dependencies must be literal strings');
    index += 1;
    const start = index;
    while (index < source.length && source[index] !== quote) {
      if (source[index] === '\\') throw new Error('escaped addon dependencies are unsupported');
      index += 1;
    }
    if (index >= source.length) throw new Error('invalid dependency string');
    const name = source.slice(start, index);
    if (!/^[a-z][a-z0-9_]*$/.test(name)) throw new Error('invalid addon dependency name');
    dependencies.push(name);
    index += 1;
  }
  throw new Error('invalid depends list in addon manifest');
}

async function findLocalAddons(roots) {
  const byName = new Map();
  async function visit(directory, configuredRoot) {
    const entries = await fs.readdir(directory, { withFileTypes: true });
    const manifest = entries.find((entry) => entry.name === '__manifest__.py' && entry.isFile());
    if (manifest) {
      const name = path.basename(directory);
      const current = byName.get(name) ?? [];
      if (!current.includes(directory)) current.push(directory);
      byName.set(name, current);
      // A manifest nested inside an addon is fixture data, not a module
      // that Odoo discovers directly from this addons path.
      return;
    }
    for (const entry of entries) {
      if (entry.isSymbolicLink()) {
        if (configuredRoot) throw new Error('configured addon source contains a symbolic link');
        continue;
      }
      if (!entry.isDirectory() || SKIP_DIRS.has(entry.name)) continue;
      await visit(path.join(directory, entry.name), configuredRoot);
    }
  }
  for (const [index, root] of roots.entries()) await visit(root, index > 0);
  return byName;
}

async function selectedAddons(repo, target, addonPaths = [], imageAddons = new Set()) {
  const roots = [repo, ...await resolveAddonPaths(repo, addonPaths)];
  const local = await findLocalAddons(roots);
  if ([...local.values()].some((candidates) => candidates.length > 1)) {
    throw new Error('local addon source is ambiguous');
  }
  const imageNames = imageAddons instanceof Set ? imageAddons : new Set(imageAddons);
  const pending = [path.basename(target)];
  const selected = new Map();
  while (pending.length) {
    const name = pending.pop();
    if (selected.has(name)) continue;
    if (name !== path.basename(target) && imageNames.has(name)) continue;
    const candidates = local.get(name) ?? [];
    if (candidates.length > 1) throw new Error(`local addon dependency is ambiguous: ${name}`);
    if (!candidates.length) continue;
    const directory = candidates[0];
    const manifest = await readRegularFile(path.join(directory, '__manifest__.py'));
    selected.set(name, directory);
    pending.push(...manifestDependencies(manifest));
  }
  if (!selected.has(path.basename(target))) throw new Error('target addon manifest was not found');
  return [...selected.entries()];
}

async function imageAddonNames(image, version, labels, timeoutMs) {
  const script = [
    'import json, os, sys',
    'version = sys.argv[1]',
    "roots = ['/usr/lib/python3/dist-packages/odoo/addons', '/var/lib/odoo/addons/%s.0' % version, '/mnt/extra-addons']",
    'names = set()',
    'for root in roots:',
    '    try: entries = os.listdir(root)',
    '    except OSError: continue',
    '    for entry in entries:',
    '        path = os.path.join(root, entry)',
    "        if entry.endswith('.zip'): names.add(entry[:-4])",
    "        elif os.path.isdir(path) and any(os.path.isfile(os.path.join(path, manifest)) for manifest in ('__manifest__.py', '__openerp__.py')): names.add(entry)",
    'print(json.dumps(sorted(names)))',
  ].join('\n');
  const args = ['run', '--rm', '--network', 'none', '--read-only', '--memory', '256m', '--cpus', '1'];
  for (const [key, value] of Object.entries(labels)) args.push('--label', `${key}=${value}`);
  args.push('--env', 'PYTHONDONTWRITEBYTECODE=1', '--entrypoint', 'python3', image, '-c', script, String(version));
  const result = await docker(args, { timeout: timeoutMs });
  let names;
  try { names = JSON.parse(result.stdout.trim()); }
  catch { throw new Error('invalid Odoo image addon inventory'); }
  if (!Array.isArray(names) || names.some((name) => typeof name !== 'string' || !/^[a-z][a-z0-9_]*$/.test(name))) {
    throw new Error('invalid Odoo image addon inventory');
  }
  return new Set(names);
}

async function validateAddonTree(directory) {
  let total = 0;
  async function visit(current) {
    const entries = await fs.readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      if (entry.isDirectory() && SKIP_DIRS.has(entry.name)) continue;
      const fullPath = path.join(current, entry.name);
      const info = await fs.lstat(fullPath);
      if (info.isSymbolicLink()) throw new Error('addon trees cannot contain symbolic links');
      if (info.isDirectory()) await visit(fullPath);
      else if (info.isFile() && info.nlink === 1) {
        total += info.size;
        if (total > MAX_ADDON_BYTES) throw new Error('local addons exceed the 64 MiB upload limit');
      } else throw new Error('addon trees cannot contain hardlinks or special files');
    }
  }
  await visit(directory);
  return total;
}

async function copyAddonTree(source, destination) {
  const sourceInfo = await fs.lstat(source);
  if (!sourceInfo.isDirectory() || sourceInfo.isSymbolicLink()) throw new Error('local addon root is not a directory');
  await fs.mkdir(destination, { mode: (sourceInfo.mode & 0o777) | 0o555, recursive: false });
  async function visit(sourceDir, destinationDir) {
    for (const entry of await fs.readdir(sourceDir, { withFileTypes: true })) {
      if (entry.isDirectory() && SKIP_DIRS.has(entry.name)) continue;
      const sourcePath = path.join(sourceDir, entry.name);
      const destinationPath = path.join(destinationDir, entry.name);
      const info = await fs.lstat(sourcePath);
      if (info.isSymbolicLink()) throw new Error('local addon contains a symbolic link');
      if (info.isDirectory()) {
        await fs.mkdir(destinationPath, { mode: (info.mode & 0o777) | 0o555 });
        await visit(sourcePath, destinationPath);
      } else if (info.isFile() && info.nlink === 1) {
        await fs.copyFile(sourcePath, destinationPath, fs.constants.COPYFILE_EXCL);
        await fs.chmod(destinationPath, (info.mode & 0o777) | 0o444);
      } else throw new Error('local addon contains a hardlink or special file');
    }
  }
  await visit(source, destination);
}

function shellQuote(value) {
  return `'${String(value).replaceAll("'", "'\\''")}'`;
}

function redactOutput(output, secrets) {
  let safe = output;
  for (const secret of secrets) {
    if (secret) safe = safe.replaceAll(secret, '[REDACTED]');
  }
  return safe;
}

async function waitFor(check, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (stopSignal) throw new Error('runner interrupted');
    try { if (await check()) return; } catch { /* service not ready */ }
    await sleep(1000);
  }
  throw new Error(`${label} readiness timeout`);
}

async function resolveImage(image) {
  const result = await docker(['image', 'inspect', '--format', '{{.Id}}', image], { allowFailure: true });
  if (result.code !== 0 || !result.stdout.trim()) throw new Error(`required local image is missing: ${image}`);
  return result.stdout.trim();
}

async function buildImage(tag, dockerfile, context, labels, timeoutMs) {
  const args = ['build', '--rm', '-t', tag];
  for (const [key, value] of Object.entries(labels)) args.push('--label', `${key}=${value}`);
  args.push('-f', dockerfile, context);
  const result = await docker(args, { timeout: timeoutMs, allowFailure: false });
  return result;
}

async function buildOdooImage(tag, dockerfile, repo, labels, timeoutMs, customDockerfile, version) {
  const skillDockerfile = path.join(SKILL_ROOT, 'dockerfiles', version, 'Dockerfile');
  if (customDockerfile || path.resolve(dockerfile) !== path.resolve(skillDockerfile)) {
    return buildImage(tag, dockerfile, repo, labels, timeoutMs);
  }
  const context = await fs.mkdtemp(path.join(os.tmpdir(), 'odoo-acceptance-image-'));
  try {
    await fs.copyFile(dockerfile, path.join(context, 'Dockerfile'));
    await fs.copyFile(path.join(repo, 'requirements.txt'), path.join(context, 'requirements.txt'));
    try {
      await fs.copyFile(path.join(repo, 'test-requirements.txt'), path.join(context, 'test-requirements.txt'));
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    try {
      const dependencyRequirements = await readRegularFile(
        path.join(repo, '.runtime', 'oca-dependencies', 'requirements.txt'),
      );
      const stagedRequirements = path.join(context, 'test-requirements.txt');
      let projectRequirements = '';
      try { projectRequirements = await fs.readFile(stagedRequirements, 'utf8'); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      const combinedRequirements = [projectRequirements.trimEnd(), dependencyRequirements.trimEnd()]
        .filter(Boolean).join('\n');
      await fs.writeFile(stagedRequirements, combinedRequirements ? `${combinedRequirements}\n` : '');
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    const unitRoot = path.join(SKILL_ROOT, 'unit');
    const unitContext = path.join(context, '.agents', 'skills', 'odoo-testcontainers', 'unit');
    await fs.mkdir(unitContext, { recursive: true });
    for (const directory of ['scripts', 'examples']) {
      await fs.cp(path.join(unitRoot, directory), path.join(unitContext, directory), { recursive: true });
    }
    return await buildImage(tag, path.join(context, 'Dockerfile'), context, labels, timeoutMs);
  } finally {
    await fs.rm(context, { recursive: true, force: true });
  }
}

async function startContainer(name, network, image, args, labels, timeoutMs, command = []) {
  const result = await docker(['run', '-d', '--name', name, '--network', network,
    ...Object.entries(labels).flatMap(([key, value]) => ['--label', `${key}=${value}`]),
    ...args, image, ...command], { timeout: timeoutMs });
  return result.stdout.trim();
}

function parseMetadata(output) {
  const lines = output.split(/\r?\n/).filter((line) => line.startsWith('ACCEPTANCE_METADATA='));
  if (lines.length > 1) throw new Error('fixture metadata was ambiguous');
  if (lines.length === 0) return {};
  const data = JSON.parse(lines[0].slice('ACCEPTANCE_METADATA='.length));
  if (!data || typeof data !== 'object' || Array.isArray(data)
    || Buffer.byteLength(JSON.stringify(data)) > 64 * 1024) {
    throw new Error('fixture metadata was invalid');
  }
  return data;
}

const crcTable = Uint32Array.from({ length: 256 }, (_, value) => {
  let crc = value;
  for (let bit = 0; bit < 8; bit += 1) crc = crc & 1 ? 0xedb88320 ^ (crc >>> 1) : crc >>> 1;
  return crc >>> 0;
});

function crc32(buffer) {
  let crc = 0xffffffff;
  for (const byte of buffer) crc = crcTable[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function redactBytes(input, secrets) {
  let output = input;
  for (const secret of secrets) {
    if (!secret) continue;
    const needle = Buffer.from(secret);
    const replacement = Buffer.from('[REDACTED]');
    let offset = 0;
    const chunks = [];
    let found = false;
    while (true) {
      const index = output.indexOf(needle, offset);
      if (index === -1) break;
      chunks.push(output.subarray(offset, index), replacement);
      offset = index + needle.length;
      found = true;
    }
    if (found) {
      chunks.push(output.subarray(offset));
      output = Buffer.concat(chunks);
    }
  }
  return output;
}

function redactZipArchive(archive, secrets) {
  let endOffset = -1;
  const searchFrom = Math.max(0, archive.length - 65_557);
  for (let offset = archive.length - 22; offset >= searchFrom; offset -= 1) {
    if (archive.readUInt32LE(offset) === 0x06054b50
      && offset + 22 + archive.readUInt16LE(offset + 20) === archive.length) {
      endOffset = offset;
      break;
    }
  }
  if (endOffset < 0 || archive.readUInt16LE(endOffset + 4) !== 0
    || archive.readUInt16LE(endOffset + 6) !== 0
    || archive.readUInt16LE(endOffset + 8) !== archive.readUInt16LE(endOffset + 10)) {
    throw new Error('trace archive has an invalid ZIP directory');
  }

  const entryCount = archive.readUInt16LE(endOffset + 10);
  const centralOffset = archive.readUInt32LE(endOffset + 16);
  const entries = [];
  let centralCursor = centralOffset;
  for (let index = 0; index < entryCount; index += 1) {
    if (archive.readUInt32LE(centralCursor) !== 0x02014b50) throw new Error('trace archive has an invalid ZIP entry');
    const flags = archive.readUInt16LE(centralCursor + 8) & ~0x0008;
    const method = archive.readUInt16LE(centralCursor + 10);
    const modifiedTime = archive.readUInt16LE(centralCursor + 12);
    const modifiedDate = archive.readUInt16LE(centralCursor + 14);
    const compressedSize = archive.readUInt32LE(centralCursor + 20);
    const uncompressedSize = archive.readUInt32LE(centralCursor + 24);
    const nameLength = archive.readUInt16LE(centralCursor + 28);
    const extraLength = archive.readUInt16LE(centralCursor + 30);
    const commentLength = archive.readUInt16LE(centralCursor + 32);
    const internalAttributes = archive.readUInt16LE(centralCursor + 36);
    const externalAttributes = archive.readUInt32LE(centralCursor + 38);
    const localOffset = archive.readUInt32LE(centralCursor + 42);
    if ([compressedSize, uncompressedSize, localOffset].includes(0xffffffff)) {
      throw new Error('trace archive uses unsupported ZIP64 entries');
    }
    const nextCentral = centralCursor + 46 + nameLength + extraLength + commentLength;
    if (nextCentral > archive.length || archive.readUInt32LE(localOffset) !== 0x04034b50) {
      throw new Error('trace archive has an invalid local ZIP entry');
    }
    const name = Buffer.from(archive.subarray(centralCursor + 46, centralCursor + 46 + nameLength));
    const localNameLength = archive.readUInt16LE(localOffset + 26);
    const localExtraLength = archive.readUInt16LE(localOffset + 28);
    const dataOffset = localOffset + 30 + localNameLength + localExtraLength;
    const compressed = archive.subarray(dataOffset, dataOffset + compressedSize);
    if (compressed.length !== compressedSize || (flags & 1)) throw new Error('trace archive entry is unreadable');
    let content;
    if (method === 0) content = Buffer.from(compressed);
    else if (method === 8) content = inflateRawSync(compressed, { maxOutputLength: 64 * 1024 * 1024 });
    else throw new Error('trace archive uses an unsupported compression method');
    if (content.length !== uncompressedSize) throw new Error('trace archive entry size is invalid');
    content = redactBytes(content, secrets);
    const compressedContent = method === 0 ? content : deflateRawSync(content);
    entries.push({
      name, flags, method, modifiedTime, modifiedDate, internalAttributes,
      externalAttributes, content, compressedContent, crc: crc32(content),
    });
    centralCursor = nextCentral;
  }

  if (entries.length > 0xffff) throw new Error('trace archive has too many ZIP entries');
  const localParts = [];
  const centralParts = [];
  let localOffset = 0;
  for (const entry of entries) {
    const localHeader = Buffer.alloc(30);
    localHeader.writeUInt32LE(0x04034b50, 0);
    localHeader.writeUInt16LE(20, 4);
    localHeader.writeUInt16LE(entry.flags, 6);
    localHeader.writeUInt16LE(entry.method, 8);
    localHeader.writeUInt16LE(entry.modifiedTime, 10);
    localHeader.writeUInt16LE(entry.modifiedDate, 12);
    localHeader.writeUInt32LE(entry.crc, 14);
    localHeader.writeUInt32LE(entry.compressedContent.length, 18);
    localHeader.writeUInt32LE(entry.content.length, 22);
    localHeader.writeUInt16LE(entry.name.length, 26);
    localParts.push(localHeader, entry.name, entry.compressedContent);

    const centralHeader = Buffer.alloc(46);
    centralHeader.writeUInt32LE(0x02014b50, 0);
    centralHeader.writeUInt16LE(20, 4);
    centralHeader.writeUInt16LE(20, 6);
    centralHeader.writeUInt16LE(entry.flags, 8);
    centralHeader.writeUInt16LE(entry.method, 10);
    centralHeader.writeUInt16LE(entry.modifiedTime, 12);
    centralHeader.writeUInt16LE(entry.modifiedDate, 14);
    centralHeader.writeUInt32LE(entry.crc, 16);
    centralHeader.writeUInt32LE(entry.compressedContent.length, 20);
    centralHeader.writeUInt32LE(entry.content.length, 24);
    centralHeader.writeUInt16LE(entry.name.length, 28);
    centralHeader.writeUInt16LE(0, 30);
    centralHeader.writeUInt16LE(0, 32);
    centralHeader.writeUInt16LE(0, 34);
    centralHeader.writeUInt16LE(entry.internalAttributes, 36);
    centralHeader.writeUInt32LE(entry.externalAttributes, 38);
    centralHeader.writeUInt32LE(localOffset, 42);
    centralParts.push(centralHeader, entry.name);
    localOffset += localHeader.length + entry.name.length + entry.compressedContent.length;
  }
  const centralDirectory = Buffer.concat(centralParts);
  if (localOffset > 0xffffffff || centralDirectory.length > 0xffffffff) {
    throw new Error('redacted trace archive exceeds the ZIP size limit');
  }
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(centralDirectory.length, 12);
  end.writeUInt32LE(localOffset, 16);
  return Buffer.concat([...localParts, centralDirectory, end]);
}

async function redactArtifactFiles(directory, secrets) {
  for (const entry of await fs.readdir(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    if (secrets.some((secret) => secret && entry.name.includes(secret))) {
      throw new Error('acceptance artifact name contains a generated credential');
    }
    if (entry.isDirectory()) await redactArtifactFiles(file, secrets);
    else if (entry.isFile()) {
      const original = await fs.readFile(file);
      const safe = entry.name.toLowerCase().endsWith('.zip')
        ? redactZipArchive(original, secrets)
        : redactBytes(original, secrets);
      await fs.writeFile(file, safe, { mode: 0o600 });
    }
  }
}

function summaryFromPlaywright(report) {
  const stats = report?.stats;
  if (!stats || !['expected', 'unexpected', 'skipped', 'flaky'].every((key) => Number.isInteger(stats[key]) && stats[key] >= 0)) {
    throw new Error('Playwright report was missing valid test counts');
  }
  const testCount = stats.expected + stats.unexpected + stats.skipped + stats.flaky;
  return {
    observed_test_count: testCount,
    observed_failure_count: stats.unexpected,
    observed_error_count: Array.isArray(report.errors) ? report.errors.length : 0,
    observed_test_status: stats.unexpected ? 'FAILURES_OBSERVED' : (testCount ? 'SUCCESS_OBSERVED' : 'NO_TESTS_OBSERVED'),
  };
}

async function manualWait() {
  const terminal = readline.createInterface({ input: process.stdin, output: process.stdout });
  activeTerminal = terminal;
  try {
    await terminal.question('Manual acceptance finished. Press Enter to stop Odoo and clean up. ');
  } catch (error) {
    if (!stopSignal) throw error;
  } finally {
    activeTerminal = null;
    terminal.close();
  }
}

async function copyArtifactsSafely(container, source, destination, staging, secrets) {
  const copied = await docker(['cp', `${container}:${source}/.`, staging], { allowFailure: true });
  if (copied.code !== 0) return false;

  let totalBytes = 0;
  let entries = 0;
  async function validate(directory) {
    const children = await fs.readdir(directory, { withFileTypes: true });
    for (const child of children) {
      if (child.name === '.' || child.name === '..' || child.name.includes(path.sep)) throw new Error('invalid artifact name');
      entries += 1;
      if (entries > 2000) throw new Error('too many acceptance artifact files');
      const file = path.join(directory, child.name);
      const info = await fs.lstat(file);
      if (info.isSymbolicLink()) throw new Error('acceptance artifacts contain a link');
      if (info.isDirectory()) await validate(file);
      else if (info.isFile()) {
        if (info.nlink !== 1) throw new Error('acceptance artifacts contain a hardlink');
        if (info.size > 32 * 1024 * 1024) throw new Error('acceptance artifact exceeds the file size limit');
        totalBytes += info.size;
        if (totalBytes > 64 * 1024 * 1024) throw new Error('acceptance artifacts exceed the size limit');
      } else throw new Error('acceptance artifacts contain a special file');
    }
  }
  await validate(staging);
  await redactArtifactFiles(staging, secrets);
  await validate(staging);
  await fs.mkdir(destination, { mode: 0o700 });
  async function copy(sourceDir, destinationDir) {
    for (const entry of await fs.readdir(sourceDir, { withFileTypes: true })) {
      const src = path.join(sourceDir, entry.name);
      const dest = path.join(destinationDir, entry.name);
      const info = await fs.lstat(src);
      if (info.isDirectory()) {
        await fs.mkdir(dest, { mode: 0o700 });
        await copy(src, dest);
      } else {
        await fs.copyFile(src, dest, fs.constants.COPYFILE_EXCL);
        await fs.chmod(dest, 0o600);
      }
    }
  }
  await copy(staging, destination);
  return entries > 0;
}

async function hasTraceArchive(directory) {
  for (const entry of await fs.readdir(directory, { withFileTypes: true })) {
    if (entry.isDirectory() && await hasTraceArchive(path.join(directory, entry.name))) return true;
    if (entry.isFile() && entry.name.toLowerCase() === 'trace.zip') return true;
  }
  return false;
}

async function removeIfPresent(kind, name) {
  const inspect = await docker([kind, 'inspect', name], { allowFailure: true });
  if (inspect.code !== 0) return true;
  const removed = await docker([kind, 'rm', '-f', name], { allowFailure: true });
  return removed.code === 0;
}

async function main() {
  let options;
  try { options = parseArgs(process.argv.slice(2)); }
  catch (error) { console.error(JSON.stringify({ status: 'BLOCKED', reason: 'INVALID_ARGUMENTS' })); return 2; }
  if (options.help) { process.stdout.write(help()); return 0; }

  let repo;
  try { repo = await fs.realpath(options.repo); }
  catch { console.error(JSON.stringify({ status: 'BLOCKED', reason: 'INVALID_REPOSITORY' })); return 2; }

  let projectSettings;
  try { projectSettings = await readProjectSettings(repo); }
  catch {
    console.error(JSON.stringify({ status: 'BLOCKED', reason: 'INVALID_CONFIGURATION' }));
    return 2;
  }
  options.postgresVersion ??= projectSettings.postgresVersion;
  options.timeout ??= projectSettings.timeoutSeconds;
  options.captureLogs ||= projectSettings.captureLogs;
  options.reportDir ??= projectSettings.reportDirectory;
  const runId = crypto.randomUUID().replaceAll('-', '');
  const marker = `ACCEPTANCE-${runId.slice(0, 12).toUpperCase()}`;
  const dbPassword = crypto.randomBytes(24).toString('base64url');
  const sensitiveValues = [dbPassword];
  let actorCredentials = {};
  let caseMetadata;
  const database = `tc_acceptance_${options.module.slice(0, 20)}_${runId.slice(0, 8)}`;
  const names = {
    network: `odoo-acceptance-net-${runId.slice(0, 10)}`,
    manualNetwork: `odoo-acceptance-host-${runId.slice(0, 10)}`,
    postgres: `odoo-acceptance-pg-${runId.slice(0, 10)}`,
    odoo: `odoo-acceptance-app-${runId.slice(0, 10)}`,
    playwright: `odoo-acceptance-browser-${runId.slice(0, 10)}`,
  };
  const labels = { 'managed-by': 'odoo-testcontainers', 'test-session': runId };
  let stage = 'CASE_VALIDATION_FAILED';
  let addonDir;
  let acceptanceDir;
  let addons;
  let addonUploadDir;
  let specPath;
  let testPath;
  let fixturePath;
  let odooDockerfile;
  let playwrightDockerfile;
  let odooImage = options.odooImage;
  let playwrightImage = options.playwrightImage;
  let postgresImage;
  postgresImage = `postgres:${options.postgresVersion}`;
  let metadata;
  let hostPort;
  let hostPortReachable;
  let observedPortBinding;
  let observedPortExitCode;
  let reportPath;
  let artifactsCopied = false;
  let dockerTouched = false;
  let databaseCreated = false;
  let serverStarted = false;
  let result = 'UNKNOWN_ERROR';
  let evidence = 'NOT_VERIFIED';
  let diagnostic = null;
  let cleanup = 'PASS';
  let phase = 'provisioning';
  let observedExitCode;
  let observedTests;
  let observedModuleState;
  let containerLog = null;
  const startedAt = Date.now();

  try {
    addonDir = await discoverAddon(repo, options.module);
    acceptanceDir = path.join(addonDir, 'tests', 'acceptance');
    if (options.listCases) {
      const cases = await acceptanceCases(acceptanceDir, repo, options);
      console.log(JSON.stringify({ status: cases.length ? 'DISCOVERED' : 'UNSUPPORTED',
        reason: cases.length ? undefined : 'ACCEPTANCE_SPECS_MISSING',
        mode: 'acceptance', module: options.module, cases }));
      return 0;
    }
    specPath = path.join(acceptanceDir, 'specs', `test_scenario_${options.case}.md`);
    testPath = path.join(acceptanceDir, 'tests', `test_scenario_${options.case}.ts`);
    const markdown = await readRegularFile(specPath);
    caseMetadata = parseCaseMetadata(markdown);
    if (caseMetadata.addon !== options.module) {
      console.error(JSON.stringify({ status: 'BLOCKED', reason: 'ADDON_DOES_NOT_MATCH_SPEC' }));
      return 2;
    }
    if (caseMetadata.approval !== 'Approved') {
      console.error(JSON.stringify({ status: 'BLOCKED', reason: 'CASE_NOT_APPROVED' }));
      return 2;
    }
    if (!caseMetadata.version || !/^(13|14|15|16|17|18|19|20)$/.test(caseMetadata.version)) {
      console.error(JSON.stringify({ status: 'BLOCKED', reason: 'UNSUPPORTED_ODOO_VERSION' }));
      return 2;
    }
    if (options.odooVersion && options.odooVersion !== caseMetadata.version) {
      console.error(JSON.stringify({ status: 'BLOCKED', reason: 'ODOO_VERSION_DOES_NOT_MATCH_SPEC' }));
      return 2;
    }
    options.odooVersion = caseMetadata.version;
    const dependencySync = await run('bash', [
      path.join(SKILL_ROOT, 'lib', 'sync_oca_dependencies.sh'),
      repo, caseMetadata.version,
    ], { timeout: Math.min(options.timeout * 1000, 600_000) });
    const dependencyPaths = dependencySync.stdout.split(/\r?\n/).filter(Boolean)
      .map((name) => path.join(repo, '.runtime', 'oca-dependencies', 'repos', name));
    projectSettings.addonPaths = await resolveAddonPaths(
      repo, [...projectSettings.addonPaths, ...dependencyPaths],
    );
    if (caseMetadata.actors.length === 0) throw new Error('approved acceptance spec must declare at least one UI actor');
    actorCredentials = Object.fromEntries(caseMetadata.actors.map(({ username }) => [username, crypto.randomBytes(24).toString('base64url')]));
    sensitiveValues.push(...Object.values(actorCredentials));
    if (!options.manual) await readRegularFile(testPath);
    await readRegularFile(path.join(acceptanceDir, 'playwright.config.ts'));
    if (caseMetadata.fixture) {
      if (!caseMetadata.fixture.startsWith('fixtures/')) throw new Error('fixture path must be inside fixtures/');
      fixturePath = path.resolve(acceptanceDir, caseMetadata.fixture);
      if (!isWithin(path.join(acceptanceDir, 'fixtures'), fixturePath)) throw new Error('fixture path must be inside fixtures/');
      await readRegularFile(fixturePath);
    }

    odooDockerfile = options.odooDockerfile
      ? path.resolve(repo, options.odooDockerfile)
      : path.join(SKILL_ROOT, 'dockerfiles', options.odooVersion, 'Dockerfile');
    await fs.access(odooDockerfile);
    playwrightDockerfile = options.playwrightDockerfile
      ? path.resolve(repo, options.playwrightDockerfile)
      : path.join(acceptanceDir, 'Dockerfile');
    if (!odooImage) await fs.access(odooDockerfile);
    if (!playwrightImage) await fs.access(playwrightDockerfile);
    stage = 'ADDON_SOURCE_VALIDATION_FAILED';
    addons = await selectedAddons(repo, addonDir, projectSettings.addonPaths);

    if (options.dryRun) {
      console.log(JSON.stringify({ status: 'NOT_RUN', mode: 'acceptance', module: options.module,
        case: `test_scenario_${options.case}`, addon: path.relative(repo, addonDir),
        spec: path.relative(repo, specPath), test: options.manual ? null : path.relative(repo, testPath) }));
      return 0;
    }

    const reportBase = path.resolve(repo, options.reportDir ?? '.runtime/test-results');
    stage = 'REPORT_SETUP_FAILED';
    await ensureReportRoot(repo, reportBase);
    reportPath = path.join(reportBase, runId);

    stage = 'DOCKER_PREFLIGHT_FAILED';
    dockerTouched = true;
    const daemon = await docker(['info', '--format', '{{.ID}}'], { timeout: 30_000 });
    if (!daemon.stdout.trim()) throw new Error('Docker daemon id unavailable');
    await resolveImage(postgresImage);

    stage = 'IMAGE_BUILD_FAILED';
    if (!odooImage) {
      odooImage = `odoo-testcontainers-acceptance-odoo${options.odooVersion}:local`;
      await buildOdooImage(odooImage, odooDockerfile, repo, labels, options.timeout * 1000,
        options.odooDockerfile, options.odooVersion);
    }
    if (!playwrightImage) {
      playwrightImage = 'odoo-testcontainers-acceptance-playwright:local';
      await buildImage(playwrightImage, playwrightDockerfile, acceptanceDir, labels, options.timeout * 1000);
    }
    await resolveImage(odooImage);
    await resolveImage(playwrightImage);
    stage = 'ADDON_SOURCE_VALIDATION_FAILED';
    const imageAddons = projectSettings.addonPaths.length
      ? await imageAddonNames(odooImage, options.odooVersion, labels, options.timeout * 1000)
      : new Set();
    addons = await selectedAddons(repo, addonDir, projectSettings.addonPaths, imageAddons);
    let selectedBytes = 0;
    for (const [, directory] of addons) {
      selectedBytes += await validateAddonTree(directory);
      if (selectedBytes > MAX_ADDON_BYTES) throw new Error('local addon dependency closure exceeds the 64 MiB upload limit');
    }
    addonUploadDir = await fs.mkdtemp(path.join(os.tmpdir(), 'odoo-acceptance-addons-'));
    for (const [name, directory] of addons) {
      await copyAddonTree(directory, path.join(addonUploadDir, name));
    }

    stage = 'NETWORK_SETUP_FAILED';
    await docker(['network', 'create', '--internal', ...Object.entries(labels).flatMap(([key, value]) => ['--label', `${key}=${value}`]), names.network]);
    if (options.manual) {
      await docker(['network', 'create', '--driver', 'bridge',
        '--opt', 'com.docker.network.bridge.enable_ip_masquerade=false',
        ...Object.entries(labels).flatMap(([key, value]) => ['--label', `${key}=${value}`]), names.manualNetwork]);
    }

    stage = 'CONTAINER_OPERATION_FAILED';
    const sessionLabels = {
      ...labels,
      'acceptance-mode': options.manual ? 'manual' : 'automated',
      'acceptance-module': options.module,
      'acceptance-case': options.case,
    };
    await startContainer(names.postgres, names.network, postgresImage, [
      '--network-alias', 'db', '--memory', '512m', '--cpus', '2',
      '--env', 'POSTGRES_USER=odoo', `--env=POSTGRES_PASSWORD=${dbPassword}`,
    ], sessionLabels, options.timeout * 1000);
    await waitFor(async () => (await docker(['exec', names.postgres, 'pg_isready', '-U', 'odoo'], { allowFailure: true })).code === 0,
      Math.min(options.timeout, 120) * 1000, 'PostgreSQL');

    const publishArgs = options.manual
      ? ['--publish', options.hostPort ? `127.0.0.1:${options.hostPort}:8069` : '127.0.0.1::8069']
      : [];
    await startContainer(names.odoo, options.manual ? names.manualNetwork : names.network, odooImage, [
      '--network-alias', 'odoo', '--memory', '2g', '--cpus', '2',
      ...publishArgs, '--env', `PASSWORD=${dbPassword}`,
      '--entrypoint', 'sh',
    ], { ...sessionLabels, 'acceptance-role': 'odoo' }, options.timeout * 1000, ['-c', 'sleep infinity']);
    if (options.manual) await docker(['network', 'connect', '--alias', 'odoo', names.network, names.odoo]);
    await docker(['exec', names.odoo, 'mkdir', '-p', '/mnt/extra-addons']);
    for (const [name] of addons) {
      await docker(['cp', path.join(addonUploadDir, name), `${names.odoo}:/mnt/extra-addons/`], { timeout: options.timeout * 1000 });
    }

    await startContainer(names.playwright, names.network, playwrightImage, [
      '--network-alias', 'playwright', '--memory', '2g', '--cpus', '2',
      '--entrypoint', 'sh',
    ], { ...sessionLabels, 'acceptance-role': 'playwright' }, options.timeout * 1000, ['-c', 'sleep infinity']);

    stage = 'DATABASE_CREATE_FAILED';
    await docker(['exec', names.postgres, 'createdb', '-U', 'odoo', database]);
    databaseCreated = true;
    const appArgs = [
      '--database=' + database, '--db_host=db', '--db_user=odoo', `--db_password=${dbPassword}`,
      '--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons',
    ];
    stage = 'MODULE_INSTALL_FAILED';
    const install = await docker(['exec', '--user', 'odoo', names.odoo, 'odoo', ...appArgs,
      '--init=' + options.module, '--without-demo=all', '--stop-after-init', '--no-http', '--logfile=/dev/stdout'],
    { timeout: options.timeout * 1000, allowFailure: true });
    if (options.captureLogs) containerLog = redactOutput(install.stdout + install.stderr, sensitiveValues) || null;
    if (install.code !== 0) {
      throw new Error('addon installation command failed');
    }
    stage = 'MODULE_STATE_CHECK_FAILED';
    const moduleState = await docker(['exec', names.postgres, 'psql', '-X', '-v', 'ON_ERROR_STOP=1',
      '-U', 'odoo', '-d', database, '-At', '-c',
      `SELECT state FROM ir_module_module WHERE name = '${options.module}'`], { allowFailure: true });
    if (moduleState.code !== 0) {
      if (options.captureLogs) containerLog = redactOutput(moduleState.stdout + moduleState.stderr, sensitiveValues);
      throw new Error('unable to verify addon installation state');
    }
    const installedState = moduleState.stdout.trim();
    observedModuleState = installedState || 'MISSING';
    if (installedState !== 'installed') {
      stage = 'ADDON_NOT_INSTALLED';
      throw new Error('addon installation state was not installed');
    }

    let publicUrl = null;
    if (options.manual) {
      stage = 'ODOO_PORT_SETUP_FAILED';
      const portResult = await docker(['port', names.odoo, '8069/tcp'], { allowFailure: true });
      observedPortExitCode = portResult.code;
      if (portResult.code !== 0) throw new Error('Docker could not read the Odoo port binding');
      const binding = portResult.stdout.trim().split(/\r?\n/)[0];
      const portMatch = binding.match(/:(\d+)$/);
      if (!portMatch) throw new Error('Odoo host port was not assigned');
      observedPortBinding = '127.0.0.1:' + portMatch[1];
      hostPort = Number(portMatch[1]);
      publicUrl = `http://127.0.0.1:${hostPort}`;
    }

    stage = 'ODOO_START_FAILED';
    const serverArgs = [...appArgs, '--http-interface=0.0.0.0', '--http-port=8069', '--logfile=/tmp/odoo_acceptance.log'];
    const serverCommand = `odoo ${serverArgs.map(shellQuote).join(' ')} > /dev/null 2>&1 & echo $! > /tmp/odoo_acceptance.pid`;
    await docker(['exec', '--user', 'odoo', names.odoo, 'sh', '-c', serverCommand]);
    serverStarted = true;
    await waitFor(async () => {
      const probe = `fetch('http://odoo:8069/web/login?db=${database}').then(r => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))`;
      return (await docker(['exec', names.playwright, 'node', '-e', probe], { allowFailure: true, timeout: 10_000 })).code === 0;
    }, Math.min(options.timeout, 120) * 1000, 'Odoo HTTP');
    if (options.manual) {
      try {
        const response = await fetch(`${publicUrl}/web/login?db=${encodeURIComponent(database)}`, { signal: AbortSignal.timeout(3000) });
        hostPortReachable = response.ok;
      } catch { hostPortReachable = false; }
    }

    metadata = {};
    if (fixturePath) {
      stage = 'FIXTURE_SETUP_FAILED';
      const actorCredentialsJson = JSON.stringify(actorCredentials);
      const fixtureEnv = [
        'ODOO_URL=http://odoo:8069', `ODOO_DATABASE=${database}`,
        `ODOO_ACTOR_CREDENTIALS_JSON=${actorCredentialsJson}`, `ACCEPTANCE_MARKER=${marker}`,
      ];
      const fixtureRelativePath = path.relative(acceptanceDir, fixturePath).split(path.sep).join('/');
      const fixtureOutput = await docker(['exec', '--user', 'pwuser', ...fixtureEnv.flatMap((value) => ['-e', value]),
        names.playwright, 'node', `/workspace/${fixtureRelativePath}`],
      { timeout: options.timeout * 1000, allowFailure: true });
      if (fixtureOutput.code !== 0) {
        if (options.captureLogs) containerLog = redactOutput(fixtureOutput.stdout + fixtureOutput.stderr, sensitiveValues);
        throw new Error('Node fixture setup failed');
      }
      metadata = parseMetadata(fixtureOutput.stdout);
    }

    if (options.manual) {
      const firstActor = caseMetadata.actors[0];
      const agentEnvironment = [
        'export ODOO_URL=http://odoo:8069',
        `export ODOO_DATABASE=${database}`,
        `export ODOO_ACTOR_LOGIN=${firstActor.username}`,
        `export ODOO_ACTOR_PASSWORD=${actorCredentials[firstActor.username]}`,
      ].join('\n') + '\n';
      await docker(['exec', '-i', '--user', 'pwuser', names.playwright, 'sh', '-c',
        'umask 077; cat > /tmp/odoo_acceptance_agent.env'], { input: agentEnvironment });
      phase = 'target';
      process.stdout.write(JSON.stringify({
        status: 'MANUAL_SESSION_READY', run_id: runId, mode: 'acceptance',
          case: `test_scenario_${options.case}`, url: `${publicUrl}/web/login?db=${encodeURIComponent(database)}`,
          database, username: firstActor.username, password: actorCredentials[firstActor.username], marker,
        playwright_container: names.playwright,
        host_port_reachable_from_runner: hostPortReachable,
        instructions: 'Use the approved Markdown case. Press Enter here when finished to stop Odoo and clean up.',
      }) + '\n');
      await manualWait();
      result = stopSignal ? 'UNKNOWN_ERROR' : 'MANUAL_SESSION';
      evidence = 'MANUAL_SESSION';
      phase = 'target_evaluated';
    } else {
      phase = 'target';
      stage = 'PLAYWRIGHT_RUN_FAILED';
      const testEnv = [
        'ODOO_URL=http://odoo:8069', `ODOO_DATABASE=${database}`,
        `ODOO_ACTOR_CREDENTIALS_JSON=${JSON.stringify(actorCredentials)}`,
        `ACCEPTANCE_METADATA_JSON=${JSON.stringify(metadata)}`,
        ...(metadata.waiting_action_id ? [`ODOO_WAITING_ACTION_ID=${metadata.waiting_action_id}`] : []),
        `ACCEPTANCE_MARKER=${marker}`,
      ];
      const test = await docker(['exec', '--user', 'pwuser', ...testEnv.flatMap((value) => ['-e', value]),
        names.playwright, 'npm', 'test', '--', '--trace=retain-on-failure', `tests/test_scenario_${options.case}.ts`],
      { timeout: options.timeout * 1000, allowFailure: true });
      observedExitCode = test.code;
      if (options.captureLogs) containerLog = redactOutput(test.stdout + test.stderr, sensitiveValues) || null;
      stage = 'ARTIFACT_CAPTURE_FAILED';
      const reportText = await docker(['exec', names.playwright, 'cat', '/workspace/test-results/report.json'], { timeout: 30_000 });
      observedTests = summaryFromPlaywright(JSON.parse(reportText.stdout));
      reportPath = path.join(path.resolve(repo, options.reportDir ?? '.runtime/test-results'), runId);
      await fs.mkdir(reportPath, { mode: 0o700 });
      const staging = path.join(path.dirname(reportPath), `.staging-${runId}`);
      await fs.mkdir(staging, { mode: 0o700 });
      try {
        artifactsCopied = await copyArtifactsSafely(
          names.playwright, '/workspace/test-results/artifacts', path.join(reportPath, 'artifacts'), staging,
          sensitiveValues,
        );
        if (observedTests.observed_failure_count > 0
          && !await hasTraceArchive(path.join(reportPath, 'artifacts'))) {
          throw new Error('failed Playwright test did not produce a replay trace');
        }
      } finally {
        await fs.rm(staging, { recursive: true, force: true });
      }
      if (test.code === 0 && observedTests.observed_test_count > 0) {
        evidence = 'OBSERVED_SUCCESS_NOT_VERIFIED';
        result = options.trustAddons ? 'PASS' : 'UNKNOWN_ERROR';
      } else if (observedTests.observed_failure_count > 0) {
        evidence = 'TEST_ASSERTION_FAILED';
        result = options.trustAddons ? 'TEST_ASSERTION_FAILED' : 'UNKNOWN_ERROR';
      } else if (observedTests.observed_test_count === 0) {
        evidence = 'NO_TESTS_EXECUTED';
        result = options.trustAddons ? 'NO_TESTS_EXECUTED' : 'UNKNOWN_ERROR';
      }
      phase = 'target_evaluated';
    }
  } catch (error) {
    diagnostic = stage;
    if (stopSignal) diagnostic = 'RUNNER_INTERRUPTED';
    if (stage === 'CASE_VALIDATION_FAILED') diagnostic = 'INVALID_ACCEPTANCE_CASE';
    else if (stage === 'DOCKER_PREFLIGHT_FAILED') diagnostic = 'DOCKER_UNAVAILABLE';
    if (options.captureLogs && names.odoo) {
      try {
        const logs = await docker(['exec', names.odoo, 'cat', '/tmp/odoo_acceptance.log'], { allowFailure: true });
        const dockerLogs = await docker(['logs', '--tail', '1000', names.odoo], { allowFailure: true });
        containerLog = redactOutput([containerLog, logs.stdout, dockerLogs.stdout].filter(Boolean).join('\n'), sensitiveValues) || null;
      } catch { /* best effort */ }
    }
  } finally {
    let cleanupFailed = false;
    if (options.captureLogs && names.postgres) {
      try {
        const logs = await docker(['logs', '--tail', '1000', names.postgres], { allowFailure: true });
        containerLog ??= redactOutput(logs.stdout, sensitiveValues) || null;
      } catch { /* best effort */ }
    }
    const retainOnFailure = projectSettings.keepOnFailure && result !== 'PASS' && result !== 'MANUAL_SESSION';
    if (retainOnFailure) cleanup = 'RETAINED_ON_FAILURE';
    else {
    if (serverStarted) {
      const stop = `if [ -f /tmp/odoo_acceptance.pid ]; then p=$(cat /tmp/odoo_acceptance.pid); kill -TERM "$p" 2>/dev/null || true; i=0; while kill -0 "$p" 2>/dev/null && [ "$i" -lt 15 ]; do sleep 1; i=$((i+1)); done; kill -KILL "$p" 2>/dev/null || true; rm -f /tmp/odoo_acceptance.pid; fi`;
      try { await docker(['exec', '--user', 'odoo', names.odoo, 'sh', '-c', stop]); } catch { cleanupFailed = true; }
    }
    if (databaseCreated) {
      try {
        const terminate = `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${database}' AND pid <> pg_backend_pid()`;
        await docker(['exec', names.postgres, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'odoo', '-d', 'postgres', '-c', terminate]);
        await docker(['exec', names.postgres, 'dropdb', '--if-exists', '-U', 'odoo', database]);
      } catch { cleanupFailed = true; if (!diagnostic) diagnostic = 'DATABASE_DROP_FAILED'; }
    }
    if (dockerTouched) {
      for (const name of [names.playwright, names.odoo, names.postgres]) {
        try { if (!await removeIfPresent('container', name)) cleanupFailed = true; }
        catch { cleanupFailed = true; }
      }
      try { if (!await removeIfPresent('network', names.network)) cleanupFailed = true; }
      catch { cleanupFailed = true; }
      try { if (!await removeIfPresent('network', names.manualNetwork)) cleanupFailed = true; }
      catch { cleanupFailed = true; }
    }
    if (cleanupFailed) cleanup = 'CLEANUP_FAILED';
    }
    if (addonUploadDir) {
      try { await fs.rm(addonUploadDir, { recursive: true, force: true }); }
      catch { cleanup = 'CLEANUP_FAILED'; }
    }
    if (!projectSettings.checkCleanup && !retainOnFailure) cleanup = null;
  }

  const summary = {
    run_id: runId, result, cleanup, phase, provisional_evidence: evidence,
    mode: 'acceptance', module: options.module, case: options.case,
    spec: path.relative(repo, specPath), database,
    odoo_version: options.odooVersion, postgres_version: options.postgresVersion,
    trusted_addons: options.trustAddons, capture_logs: options.captureLogs,
    cleanup_check_enabled: projectSettings.checkCleanup,
    artifacts_copied: artifactsCopied,
    duration_seconds: Math.round((Date.now() - startedAt) / 10) / 100,
    diagnostic: stopSignal ? 'RUNNER_INTERRUPTED' : diagnostic,
    ...(cleanup === 'RETAINED_ON_FAILURE' ? {
      retained_resources: { containers: [names.postgres, names.odoo, names.playwright],
        networks: [names.network, ...(options.manual ? [names.manualNetwork] : [])] },
    } : {}),
    ...(observedTests ?? {}),
    ...(observedModuleState === undefined ? {} : { observed_module_state: observedModuleState }),
    ...(observedPortBinding === undefined ? {} : { observed_port_binding: observedPortBinding }),
    ...(observedPortExitCode === undefined ? {} : { observed_port_command_exit_code: observedPortExitCode }),
    ...(observedExitCode === undefined ? {} : { observed_exit_code: observedExitCode }),
  };
  const reportBase = path.resolve(repo, options.reportDir ?? '.runtime/test-results');
  if (!isWithin(path.resolve(repo, '.runtime/test-results'), reportBase)) summary.report_error = true;
  else {
    try {
      reportPath ??= path.join(reportBase, runId);
      await ensureReportRoot(repo, reportBase);
      await fs.mkdir(reportPath, { recursive: true, mode: 0o700 });
      await fs.writeFile(path.join(reportPath, 'summary.json'), JSON.stringify(summary, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
      if (!artifactsCopied) await fs.rm(path.join(reportPath, 'artifacts'), { recursive: true, force: true });
      if (containerLog && options.captureLogs) await fs.writeFile(path.join(reportPath, 'runner.log'), containerLog.slice(0, 4 * 1024 * 1024), { mode: 0o600, flag: 'wx' });
    } catch { summary.report_error = true; }
  }
  console.log(JSON.stringify(summary));
  return (result === 'PASS' || result === 'MANUAL_SESSION')
    && (!projectSettings.checkCleanup || cleanup === 'PASS') && !summary.report_error ? 0 : 1;
}

export { readProjectSettings, resolveAddonPaths, selectedAddons };

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().then((code) => { process.exitCode = code; }).catch(() => {
    console.error(JSON.stringify({ status: 'UNKNOWN_ERROR', mode: 'acceptance' }));
    process.exitCode = 1;
  });
}
