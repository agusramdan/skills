import { createContainer, containerLogs, localImageId, stopRemove, waitContainer } from './docker-runtime.mjs';

const INSPECT_SCRIPT = `import json, os, sys
version = sys.argv[1]
roots = [
    '/usr/lib/python3/dist-packages/odoo/addons',
    '/var/lib/odoo/addons/%s.0' % version,
    '/mnt/extra-addons',
]
names = set()
for root in roots:
    try:
        entries = os.listdir(root)
    except OSError:
        continue
    for entry in entries:
        path = os.path.join(root, entry)
        if entry.endswith('.zip'):
            names.add(entry[:-4])
        elif os.path.isdir(path) and any(
            os.path.isfile(os.path.join(path, manifest))
            for manifest in ('__manifest__.py', '__openerp__.py')
        ):
            names.add(entry)
print(json.dumps(sorted(names)))
`;

export async function imageAddonNames(state, image, version) {
  const imageId = await localImageId(state.docker, image);
  const probe = await createContainer(state, imageId, {
    entrypoint: 'python3', command: ['-c', INSPECT_SCRIPT, String(version)], networkMode: 'none',
    readOnly: true, environment: { PYTHONDONTWRITEBYTECODE: '1' }, memory: 512 * 1024 * 1024, cpus: 1,
  });
  try {
    await probe.start();
    const status = await waitContainer(probe, 60);
    const output = await containerLogs(probe, 1024 * 1024);
    if (status !== 0) throw new Error('cannot inspect Odoo image addons');
    let names;
    try { names = JSON.parse(output); } catch { throw new Error('invalid Odoo image addon inventory'); }
    if (!Array.isArray(names) || names.some((name) => typeof name !== 'string' || !/^[a-z][a-z0-9_]*$/.test(name))) {
      throw new Error('invalid Odoo image addon inventory');
    }
    return new Set(names);
  } finally { await stopRemove(probe); }
}
