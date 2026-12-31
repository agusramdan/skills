import fs from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { manifestDependencies } from './manifest.mjs';

const MODULE_NAME = /^[a-z][a-z0-9_]*$/;
const SESSION_ID = /^[0-9a-f]{32}$/;

export function checkDiscoveryLinks(root, directory, entries, inAddon) {
  const hasManifest = entries.some((entry) => entry.name === '__manifest__.py' && entry.isFile());
  const addonTree = inAddon || hasManifest;
  for (const entry of entries) {
    const full = path.join(directory, entry.name);
    const info = fs.lstatSync(full);
    if (info.isSymbolicLink()) {
      if (entry.isDirectory() || addonTree) throw new Error('linked addon path forbidden');
      continue;
    }
    if (!info.isDirectory() && !info.isFile()) throw new Error('special addon path forbidden');
  }
  return addonTree;
}

export function readManifest(file) {
  const flags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0) | (fs.constants.O_NONBLOCK ?? 0);
  const fd = fs.openSync(file, flags);
  try {
    const info = fs.fstatSync(fd);
    if (!info.isFile() || info.nlink !== 1 || info.size > 1024 * 1024) throw new Error('invalid manifest file');
    const source = fs.readFileSync(fd, { encoding: 'utf8' });
    if (Buffer.byteLength(source) > 1024 * 1024) throw new Error('manifest too large');
    return { depends: manifestDependencies(source) };
  } catch (error) {
    throw new Error('invalid manifest', { cause: error });
  } finally {
    fs.closeSync(fd);
  }
}

export function discover(repo, module) {
  if (!MODULE_NAME.test(module)) throw new Error('invalid module');
  const root = fs.realpathSync(repo);
  if (!fs.statSync(root).isDirectory()) throw new Error('repository is not a directory');
  const matches = [];
  function visit(directory, insideAddon = false) {
    const entries = fs.readdirSync(directory, { withFileTypes: true });
    const addonTree = checkDiscoveryLinks(root, directory, entries, insideAddon);
    const names = new Set(entries.map((entry) => entry.name));
    if (path.basename(directory) === module && names.has('__manifest__.py')) {
      const manifest = readManifest(path.join(directory, '__manifest__.py'));
      if (!Array.isArray(manifest.depends)) throw new Error('invalid dependencies');
      matches.push(directory);
    }
    for (const entry of entries) {
      if (entry.isDirectory() && !entry.isSymbolicLink()) visit(path.join(directory, entry.name), addonTree);
    }
  }
  visit(root);
  if (matches.length !== 1) throw new Error('module missing or ambiguous');
  return matches[0];
}

export function databaseName(version, module) {
  if (!/^\d+$/.test(version) || !MODULE_NAME.test(module)) throw new Error('invalid version or module');
  const prefix = `test_odoo${version}_`;
  const suffix = `_${randomUUID().replaceAll('-', '')}`;
  if (prefix.length + suffix.length + 1 > 63) throw new Error('version too long');
  return prefix + module.slice(0, 63 - prefix.length - suffix.length) + suffix;
}

export function ownedBy(labels, session) {
  return SESSION_ID.test(session) && labels?.['managed-by'] === 'odoo-testcontainers' && labels?.['test-session'] === session;
}
