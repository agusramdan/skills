"""Fail-closed validation helpers for disposable test resources."""
import ast
import os
import stat
import re
import uuid
from pathlib import Path


def check_discovery_links(root, directory, dirs, files):
    """Reject directory links and links in addon trees without following them."""
    root, directory = Path(root), Path(directory)
    for name in dirs:
        if (directory / name).is_symlink():
            raise ValueError('linked directory forbidden')
    for name in files:
        if not (directory / name).is_symlink():
            continue
        parent = directory
        while True:
            if os.path.lexists(parent / '__manifest__.py'):
                raise ValueError('linked addon file forbidden')
            if parent == root:
                break
            parent = parent.parent


def database_name(version, module):
    if not re.fullmatch(r'[0-9]+', version) or not re.fullmatch(r'[a-z][a-z0-9_]*', module):
        raise ValueError('invalid version or module')
    prefix = 'test_odoo%s_' % version
    suffix = '_' + uuid.uuid4().hex
    if len(prefix) + len(suffix) + 1 > 63:
        raise ValueError('version too long')
    return prefix + module[:63 - len(prefix) - len(suffix)] + suffix


def read_manifest(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1024 * 1024:
                raise ValueError('invalid manifest file')
            data = source.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ValueError('manifest too large')
        result = ast.literal_eval(data.decode('utf-8'))
    except (ValueError, SyntaxError, UnicodeError) as exc:
        raise ValueError('invalid manifest') from exc
    if not isinstance(result, dict):
        raise ValueError('manifest must be a dictionary')
    return result


def owned_by(labels, session):
    return bool(re.fullmatch(r'[0-9a-f]{32}', session)) and labels.get('managed-by') == 'odoo-testcontainers' and labels.get('test-session') == session
