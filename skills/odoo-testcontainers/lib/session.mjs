import { ownedBy } from './guard.mjs';

const SESSION_ID = /^[0-9a-f]{32}$/;

export async function resources(docker, session = null) {
  if (session !== null && !SESSION_ID.test(session)) throw new Error('invalid session identifier');
  const labels = ['managed-by=odoo-testcontainers'];
  if (session) labels.push(`test-session=${session}`);
  const filters = JSON.stringify({ label: labels });
  const [containers, networks, volumeResult] = await Promise.all([
    docker.listContainers({ all: true, filters }),
    docker.listNetworks({ filters }),
    docker.listVolumes({ filters }),
  ]);
  return {
    containers: containers.filter((item) => ownedBy(item.Labels, session ?? item.Labels?.['test-session'])).map((item) => ({
      id: item.Id, name: (item.Names ?? []).map((name) => name.replace(/^\//, '')).join(','),
      session: item.Labels?.['test-session'],
    })),
    networks: networks.filter((item) => ownedBy(item.Labels, session ?? item.Labels?.['test-session'])).map((item) => ({
      id: item.Id, name: item.Name, session: item.Labels?.['test-session'],
    })),
    volumes: (volumeResult.Volumes ?? []).filter((item) => ownedBy(item.Labels, session ?? item.Labels?.['test-session'])).map((item) => ({
      id: item.Name, name: item.Name, session: item.Labels?.['test-session'],
    })),
  };
}

export function describe(items) { return items; }

export async function cleanup(_docker, session) {
  if (!SESSION_ID.test(session)) throw new Error('invalid session identifier');
  return ['cleanup disabled: ownership cannot be established from labels'];
}
