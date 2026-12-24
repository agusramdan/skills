import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { readProjectSettings, selectedAddons } from '../../scripts/run_acceptance.mjs';

async function temporaryDirectory(callback) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'odoo-acceptance-addon-test-'));
  try { await callback(directory); }
  finally { await fs.rm(directory, { recursive: true, force: true }); }
}

async function createAddon(root, name, dependencies = []) {
  const directory = path.join(root, name);
  await fs.mkdir(directory, { recursive: true });
  await fs.writeFile(path.join(directory, '__manifest__.py'), JSON.stringify({ depends: dependencies }));
  return directory;
}

test('acceptance settings resolve configured relative and absolute addon roots', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    const relativeRoot = path.join(directory, 'enterprise', 'addons');
    const absoluteRoot = path.join(directory, 'custom-addons');
    await fs.mkdir(repo, { recursive: true });
    await fs.mkdir(relativeRoot, { recursive: true });
    await fs.mkdir(absoluteRoot, { recursive: true });
    await fs.writeFile(path.join(repo, '.odoo-testcontainers.yaml'), [
      'odoo:',
      '  addons_paths:',
      '    - ../enterprise/addons',
      `    - '${absoluteRoot}'`,
      '    - ../enterprise/addons',
      '',
    ].join('\n'));

    const settings = await readProjectSettings(repo);
    assert.deepEqual(settings.addonPaths, [relativeRoot, absoluteRoot]);
  });
});

test('acceptance accepts an empty addon path list', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    await fs.mkdir(repo, { recursive: true });
    await fs.writeFile(path.join(repo, '.odoo-testcontainers.yaml'), 'odoo:\n  addons_paths: []\n');

    const settings = await readProjectSettings(repo);
    assert.deepEqual(settings.addonPaths, []);
  });
});

test('acceptance rejects a configured addon root that does not exist', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    await fs.mkdir(repo, { recursive: true });
    for (const addonPath of ['../missing-addons', '/']) {
      await fs.writeFile(path.join(repo, '.odoo-testcontainers.yaml'), [
        'odoo:',
        '  addons_paths:',
        `    - ${addonPath}`,
        '',
      ].join('\n'));
      await assert.rejects(readProjectSettings(repo));
    }
  });
});

test('acceptance includes only selected transitive dependencies from addon roots', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    const extra = path.join(directory, 'enterprise', 'addons');
    await fs.mkdir(repo, { recursive: true });
    await fs.mkdir(extra, { recursive: true });
    const target = await createAddon(repo, 'target', ['enterprise_dep', 'base']);
    await createAddon(extra, 'enterprise_dep', ['enterprise_leaf']);
    await createAddon(extra, 'enterprise_leaf');
    await createAddon(extra, 'unused');

    const selected = await selectedAddons(repo, target, [extra]);
    assert.deepEqual(selected.map(([name]) => name).sort(), ['enterprise_dep', 'enterprise_leaf', 'target']);
  });
});

test('acceptance leaves image-provided dependencies out of the runtime upload', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    const extra = path.join(directory, 'enterprise', 'addons');
    await fs.mkdir(repo, { recursive: true });
    await fs.mkdir(extra, { recursive: true });
    const target = await createAddon(repo, 'target', ['base', 'enterprise_dep']);
    await createAddon(extra, 'base', ['large_image_dep']);
    await createAddon(extra, 'enterprise_dep');

    const selected = await selectedAddons(repo, target, [extra], new Set(['base']));
    assert.deepEqual(selected.map(([name]) => name).sort(), ['enterprise_dep', 'target']);
  });
});

test('acceptance rejects an addon dependency found in multiple sources', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    const extra = path.join(directory, 'enterprise', 'addons');
    await fs.mkdir(repo, { recursive: true });
    await fs.mkdir(extra, { recursive: true });
    const target = await createAddon(repo, 'target', ['shared']);
    await createAddon(repo, 'shared');
    await createAddon(extra, 'shared');

    await assert.rejects(selectedAddons(repo, target, [extra]), /ambiguous/);
  });
});

test('acceptance rejects duplicate addon names even outside the dependency closure', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    const extra = path.join(directory, 'enterprise', 'addons');
    await fs.mkdir(repo, { recursive: true });
    await fs.mkdir(extra, { recursive: true });
    const target = await createAddon(repo, 'target');
    await createAddon(repo, 'duplicate');
    await createAddon(extra, 'duplicate');

    await assert.rejects(selectedAddons(repo, target, [extra]), /ambiguous/);
  });
});

test('acceptance ignores manifests nested inside an addon tree', async () => {
  await temporaryDirectory(async (directory) => {
    const repo = path.join(directory, 'repo');
    const extra = path.join(directory, 'enterprise', 'addons');
    await fs.mkdir(repo, { recursive: true });
    await fs.mkdir(extra, { recursive: true });
    const target = await createAddon(repo, 'target');
    await createAddon(extra, 'point_of_sale');
    await createAddon(extra, 'point_of_sale/tools/posbox/overwrite_after_init/home/pi/odoo/addons/point_of_sale');

    const selected = await selectedAddons(repo, target, [extra]);
    assert.deepEqual(selected.map(([name]) => name), ['target']);
  });
});
