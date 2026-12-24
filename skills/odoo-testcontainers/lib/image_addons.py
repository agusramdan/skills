"""Inspect the selected Odoo image for addons it already provides."""
import json
import re

from .resources import CONTAINER_MEMORY_LIMIT
from .runner import local_image_id, verify_container_image


_INSPECT_SCRIPT = r'''import json, os, sys
version = sys.argv[1]
roots = [
    '/usr/lib/python3/dist-packages/odoo/addons',
    '/var/lib/odoo/addons/%s.0' % version,
    '/mnt/extra-addons',
]
names = set()
for root in roots:
    try:
        entries = os.listdir(root)
    except OSError:
        continue
    for entry in entries:
        path = os.path.join(root, entry)
        if entry.endswith('.zip'):
            names.add(entry[:-4])
        elif os.path.isdir(path) and any(
            os.path.isfile(os.path.join(path, manifest))
            for manifest in ('__manifest__.py', '__openerp__.py')
        ):
            names.add(entry)
print(json.dumps(sorted(names)))
'''


def image_addon_names(client, image, version, labels):
    """Return modules visible through the standard addons paths in an image."""
    from docker.errors import NotFound
    from testcontainers.core.docker_client import create_labels

    image_id = local_image_id(client, image)
    probe = client.containers.create(
        image_id,
        entrypoint=['python3'],
        command=['-c', _INSPECT_SCRIPT, str(version)],
        network_mode='none',
        read_only=True,
        environment={'PYTHONDONTWRITEBYTECODE': '1'},
        labels=create_labels(image_id, labels),
        mem_limit=CONTAINER_MEMORY_LIMIT,
        nano_cpus=1000000000,
    )
    try:
        verify_container_image(probe, image_id)
        probe.start()
        status = probe.wait(timeout=60).get('StatusCode')
        output = probe.logs(stdout=True, stderr=True)
        if status != 0 or not isinstance(output, bytes) or len(output) > 1024 * 1024:
            raise ValueError('cannot inspect Odoo image addons')
        try:
            names = json.loads(output.decode('utf-8'))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError('invalid Odoo image addon inventory') from exc
        if not isinstance(names, list) or any(
            not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', name)
            for name in names
        ):
            raise ValueError('invalid Odoo image addon inventory')
        return set(names)
    finally:
        try:
            probe.remove(force=True)
        except NotFound:
            pass
