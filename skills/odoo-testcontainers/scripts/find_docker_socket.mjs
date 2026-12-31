#!/usr/bin/env node
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';

async function respondsToDockerPing(socketPath) {
  return new Promise((resolve) => {
    const socket = net.createConnection(socketPath);
    let response = '';
    let settled = false;
    const timeout = setTimeout(() => finish(false), 1000);
    function finish(available) {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      socket.destroy();
      resolve(available);
    }
    socket.once('connect', () => socket.write('GET /_ping HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n'));
    socket.on('data', (chunk) => {
      response += chunk.toString('utf8');
      if (response.includes('\r\n\r\nOK')) finish(true);
      else if (response.length > 4096) finish(false);
    });
    socket.once('error', () => finish(false));
    socket.once('end', () => finish(response.includes('\r\n\r\nOK')));
  });
}

const runtimeDirectory = path.resolve(process.argv[2] ?? '/run/user');
let entries;
try { entries = fs.readdirSync(runtimeDirectory, { withFileTypes: true }); }
catch { process.exit(2); }

for (const entry of entries) {
  if (!entry.isDirectory()) continue;
  const socketPath = path.join(runtimeDirectory, entry.name, 'docker.sock');
  try {
    if (!fs.statSync(socketPath).isSocket()) continue;
    if (await respondsToDockerPing(socketPath)) {
      process.stdout.write(`${socketPath}\n`);
      process.exit(0);
    }
  } catch {}
}

process.exit(2);
