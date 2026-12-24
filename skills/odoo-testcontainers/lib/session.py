"""Explicit session resource operations; Docker labels are not authentication."""
import re


def resources(client, session=None):
    if session is not None and not re.fullmatch(r'[0-9a-f]{32}', session):
        raise ValueError('invalid session identifier')
    filters = {'label': ['managed-by=odoo-testcontainers']}
    if session:
        filters['label'].append('test-session=' + session)
    return {'containers': client.containers.list(all=True, filters=filters),
            'networks': client.networks.list(filters=filters),
            'volumes': client.volumes.list(filters=filters)}


def describe(items):
    return {kind: [{'id': item.id, 'name': item.name,
                    'session': (item.labels or {}).get('test-session')}
                   for item in objects] for kind, objects in items.items()}


def cleanup(client, session):
    if not re.fullmatch(r'[0-9a-f]{32}', session):
        raise ValueError('invalid session identifier')
    # ponytail: no authenticated ownership inventory exists; add one before deleting.
    return ['cleanup disabled: ownership cannot be established from labels']
