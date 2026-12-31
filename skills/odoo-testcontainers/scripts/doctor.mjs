#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { fileURLToPath } from 'node:url';
import { getContainerRuntimeClient } from 'testcontainers';
import { loadConfig, offerDefaultConfig } from '../lib/config.mjs';
import { validateAddonSources } from '../lib/archive.mjs';
import { discover } from '../lib/guard.mjs';
import { defaultDockerfile, skillRoot } from '../lib/dockerfile_selection.mjs';
import { cgroupAvailableMemory, hostAvailableMemory } from '../lib/resources.mjs';
import { defaultPostgres, ODOO_VERSIONS, POSTGRES_VERSIONS } from '../lib/versions.mjs';

const usage = 'doctor --repo DIR [--odoo-version VERSION] [--module NAME] [--mode MODE]';

function parse(argv) {
  return parseArgs({ args: argv, strict: true, allowPositionals: false, options: {
    repo: { type: 'string' }, 'odoo-version': { type: 'string' }, 'postgres-version': { type: 'string' },
    module: { type: 'string' }, config: { type: 'string' }, 'report-dir': { type: 'string' }, mode: { type: 'string' },
    'build-context': { type: 'string' }, dockerfile: { type: 'string' }, 'odoo-image': { type: 'string' },
    'browser-image': { type: 'string' }, 'selenium-image': { type: 'string' }, 'selenium-dockerfile': { type: 'string' },
  } }).values;
}

function readableDirectory(directory) {
  try { return fs.statSync(directory).isDirectory(); } catch { return false; }
}

export async function doctor(repo, version, module = null, configPath = null, overrides = {}, options = {}) {
  const checks = {};
  const details = {};
  const root = fs.realpathSync(repo);
  const [nodeMajor, nodeMinor] = process.versions.node.split('.').map(Number);
  checks.node = nodeMajor > 22 || (nodeMajor === 22 && nodeMinor >= 22);
  checks.version = ODOO_VERSIONS.includes(version);
  checks.repository = readableDirectory(root) && root !== path.parse(root).root;
  try { checks.disk = checks.repository && fs.statfsSync(root).bavail * fs.statfsSync(root).bsize >= 1024 ** 3; }
  catch { checks.disk = false; }
  const hostMemory = hostAvailableMemory();
  const cgroupMemory = cgroupAvailableMemory();
  const effectiveMemory = cgroupMemory === null ? hostMemory : Math.min(hostMemory, cgroupMemory);
  checks.memory = effectiveMemory >= 1024 ** 3;
  details.memory = { host_available_bytes: hostMemory, cgroup_available_bytes: cgroupMemory,
    cgroup_status: cgroupMemory === null ? 'unknown_or_unlimited' : 'observed' };
  const mode = options.mode ?? null;
  const remoteBrowser = Boolean(options.selenium_image || options.selenium_dockerfile);
  let selectedDockerfile = options.dockerfile ?? null;
  let defaultBuild = ['unit', 'integration', 'browser'].includes(mode) && !(selectedDockerfile || options.odoo_image);
  let defaultSource = null;
  if (!selectedDockerfile && !options.odoo_image) {
    const selected = defaultDockerfile(root, mode, { remoteBrowser, version });
    selectedDockerfile = selected.dockerfile;
    defaultBuild = selected.isDefault;
    defaultSource = selected.source;
  }
  let rootSkill = skillRoot(root);
  if (defaultSource === 'skill' && selectedDockerfile) rootSkill = path.resolve(path.dirname(selectedDockerfile), '..', '..');
  const buildPaths = [];
  if (selectedDockerfile) {
    buildPaths.push(selectedDockerfile);
    if (defaultSource === 'skill') {
      const buildRoot = options.build_context ? path.resolve(options.build_context) : root;
      buildPaths.push(path.join(buildRoot, 'requirements.txt'));
      const testRequirements = path.join(buildRoot, 'test-requirements.txt');
      if (fs.existsSync(testRequirements)) buildPaths.push(testRequirements);
      if (mode === 'unit' || mode === 'integration' || (mode === 'browser' && remoteBrowser)) {
        const unit = path.join(rootSkill, 'unit');
        buildPaths.push(path.join(unit, 'examples', 'requirements.txt'));
        for (const name of ['run_tests.py', 'isolation.py', 'mock_odoo.py']) buildPaths.push(path.join(unit, 'scripts', name));
      }
    }
  }
  if (mode === 'unit') {
    const scripts = path.join(rootSkill, 'unit', 'scripts');
    buildPaths.push(...['run_tests.py', 'isolation.py', 'mock_odoo.py'].map((name) => path.join(scripts, name)));
  }
  if (options.build_context) checks.build_context = readableDirectory(options.build_context);
  if (options.selenium_dockerfile) buildPaths.push(options.selenium_dockerfile);
  const uniqueBuildPaths = [...new Set(buildPaths)];
  checks.build_inputs = uniqueBuildPaths.every((file) => { try { return fs.statSync(file).isFile(); } catch { return false; } });
  details.build = { status: uniqueBuildPaths.length ? 'not_built' : 'not_required',
    missing_inputs: uniqueBuildPaths.filter((file) => { try { return !fs.statSync(file).isFile(); } catch { return true; } }),
    context_contents: uniqueBuildPaths.length ? 'not_verified' : 'not_applicable' };
  let resolvedConfig;
  try {
    resolvedConfig = loadConfig(root, configPath, { ...overrides, odoo_version: version });
    checks.configuration = true;
    details.reports = { directory: resolvedConfig.report_dir, status: 'validated_not_written' };
  } catch {
    checks.configuration = false;
    details.reports = { status: 'invalid_configuration' };
  }
  checks.module = module === null;
  if (checks.repository && module) {
    try { discover(root, module); checks.module = true; } catch { checks.module = false; }
  }
  checks.addon_sources = true;
  details.addon_sources = { status: module === null ? 'not_requested' : 'not_checked' };
  if (module && checks.module && checks.configuration) {
    try { validateAddonSources(root, module, resolvedConfig.addon_paths); checks.addon_sources = true; details.addon_sources = { status: 'validated' }; }
    catch { checks.addon_sources = false; details.addon_sources = { status: 'invalid_or_ambiguous' }; }
  }
  const images = mode === 'unit' ? [] : [`postgres:${checks.configuration ? resolvedConfig.postgres_version : defaultPostgres(version)}`];
  if (options.odoo_image) images.push(options.odoo_image);
  else if (!selectedDockerfile && mode !== 'unit') images.push(`odoo:${version}.0`);
  if (options.selenium_image) images.push(options.selenium_image);
  details.images = { required: images, missing_or_unavailable: [], status: 'not_checked' };
  details.docker_storage = { status: 'unknown' };
  let docker;
  try {
    const runtime = await getContainerRuntimeClient();
    docker = runtime.container.dockerode;
    checks.docker = Boolean(await docker.ping());
  } catch { checks.docker = false; }
  checks.images = false;
  if (checks.docker) {
    for (const image of images) {
      try { await docker.getImage(image).inspect(); }
      catch { details.images.missing_or_unavailable.push(image); }
    }
    checks.images = details.images.missing_or_unavailable.length === 0;
    details.images.status = 'checked';
    try {
      const info = await docker.info();
      if (info.DockerRootDir && readableDirectory(info.DockerRootDir)) {
        details.docker_storage = { status: 'local_path_observed', available_bytes: fs.statfsSync(info.DockerRootDir).bavail * fs.statfsSync(info.DockerRootDir).bsize };
      }
    } catch { details.docker_storage = { status: 'unknown' }; }
  }
  const actions = {
    node: 'Rebuild the CLI image with Node.js 22 or later.', version: 'Use an Odoo version from 13 through 20.',
    repository: 'Provide an accessible repository directory.', disk: 'Provide at least 1 GiB free on the repository filesystem.',
    memory: 'Provide at least 1 GiB available memory.', configuration: 'Check the configuration keys, values and report directory.',
    module: 'Check the addon name and repository discovery.', addon_sources: 'Check configured addon roots and remove ambiguous addon names.',
    build_inputs: 'Check the missing build and unit-runner files listed in details.', build_context: 'Provide an existing build context directory.',
    docker: 'Check Docker daemon access for this process.', images: 'Check local image availability and Docker daemon access.',
  };
  details.suggested_actions = Object.fromEntries(Object.entries(checks).filter(([name, ok]) => !ok && actions[name]).map(([name]) => [name, actions[name]]));
  return { ok: Object.values(checks).every(Boolean), checks, details };
}

async function main() {
  if (process.argv.includes('--help') || process.argv.includes('-h')) { console.log(usage); return 0; }
  let options;
  try { options = parse(process.argv.slice(2)); }
  catch (error) { console.error(`${usage}\n${error.message}`); return 2; }
  if (!options.repo) { console.error(usage); return 2; }
  if (options.mode && !['install', 'integration', 'upgrade', 'browser', 'unit'].includes(options.mode)) return 2;
  if (options['build-context'] && options.mode !== 'unit') return 2;
  if ((options['odoo-image'] || options['browser-image']) && options.mode !== 'browser') return 2;
  if ((options['selenium-image'] || options['selenium-dockerfile']) && options.mode !== 'browser') return 2;
  const image = options['odoo-image'] ?? options['browser-image'];
  try {
    await offerDefaultConfig(options.repo, options.config, options['odoo-version'], options['postgres-version']);
    const version = loadConfig(options.repo, options.config, {
      odoo_version: options['odoo-version'], postgres_version: options['postgres-version'],
    }).odoo_version;
    const result = await doctor(options.repo, version, options.module, options.config, {
      report_dir: options['report-dir'], postgres_version: options['postgres-version'],
    }, {
      mode: options.mode, dockerfile: options.dockerfile, odoo_image: image,
      selenium_image: options['selenium-image'], selenium_dockerfile: options['selenium-dockerfile'],
      build_context: options['build-context'],
    });
    console.log(JSON.stringify(result));
    return result.ok ? 0 : 2;
  } catch {
    console.log(JSON.stringify({ ok: false, checks: { configuration: false }, details: { reports: { status: 'invalid_configuration' } } }));
    return 2;
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = await main();
}
