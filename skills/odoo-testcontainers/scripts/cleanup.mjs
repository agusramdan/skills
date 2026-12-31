#!/usr/bin/env node
import { parseArgs } from 'node:util';
import { getContainerRuntimeClient } from 'testcontainers';
import { cleanup } from '../lib/session.mjs';

try {
  const { values } = parseArgs({ options: {
    session: { type: 'string' },
    'confirm-labels-are-not-ownership': { type: 'boolean', default: false },
  } });
  if (!values.session) throw new Error('session required');
  const runtime = await getContainerRuntimeClient();
  const errors = await cleanup(runtime.container.dockerode, values.session);
  console.log(JSON.stringify({ session: values.session, errors }));
  process.exitCode = errors.length ? 1 : 0;
} catch {
  console.log(JSON.stringify({ error: 'invalid session or Docker cleanup failed' }));
  process.exitCode = 1;
}
