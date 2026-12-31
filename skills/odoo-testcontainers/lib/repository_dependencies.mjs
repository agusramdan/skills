import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

export function syncDependencyRepositories(repo, odooVersion) {
  const root = fs.realpathSync(repo);
  const script = path.join(path.dirname(fileURLToPath(import.meta.url)), 'sync_oca_dependencies.sh');
  const result = spawnSync('bash', [script, root, odooVersion], { encoding: 'utf8', maxBuffer: 1024 * 1024 });
  if (result.error || result.status !== 0) throw new Error('cannot sync repository addon dependencies');
  const dependencyRoot = path.join(root, '.runtime', 'oca-dependencies', 'repos');
  if (!fs.existsSync(dependencyRoot)) return [];
  const realRoot = fs.realpathSync(dependencyRoot);
  const paths = [];
  for (const name of result.stdout.split(/\r?\n/).filter(Boolean)) {
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(name)) throw new Error('invalid synced repository name');
    const resolved = fs.realpathSync(path.join(realRoot, name));
    const relative = path.relative(realRoot, resolved);
    if (relative === '..' || relative.startsWith(`..${path.sep}`) || !fs.statSync(resolved).isDirectory()) {
      throw new Error('invalid synced addon repository path');
    }
    if (!paths.includes(resolved)) paths.push(resolved);
  }
  return paths;
}
