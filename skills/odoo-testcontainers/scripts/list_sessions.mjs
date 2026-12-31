#!/usr/bin/env node
import { getContainerRuntimeClient } from 'testcontainers';
import { describe, resources } from '../lib/session.mjs';

try {
  const runtime = await getContainerRuntimeClient();
  console.log(JSON.stringify(describe(await resources(runtime.container.dockerode))));
} catch {
  console.log(JSON.stringify({ error: 'Docker resource listing failed' }));
  process.exitCode = 1;
}
