import path from 'node:path';

export function repositorySlug(repoPath) {
  const repoName = path.basename(path.resolve(repoPath));
  const slug = repoName.toLowerCase()
    .replace(/[^a-z0-9_.-]+/g, '-')
    .replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, '')
    .slice(0, 32);
  return slug || 'repo';
}

export function repositoryRunPrefix(repoPath, runId) {
  const runSuffix = String(runId).toLowerCase().replace(/[^a-z0-9]/g, '').slice(0, 16) || 'run';
  return `${repositorySlug(repoPath)}-${runSuffix}`;
}
