import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { manifestDependencies } from './manifest.mjs';
import { checkDiscoveryLinks } from './guard.mjs';

const MAX_ARCHIVE = 64 * 1024 * 1024;
const MAX_MANIFEST = 1024 * 1024;
const modulePattern = /^[a-z][a-z0-9_]*$/;
const directoryFlags = fs.constants.O_RDONLY | (fs.constants.O_DIRECTORY ?? 0) | (fs.constants.O_NOFOLLOW ?? 0);
const fileFlags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0) | (fs.constants.O_NONBLOCK ?? 0);

function walkSource(root, module) {
  const rootFd = fs.openSync(root, directoryFlags);
  const entries = [];
  let total = 0;
  function visit(fd, relative) {
    for (const name of fs.readdirSync(`/proc/self/fd/${fd}`).sort()) {
      if (name.includes('\n') || name.includes('\r')) throw new Error('unsupported source filename');
      const childRelative = `${relative}/${name}`;
      const childPath = `/proc/self/fd/${fd}/${name}`;
      const before = fs.lstatSync(childPath);
      if (before.isDirectory()) {
        const childFd = fs.openSync(childPath, directoryFlags);
        try {
          const after = fs.fstatSync(childFd);
          if (after.dev !== before.dev || after.ino !== before.ino) throw new Error('source changed during archive');
          entries.push({ relative: childRelative, directory: true, mode: 0o755 });
          visit(childFd, childRelative);
        } finally { fs.closeSync(childFd); }
      } else if (before.isFile()) {
        if (before.nlink !== 1 || before.size > MAX_ARCHIVE - total) throw new Error('archive exceeds 64 MiB');
        const childFd = fs.openSync(childPath, fileFlags);
        try {
          const after = fs.fstatSync(childFd);
          if (!after.isFile() || after.nlink !== 1 || after.dev !== before.dev || after.ino !== before.ino) {
            throw new Error('source changed during archive');
          }
          const content = fs.readFileSync(childFd);
          total += content.length;
          if (content.length !== after.size || total > MAX_ARCHIVE) throw new Error('archive exceeds 64 MiB');
          entries.push({ relative: childRelative, directory: false, mode: 0o644, content });
        } finally { fs.closeSync(childFd); }
      } else {
        throw new Error('links and special files are forbidden');
      }
    }
  }
  try { visit(rootFd, module); } finally { fs.closeSync(rootFd); }
  return entries;
}

function stageEntries(base, entries) {
  for (const entry of entries) {
    const target = path.join(base, ...entry.relative.split('/'));
    if (entry.directory) fs.mkdirSync(target, { recursive: true, mode: 0o755 });
    else {
      fs.mkdirSync(path.dirname(target), { recursive: true, mode: 0o755 });
      fs.writeFileSync(target, entry.content, { mode: entry.mode, flag: 'wx' });
    }
  }
}

function makeArchive(staging, names) {
  const result = spawnSync('tar', [
    '--format=posix', '--owner=0', '--group=0', '--numeric-owner', '--mtime=@0',
    '-cf', '-', '-C', staging, ...names,
  ], { encoding: null, maxBuffer: MAX_ARCHIVE + 1024 * 1024, timeout: 30000 });
  if (result.error || result.status !== 0) throw new Error('cannot build addon archive', { cause: result.error });
  if (result.stdout.length > MAX_ARCHIVE) throw new Error('archive exceeds 64 MiB');
  return result.stdout;
}

function scanAddonRoots(repo, addonPaths = []) {
  const root = fs.realpathSync(repo);
  if (!Array.isArray(addonPaths)) throw new Error('invalid addon source roots');
  const roots = [root];
  for (const configured of addonPaths) {
    if (typeof configured !== 'string' || !configured) throw new Error('invalid addon source root');
    const resolved = fs.realpathSync(path.isAbsolute(configured) ? configured : path.join(root, configured));
    if (resolved === path.parse(resolved).root || !fs.statSync(resolved).isDirectory()) throw new Error('invalid addon source root');
    if (!roots.includes(resolved)) roots.push(resolved);
  }
  const sources = new Map();
  for (const sourceRoot of roots) {
    function visit(directory, inAddon = false) {
      const entries = fs.readdirSync(directory, { withFileTypes: true });
      const addonTree = checkDiscoveryLinks(sourceRoot, directory, entries, inAddon);
      if (entries.some((entry) => entry.name === '__manifest__.py' && entry.isFile())) {
        const name = path.basename(directory);
        if (modulePattern.test(name)) {
          const found = sources.get(name) ?? [];
          if (!found.includes(directory)) found.push(directory);
          sources.set(name, found);
        }
        return;
      }
      for (const entry of entries) {
        if (entry.isDirectory() && !entry.isSymbolicLink()) visit(path.join(directory, entry.name), addonTree);
      }
    }
    visit(sourceRoot);
  }
  for (const candidates of sources.values()) if (candidates.length > 1) throw new Error('ambiguous addon source');
  return sources;
}

function manifestForAddon(directory) {
  const file = path.join(directory, '__manifest__.py');
  const info = fs.lstatSync(file);
  if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || info.size > MAX_MANIFEST) throw new Error('invalid manifest file');
  return manifestDependencies(fs.readFileSync(file, 'utf8'));
}

export function validateAddonSources(repo, module, addonPaths = []) {
  const sources = scanAddonRoots(repo, addonPaths);
  if (!sources.has(module)) throw new Error('missing target');
  return sources;
}

export function dependencyArchive(repo, module, addonPaths = [], imageAddons = new Set()) {
  const sources = validateAddonSources(repo, module, addonPaths);
  const pending = [module];
  const selected = new Set();
  const modules = [];
  while (pending.length) {
    const name = pending.pop();
    if (!modulePattern.test(name)) throw new Error('invalid dependency name');
    if (selected.has(name)) continue;
    selected.add(name);
    if (name !== module && imageAddons.has(name)) continue;
    const candidates = sources.get(name) ?? [];
    if (!candidates.length) {
      if (name === module) throw new Error('missing target');
      continue;
    }
    if (candidates.length !== 1) throw new Error('ambiguous addon');
    const source = candidates[0];
    pending.push(...manifestForAddon(source));
    modules.push([name, source]);
  }
  return archiveModules(modules);
}

function archiveModules(modules) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'odoo-testcontainers-archive-'));
  try {
    const names = [];
    for (const [name, source] of modules) {
      names.push(name);
      fs.mkdirSync(path.join(temp, name), { recursive: false, mode: 0o755 });
      stageEntries(temp, walkSource(path.dirname(source), name));
    }
    return makeArchive(temp, names);
  } finally { fs.rmSync(temp, { recursive: true, force: true }); }
}

export function addonArchive(parent, module) {
  if (!module || module === '.' || module.includes('/') || module.includes('\\')) throw new Error('invalid module name');
  return archiveModules([[module, path.join(fs.realpathSync(parent), module)]]);
}

function extractArchive(data, destination) {
  const list = spawnSync('tar', ['-tf', '-'], { input: data, encoding: 'utf8', maxBuffer: 4 * 1024 * 1024, timeout: 30000 });
  if (list.error || list.status !== 0) throw new Error('invalid internal archive');
  for (const name of list.stdout.split(/\r?\n/).filter(Boolean)) {
    if (path.isAbsolute(name) || name.split('/').some((part) => part === '..' || part === '.')) throw new Error('invalid archive path');
  }
  const result = spawnSync('tar', ['--no-same-owner', '--no-same-permissions', '-xf', '-', '-C', destination], {
    input: data, encoding: null, maxBuffer: 1024 * 1024, timeout: 30000,
  });
  if (result.error || result.status !== 0) throw new Error('invalid internal archive');
}

function directoryModules(root) {
  return fs.readdirSync(root, { withFileTypes: true }).filter((entry) => entry.isDirectory()).map((entry) => entry.name).sort();
}

function moduleSignature(root, name) {
  const entries = walkSource(root, name);
  return createHash('sha256').update(entries.map((entry) => {
    if (entry.directory) return `d:${entry.relative}:${entry.mode}\n`;
    return `f:${entry.relative}:${entry.mode}:${createHash('sha256').update(entry.content).digest('hex')}\n`;
  }).join('')).digest('hex');
}

export function upgradeArchive(baseline, target, module) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'odoo-testcontainers-upgrade-'));
  const oldRoot = path.join(temp, 'baseline');
  const newRoot = path.join(temp, 'target');
  const mergedRoot = path.join(temp, 'merged');
  for (const root of [oldRoot, newRoot, mergedRoot]) fs.mkdirSync(root);
  try {
    extractArchive(baseline, oldRoot);
    extractArchive(target, newRoot);
    const oldNames = directoryModules(oldRoot);
    const newNames = directoryModules(newRoot);
    for (const name of oldNames.filter((candidate) => candidate !== module && newNames.includes(candidate))) {
      if (moduleSignature(oldRoot, name) !== moduleSignature(newRoot, name)) throw new Error(`conflicting baseline dependency: ${name}`);
    }
    for (const name of oldNames) fs.cpSync(path.join(oldRoot, name), path.join(mergedRoot, name), { recursive: true, errorOnExist: true });
    for (const name of newNames) {
      const destination = path.join(mergedRoot, name);
      if (fs.existsSync(destination)) fs.rmSync(destination, { recursive: true, force: true });
      fs.cpSync(path.join(newRoot, name), destination, { recursive: true, errorOnExist: true });
    }
    const modules = directoryModules(mergedRoot).map((name) => [name, path.join(mergedRoot, name)]);
    return archiveModules(modules);
  } finally { fs.rmSync(temp, { recursive: true, force: true }); }
}

export function archiveId(archive) {
  return `sha256:${createHash('sha256').update(archive).digest('hex')}`;
}

export function gitDependencyArchive(repo, revision, module, addonPaths = [], imageAddons = new Set()) {
  const root = fs.realpathSync(repo);
  if (!revision || revision.startsWith('-')) throw new Error('invalid Git revision');
  const git = (args, { encoding = null } = {}) => {
    const result = spawnSync('git', ['--no-optional-locks', '-C', root, ...args], {
      encoding, maxBuffer: 16 * 1024 * 1024, timeout: 30000,
    });
    if (result.error || result.status !== 0) throw new Error('cannot read Git baseline');
    return result.stdout;
  };
  const gitRoot = fs.realpathSync(git(['rev-parse', '--show-toplevel'], { encoding: 'utf8' }).trim());
  const relativeRoot = path.relative(gitRoot, root);
  const commit = git(['rev-parse', '--verify', '--end-of-options', `${revision}^{commit}`], { encoding: 'utf8' }).trim();
  if (!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(commit)) throw new Error('invalid Git commit');
  const listing = git(['ls-tree', '-r', '-z', '--full-tree', commit, '--', relativeRoot || '.']);
  if (listing.length > 16 * 1024 * 1024) throw new Error('Git tree listing too large');
  const files = new Map();
  for (const record of listing.toString('utf8').split('\0').filter(Boolean)) {
    const separator = record.indexOf('\t');
    const [mode, kind, objectId] = record.slice(0, separator).split(' ');
    const relative = record.slice(separator + 1);
    const scoped = relativeRoot ? path.relative(relativeRoot, relative) : relative;
    if (path.isAbsolute(scoped) || scoped.split('/').includes('..') || !['100644', '100755'].includes(mode) || kind !== 'blob') {
      throw new Error('Git baseline contains a link or submodule');
    }
    files.set(scoped, objectId);
  }
  const readBlob = (objectId, max) => {
    const size = Number(git(['cat-file', '-s', objectId], { encoding: 'utf8' }).trim());
    if (size > max) throw new Error('Git baseline exceeds size limit');
    const blob = git(['cat-file', 'blob', objectId]);
    if (blob.length !== size) throw new Error('invalid Git object size');
    return blob;
  };
  const pending = [module];
  const selected = new Set();
  const staging = fs.mkdtempSync(path.join(os.tmpdir(), 'odoo-git-baseline-'));
  let total = 0;
  try {
    while (pending.length) {
      const name = pending.pop();
      if (!modulePattern.test(name)) throw new Error('invalid dependency name');
      if (selected.has(name)) continue;
      selected.add(name);
      const manifests = [...files.keys()].filter((value) => path.basename(value) === '__manifest__.py' && path.basename(path.dirname(value)) === name);
      if (!manifests.length) {
        if (name === module) throw new Error('missing baseline target');
        continue;
      }
      if (manifests.length !== 1) throw new Error('ambiguous baseline addon');
      const manifestPath = manifests[0];
      const manifestData = readBlob(files.get(manifestPath), MAX_MANIFEST);
      pending.push(...manifestDependencies(manifestData.toString('utf8')));
      const addonRoot = path.dirname(manifestPath);
      for (const [relative, objectId] of files) {
        if (!relative.startsWith(`${addonRoot}/`) && relative !== manifestPath) continue;
        const data = relative === manifestPath ? manifestData : readBlob(objectId, MAX_ARCHIVE - total);
        total += data.length;
        if (total > MAX_ARCHIVE) throw new Error('Git baseline exceeds size limit');
        const inside = relative === addonRoot ? '' : relative.slice(addonRoot.length + 1);
        const destination = path.join(staging, name, inside);
        fs.mkdirSync(path.dirname(destination), { recursive: true, mode: 0o755 });
        fs.writeFileSync(destination, data, { mode: 0o644 });
      }
    }
    return { commit, archive: dependencyArchive(staging, module, addonPaths, imageAddons) };
  } finally { fs.rmSync(staging, { recursive: true, force: true }); }
}
