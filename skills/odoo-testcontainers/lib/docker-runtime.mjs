import { Readable, PassThrough } from 'node:stream';
import { GenericContainer, Network, getContainerRuntimeClient } from 'testcontainers';
import { repositoryRunPrefix, repositorySlug } from './resource_names.mjs';

export const CONTAINER_MEMORY_BYTES = 512 * 1024 * 1024;
const REAPER_SESSION_LABEL = 'org.testcontainers.session-id';

export async function initializeRuntime(runId, { repoPath = process.cwd(), ryukDisabled = false, ryukRequired = true } = {}) {
  if (ryukDisabled) process.env.TESTCONTAINERS_RYUK_DISABLED = 'true';
  else delete process.env.TESTCONTAINERS_RYUK_DISABLED;
  const repoSlug = repositorySlug(repoPath);
  const resourcePrefix = repositoryRunPrefix(repoPath, runId);
  const runtime = await getContainerRuntimeClient();
  const docker = runtime.container.dockerode;
  let bootstrapNetwork = null;
  let reaperSession = null;
  if (!ryukDisabled) {
    try {
      bootstrapNetwork = await new Network({ nextUuid: () => `${resourcePrefix}-bootstrap` }).start();
      const bootstrapInfo = await docker.getNetwork(bootstrapNetwork.getId()).inspect();
      reaperSession = bootstrapInfo.Labels?.[REAPER_SESSION_LABEL];
      if (typeof reaperSession !== 'string' || !reaperSession) throw new Error('Testcontainers session cleanup is unavailable');
    } catch (error) {
      try { await bootstrapNetwork?.stop(); } catch {}
      bootstrapNetwork = null;
      if (ryukRequired) throw error;
      process.env.TESTCONTAINERS_RYUK_DISABLED = 'true';
    }
  }
  const labels = {
    'managed-by': 'odoo-testcontainers',
    'test-session': runId,
    repository: repoSlug,
  };
  if (reaperSession) labels[REAPER_SESSION_LABEL] = reaperSession;
  const networkName = `${resourcePrefix}-internal`;
  let createdNetwork;
  try {
    createdNetwork = await docker.createNetwork({
      Name: networkName,
      CheckDuplicate: true,
      Driver: 'bridge',
      Internal: true,
      Attachable: false,
      Ingress: false,
      EnableIPv6: false,
      Labels: labels,
    });
  } catch (error) {
    try { await bootstrapNetwork?.stop(); } catch {}
    throw error;
  }
  const network = docker.getNetwork(createdNetwork.id ?? createdNetwork.Id);
  network.name = networkName;
  return { runtime, docker, network, bootstrapNetwork, labels, reaperSession };
}

export async function buildImage(context, dockerfile, tag, buildArgs = {}) {
  let builder = GenericContainer.fromDockerfile(context, dockerfile).withBuildArgs(buildArgs);
  const image = await builder.build(tag, { deleteOnExit: false });
  return image.getName?.() ?? tag;
}

export async function localImageId(docker, reference) {
  const info = await docker.getImage(reference).inspect();
  if (typeof info.Id !== 'string' || !/^sha256:[0-9a-f]{64}$/.test(info.Id)) throw new Error('invalid image identity');
  return info.Id;
}

export async function createContainer(state, image, {
  command = [], entrypoint, environment = {}, network = null, aliases = [], networkMode = null,
  memory = CONTAINER_MEMORY_BYTES, cpus = 1, ports = [], readOnly = false, name = undefined,
} = {}) {
  const { docker, labels } = state;
  const hostConfig = { Memory: memory, NanoCpus: Math.round(cpus * 1_000_000_000), AutoRemove: false };
  if (networkMode) hostConfig.NetworkMode = networkMode;
  else if (network) hostConfig.NetworkMode = network.name;
  if (readOnly) hostConfig.ReadonlyRootfs = true;
  if (ports.length) {
    hostConfig.PortBindings = Object.fromEntries(ports.map((port) => [
      `${port}/tcp`, [{ HostIp: '127.0.0.1', HostPort: '0' }],
    ]));
  }
  const options = {
    Image: image,
    Cmd: command,
    Env: Object.entries(environment).map(([key, value]) => `${key}=${value}`),
    Labels: { ...labels },
    HostConfig: hostConfig,
  };
  if (entrypoint) options.Entrypoint = Array.isArray(entrypoint) ? entrypoint : [entrypoint];
  if (name) options.name = name;
  if (network && !networkMode) {
    options.NetworkingConfig = {
      EndpointsConfig: { [network.name]: { Aliases: aliases } },
    };
  }
  const container = await docker.createContainer(options);
  const info = await container.inspect();
  const expected = await localImageId(docker, image);
  if (info.Image !== expected) throw new Error('container image identity mismatch');
  return container;
}

export async function waitContainer(container, timeoutSeconds) {
  let timeout;
  try {
    const result = await Promise.race([
      container.wait(),
      new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error('container wait timed out')), timeoutSeconds * 1000);
      }),
    ]);
    return Number(result.StatusCode);
  } catch (error) {
    if (error.message === 'container wait timed out') {
      try { await container.stop({ t: 5 }); } catch {}
    }
    throw error;
  } finally { clearTimeout(timeout); }
}

export async function containerLogs(container, limit = 4 * 1024 * 1024, { capturePartial = false } = {}) {
  const stream = await container.logs({ stdout: true, stderr: true, follow: false, tail: 'all' });
  const output = new PassThrough();
  container.modem.demuxStream(stream, output, output);
  const chunks = [];
  let size = 0;
  try {
    for await (const chunk of output) {
      size += chunk.length;
      if (size > limit) throw new Error('log limit exceeded');
      chunks.push(chunk);
    }
  } catch (error) {
    if (capturePartial) error.partialLog = Buffer.concat(chunks).toString('utf8');
    throw error;
  }
  return Buffer.concat(chunks).toString('utf8');
}

export async function execContainer(container, command, timeoutMs = 30000) {
  const exec = await container.exec({ Cmd: command, AttachStdout: true, AttachStderr: true });
  const stream = await exec.start({ hijack: true, stdin: false });
  const output = [];
  let size = 0;
  const stdout = new PassThrough();
  const stderr = new PassThrough();
  container.modem.demuxStream(stream, stdout, stderr);
  const collect = async (source) => {
    for await (const chunk of source) {
      size += chunk.length;
      if (size > 1024 * 1024) throw new Error('container command output too large');
      output.push(Buffer.from(chunk));
    }
  };
  let timeout;
  try {
    const status = await Promise.race([
      Promise.all([collect(stdout), collect(stderr)]).then(() => exec.inspect()),
      new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error('container command timed out')), timeoutMs); }),
    ]);
    return { status: status.ExitCode, output: Buffer.concat(output).toString('utf8') };
  } finally { clearTimeout(timeout); }
}

export async function putArchive(container, destination, archive) {
  await container.putArchive(Readable.from([archive]), { path: destination });
}

export async function stopRemove(container) {
  if (!container) return true;
  try {
    const info = await container.inspect();
    if (info.State?.Running) await container.stop({ t: 5 });
    await container.remove({ force: true, v: true });
    return true;
  } catch (error) {
    if (error.statusCode === 404 || error.status === 404) return true;
    return false;
  }
}

export async function cleanupRuntime(state, containers, { uncertain = false, network = true, bootstrap = true } = {}) {
  let status = 'PASS';
  for (const container of containers.filter(Boolean)) {
    if (!(await stopRemove(container))) status = 'CLEANUP_FAILED';
  }
  if (network && state.network) {
    try { await state.network.remove(); }
    catch (error) { if (error.statusCode !== 404 && status !== 'CLEANUP_FAILED') status = 'CLEANUP_FAILED'; }
  }
  if (bootstrap && state.bootstrapNetwork) {
    try { await state.bootstrapNetwork.stop(); }
    catch (error) { if (error.statusCode !== 404 && status !== 'CLEANUP_FAILED') status = 'CLEANUP_FAILED'; }
  }
  return uncertain && status === 'PASS' ? 'NOT_VERIFIED' : status;
}
