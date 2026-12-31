import fs from 'node:fs';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { ODOO_VERSIONS, POSTGRES_VERSIONS, defaultPostgres } from './versions.mjs';
import { syncDependencyRepositories } from './repository_dependencies.mjs';

export const DEFAULTS = Object.freeze({
  odoo_version: '13', postgres_version: '11', addon_paths: [], timeout: 900,
  report_dir: '.runtime/test-results', keep_on_failure: false,
  ryuk_disabled: false, check_cleanup: true, capture_logs: false, host_repo_path: null,
});

const SECTIONS = {
  odoo: { version: 'odoo_version', addons_paths: 'addon_paths' },
  postgres: { version: 'postgres_version' },
  docker: { host_repo_path: 'host_repo_path' },
  testing: {
    timeout_seconds: 'timeout', keep_on_failure: 'keep_on_failure',
    ryuk_disabled: 'ryuk_disabled', check_cleanup: 'check_cleanup', capture_logs: 'capture_logs',
  },
  reports: { directory: 'report_dir' },
};

function withoutComment(value) {
  let quote = null;
  for (let i = 0; i < value.length; i += 1) {
    const ch = value[i];
    if (quote === "'") {
      if (ch === "'" && value[i + 1] === "'") { i += 1; continue; }
      if (ch === "'") quote = null;
    } else if (quote === '"') {
      if (ch === '\\') { i += 1; continue; }
      if (ch === '"') quote = null;
    } else if (ch === "'" || ch === '"') quote = ch;
    else if (ch === '#' && (i === 0 || /\s/.test(value[i - 1]))) return value.slice(0, i).trimEnd();
  }
  return value.trimEnd();
}

function splitFlowList(source) {
  const values = [];
  let start = 0;
  let quote = null;
  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i];
    if (quote === "'") {
      if (ch === "'" && source[i + 1] === "'") { i += 1; continue; }
      if (ch === "'") quote = null;
    } else if (quote === '"') {
      if (ch === '\\') { i += 1; continue; }
      if (ch === '"') quote = null;
    } else if (ch === "'" || ch === '"') quote = ch;
    else if (ch === ',') { values.push(source.slice(start, i)); start = i + 1; }
  }
  values.push(source.slice(start));
  return values.map((value) => parseScalar(value));
}

function parseScalar(raw) {
  const value = withoutComment(raw).trim();
  if (value === '[]') return [];
  if (value.startsWith('[') && value.endsWith(']')) return splitFlowList(value.slice(1, -1));
  if (value.startsWith("'")) {
    if (!value.endsWith("'") || value.length < 2) throw new Error('invalid YAML string');
    return value.slice(1, -1).replaceAll("''", "'");
  }
  if (value.startsWith('"')) {
    try { return JSON.parse(value); } catch { throw new Error('invalid YAML string'); }
  }
  if (value === 'null' || value === '~') return null;
  if (value === 'true') return true;
  if (value === 'false') return false;
  if (/^-?(?:0|[1-9][0-9]*)$/.test(value)) return Number(value);
  if (/^[>|]$/.test(value) || value.startsWith('{')) throw new Error('unsupported YAML value');
  return value;
}

function parseConfig(source) {
  const data = {};
  let section = null;
  let listKey = null;
  for (const rawLine of source.split(/\r?\n/)) {
    if (!rawLine.trim() || /^\s*#/.test(rawLine)) continue;
    const top = /^([A-Za-z0-9_-]+):(?:\s*(?:#.*)?)$/.exec(rawLine);
    if (top) {
      section = top[1];
      if (Object.hasOwn(data, section)) throw new Error('duplicate configuration section');
      data[section] = {};
      listKey = null;
      continue;
    }
    const child = /^  ([A-Za-z0-9_-]+):(?:[ \t]*(.*))$/.exec(rawLine);
    if (child && section) {
      const [, key, rawValue] = child;
      if (Object.hasOwn(data[section], key)) throw new Error('duplicate configuration option');
      const value = rawValue.trim();
      if (value === '') {
        data[section][key] = [];
        listKey = key;
      } else {
        data[section][key] = parseScalar(value);
        listKey = null;
      }
      continue;
    }
    const item = /^    -\s*(.+)$/.exec(rawLine);
    if (item && section && listKey && Array.isArray(data[section][listKey])) {
      data[section][listKey].push(parseScalar(item[1]));
      continue;
    }
    throw new Error('invalid configuration structure');
  }
  return data;
}

function isInside(parent, child) {
  const relative = path.relative(parent, child);
  return relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative));
}

export function loadConfig(repo, explicit = null, overrides = {}) {
  const root = fs.realpathSync(repo);
  const configPath = explicit ? path.resolve(explicit) : path.join(root, '.odoo-testcontainers.yaml');
  const result = { ...DEFAULTS, addon_paths: [] };
  let postgresExplicit = false;
  let hostRepoPathExplicit = false;
  if (explicit || fs.existsSync(configPath)) {
    const data = parseConfig(fs.readFileSync(configPath, 'utf8'));
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('configuration must be a mapping');
    for (const [section, values] of Object.entries(data)) {
      if (!Object.hasOwn(SECTIONS, section) || !values || typeof values !== 'object' || Array.isArray(values)) {
        throw new Error('unsupported configuration section');
      }
      for (const [key, value] of Object.entries(values)) {
        if (!Object.hasOwn(SECTIONS[section], key)) throw new Error('unsupported configuration option');
        result[SECTIONS[section][key]] = value;
        if (section === 'postgres' && key === 'version') postgresExplicit = true;
        if (section === 'docker' && key === 'host_repo_path') hostRepoPathExplicit = true;
      }
    }
  }
  for (const key of Object.keys(overrides)) {
    if (!Object.hasOwn(DEFAULTS, key)) throw new Error('unsupported configuration override');
    if (overrides[key] !== null && overrides[key] !== undefined) result[key] = overrides[key];
  }
  if (!ODOO_VERSIONS.includes(result.odoo_version)) throw new Error('unsupported version');
  postgresExplicit ||= overrides.postgres_version !== null && overrides.postgres_version !== undefined;
  if (!postgresExplicit) result.postgres_version = defaultPostgres(result.odoo_version);
  if (!ODOO_VERSIONS.includes(result.odoo_version) || !POSTGRES_VERSIONS.includes(result.postgres_version)) {
    throw new Error('unsupported version');
  }
  const hostPath = result.host_repo_path;
  if (hostRepoPathExplicit && hostPath === null) throw new Error('invalid Docker host repository path');
  if (hostPath !== null && (typeof hostPath !== 'string' || !hostPath || !path.isAbsolute(hostPath) ||
      hostPath === path.parse(hostPath).root || /[,\n\r\t]/.test(hostPath))) {
    throw new Error('invalid Docker host repository path');
  }
  if (!Array.isArray(result.addon_paths)) throw new Error('invalid Odoo addon paths');
  result.addon_paths.push(...syncDependencyRepositories(root, result.odoo_version));
  const addonPaths = [];
  for (const configured of result.addon_paths) {
    if (typeof configured !== 'string' || !configured) throw new Error('invalid Odoo addon path');
    let resolved;
    try { resolved = fs.realpathSync(path.isAbsolute(configured) ? configured : path.join(root, configured)); }
    catch { throw new Error('invalid Odoo addon path'); }
    if (resolved === path.parse(resolved).root || !fs.statSync(resolved).isDirectory()) throw new Error('invalid Odoo addon path');
    if (!addonPaths.includes(resolved)) addonPaths.push(resolved);
  }
  result.addon_paths = addonPaths;
  if (!Number.isInteger(result.timeout) || result.timeout < 1 || result.timeout > 3600) throw new Error('invalid timeout');
  for (const key of ['keep_on_failure', 'ryuk_disabled', 'check_cleanup', 'capture_logs']) {
    if (typeof result[key] !== 'boolean') throw new Error(`invalid ${key}`);
  }
  if (typeof result.report_dir !== 'string' || !result.report_dir) throw new Error('invalid report directory');
  const report = path.resolve(root, result.report_dir);
  const allowed = [path.join(root, '.runtime', 'test-results'), path.join(root, '.test-results')];
  const reportRoot = allowed.find((base) => isInside(base, report));
  if (!reportRoot) throw new Error('report directory outside allowed roots');
  const parts = path.relative(reportRoot, report).split(path.sep).filter(Boolean);
  const candidates = [
    ...(reportRoot.endsWith(`${path.sep}.runtime${path.sep}test-results`) ? [path.join(root, '.runtime')] : []),
    reportRoot,
    ...parts.reduce((paths, part, index) => {
      paths.push(path.join(paths.at(-1), part));
      return paths;
    }, [reportRoot]).slice(1),
  ];
  for (const candidate of candidates) {
    try {
      const info = fs.lstatSync(candidate);
      if (info.isSymbolicLink() || !info.isDirectory()) throw new Error('report directory outside allowed roots');
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  result.report_dir = report;
  return result;
}

export async function offerDefaultConfig(repo, explicit, odooVersion, postgresVersion, stderr = process.stderr) {
  if (explicit || !fs.statSync(repo, { throwIfNoEntry: false })?.isDirectory()) return;
  const file = path.join(repo, '.odoo-testcontainers.yaml');
  if (fs.existsSync(file) || fs.lstatSync(file, { throwIfNoEntry: false })?.isSymbolicLink()) return;
  const version = odooVersion ?? DEFAULTS.odoo_version;
  if (!ODOO_VERSIONS.includes(version)) return;
  const postgres = postgresVersion ?? defaultPostgres(version);
  if (!POSTGRES_VERSIONS.includes(postgres)) return;
  stderr.write(`Warning: ${file} not found; using Odoo ${version} and PostgreSQL ${postgres} unless overridden.\n`);
  if (!process.stdin.isTTY) {
    stderr.write('To create it, run this command in an interactive terminal.\n');
    return;
  }
  stderr.write(`Create this configuration (Odoo ${version}, PostgreSQL ${postgres})? [y/N] `);
  const answer = await new Promise((resolve) => {
    const readline = createInterface({ input: process.stdin, crlfDelay: Infinity });
    readline.once('line', (line) => { readline.close(); resolve(line.trim().toLowerCase()); });
  });
  if (answer !== 'y' && answer !== 'yes') return;
  try {
    fs.writeFileSync(file, `odoo:\n  version: "${version}"\npostgres:\n  version: "${postgres}"\n`, { flag: 'wx', mode: 0o600 });
    stderr.write(`Created ${file}.\n`);
  } catch (error) {
    stderr.write(error.code === 'EEXIST' ? 'Configuration already exists; it was not overwritten.\n' : `Could not create configuration: ${error.message}\n`);
  }
}
