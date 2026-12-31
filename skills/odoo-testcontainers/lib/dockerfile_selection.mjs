import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export function installedSkillRoot() {
  const here = path.dirname(fileURLToPath(import.meta.url));
  const packageRoot = path.resolve(here, '..');
  if (fs.existsSync(path.join(packageRoot, 'dockerfiles'))) return packageRoot;
  const globalRoot = path.join(os.homedir(), '.agents', 'skills', 'odoo-testcontainers');
  return fs.existsSync(path.join(globalRoot, 'dockerfiles')) ? globalRoot : packageRoot;
}

export function skillRoot(repo) {
  const projectSkill = path.join(fs.realpathSync(repo), '.agents', 'skills', 'odoo-testcontainers');
  if (fs.existsSync(path.join(projectSkill, 'unit', 'scripts', 'run_tests.py'))) return projectSkill;
  return installedSkillRoot();
}

export function defaultDockerfile(repo, mode, { remoteBrowser = false, version = '13' } = {}) {
  const root = fs.realpathSync(repo);
  let repoName = null;
  if (mode === 'browser' && !remoteBrowser) repoName = 'Dockerfile.browser';
  else if (mode === 'install' || mode === 'upgrade') repoName = `Dockerfile.${mode}`;
  if (repoName) {
    const candidate = path.join(root, 'tests', repoName);
    if (fs.statSync(candidate, { throwIfNoEntry: false })?.isFile()) return { dockerfile: candidate, isDefault: true, source: 'repo' };
  }
  if (['unit', 'integration', 'browser'].includes(mode)) {
    const skill = skillRoot(root);
    const file = path.join(skill, 'dockerfiles', version, mode === 'browser' && !remoteBrowser ? 'Dockerfile.browser' : 'Dockerfile');
    return { dockerfile: file, isDefault: true, source: 'skill' };
  }
  return { dockerfile: null, isDefault: false, source: null };
}

export function withSkillBuildContext(repo, dockerfile, baseContext, callback) {
  const root = fs.realpathSync(repo);
  const base = baseContext ? fs.realpathSync(baseContext) : root;
  const sourceDockerfile = fs.realpathSync(dockerfile);
  const skill = path.resolve(path.dirname(sourceDockerfile), '..', '..');
  const dependencyRequirements = path.join(root, '.runtime', 'oca-dependencies', 'requirements.txt');
  const hasDependencyRequirements = fs.existsSync(dependencyRequirements);
  if (hasDependencyRequirements && (!fs.lstatSync(dependencyRequirements).isFile() || fs.lstatSync(dependencyRequirements).isSymbolicLink())) {
    throw new Error('invalid repository dependency requirements');
  }
  const fileInside = (parent, child) => {
    const relative = path.relative(parent, child);
    return relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative));
  };
  if (fileInside(base, sourceDockerfile) && fileInside(base, skill) && !hasDependencyRequirements) {
    return callback(base, path.relative(base, sourceDockerfile));
  }
  const context = fs.mkdtempSync(path.join(os.tmpdir(), 'odoo-testcontainers-build-'));
  try {
    fs.copyFileSync(path.join(base, 'requirements.txt'), path.join(context, 'requirements.txt'));
    const testRequirements = path.join(base, 'test-requirements.txt');
    if (fs.statSync(testRequirements, { throwIfNoEntry: false })?.isFile()) fs.copyFileSync(testRequirements, path.join(context, 'test-requirements.txt'));
    if (hasDependencyRequirements) {
      const output = path.join(context, 'test-requirements.txt');
      fs.appendFileSync(output, `${fs.existsSync(output) ? '\n' : ''}${fs.readFileSync(dependencyRequirements, 'utf8')}`);
    }
    const dockerfileName = path.basename(sourceDockerfile);
    fs.copyFileSync(sourceDockerfile, path.join(context, dockerfileName));
    if (dockerfileName === 'Dockerfile') {
      const unitRoot = path.join(context, '.agents', 'skills', 'odoo-testcontainers', 'unit');
      fs.mkdirSync(unitRoot, { recursive: true });
      for (const directory of ['scripts', 'examples']) fs.cpSync(path.join(skill, 'unit', directory), path.join(unitRoot, directory), { recursive: true });
    }
    return callback(context, dockerfileName);
  } finally {
    fs.rmSync(context, { recursive: true, force: true });
  }
}
