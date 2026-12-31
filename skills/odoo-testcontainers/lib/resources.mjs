import fs from 'node:fs';
import path from 'node:path';

export const CONTAINER_MEMORY_LIMIT = '512m';
export const CONTAINER_MEMORY_BYTES = 512 * 1024 * 1024;

export function hostAvailableMemory() {
  try {
    const line = fs.readFileSync('/proc/meminfo', 'utf8').split('\n').find((item) => item.startsWith('MemAvailable:'));
    return line ? Number(line.split(/\s+/)[1]) * 1024 : 0;
  } catch { return 0; }
}

export function cgroupAvailableMemory() {
  try {
    const membership = fs.readFileSync('/proc/self/cgroup', 'utf8').split('\n').find((line) => line.startsWith('0::'));
    if (!membership) return null;
    const root = '/sys/fs/cgroup';
    const relative = membership.split(':', 3)[2].replace(/^\/+/, '');
    const group = path.resolve(root, relative);
    if (group !== root && !group.startsWith(`${root}/`)) return null;
    const available = [];
    let directory = group;
    while (directory === root || directory.startsWith(`${root}/`)) {
      try {
        const limit = fs.readFileSync(path.join(directory, 'memory.max'), 'utf8').trim();
        if (limit !== 'max') {
          const used = Number(fs.readFileSync(path.join(directory, 'memory.current'), 'utf8').trim());
          available.push(Math.max(0, Number(limit) - used));
        }
      } catch { break; }
      if (directory === root) break;
      directory = path.dirname(directory);
    }
    return available.length ? Math.min(...available) : null;
  } catch { return null; }
}
