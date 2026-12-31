import assert from 'node:assert/strict';
import test from 'node:test';

import { repositoryRunPrefix, repositorySlug } from '../../lib/resource_names.mjs';

test('resource prefixes use a sanitized repository directory and run suffix', () => {
  const repoPath = '/home/paseo/worktrees/123/Sharp Meerkat';
  const runId = '0123456789abcdef0123456789abcdef';

  assert.equal(repositorySlug(repoPath), 'sharp-meerkat');
  assert.equal(repositoryRunPrefix(repoPath, runId), 'sharp-meerkat-0123456789abcdef');
});

test('repository slugs are bounded and empty names fall back safely', () => {
  assert.equal(repositorySlug(`/${'a'.repeat(48)}`).length, 32);
  assert.equal(repositorySlug('/'), 'repo');
});
