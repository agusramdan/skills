"""Build a confined archive without following links or special files."""
import io
import os
import stat
import tarfile
import ast
import re
import subprocess
import tempfile
from pathlib import Path
from .guard import check_discovery_links


def git_dependency_archive(repo, revision, module, addon_paths=None, image_addons=None):
    """Archive an addon and its local dependencies from one immutable Git commit."""
    root = Path(repo).resolve(strict=True)

    def git(*arguments):
        try:
            return subprocess.run(
                ['git', '--no-optional-locks', '-C', str(root), *arguments],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ValueError('cannot read Git baseline') from exc

    if not revision or revision.startswith('-'):
        raise ValueError('invalid Git revision')
    git_root = Path(os.fsdecode(git('rev-parse', '--show-toplevel').rstrip(b'\n'))).resolve(strict=True)
    relative_root = root.relative_to(git_root)
    commit = git('rev-parse', '--verify', '--end-of-options', revision + '^{commit}').decode('ascii').strip()
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit):
        raise ValueError('invalid Git commit')
    listing = git('ls-tree', '-r', '-z', '--full-tree', commit, '--', str(relative_root))
    if len(listing) > 16 * 1024 * 1024:
        raise ValueError('Git tree listing too large')
    files = {}
    for record in listing.split(b'\0'):
        if not record:
            continue
        metadata, raw_path = record.split(b'\t', 1)
        mode, kind, object_id = metadata.decode('ascii').split(' ')
        path = Path(os.fsdecode(raw_path))
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('invalid Git path')
        path = path.relative_to(relative_root)
        if mode not in ('100644', '100755') or kind != 'blob':
            raise ValueError('Git baseline contains a link or submodule')
        files[path] = object_id

    def blob(object_id, limit):
        size = int(git('cat-file', '-s', object_id))
        if size > limit:
            raise ValueError('Git baseline exceeds size limit')
        data = git('cat-file', 'blob', object_id)
        if len(data) != size:
            raise ValueError('invalid Git object size')
        return data

    pending, selected, total = [module], set(), 0
    with tempfile.TemporaryDirectory(prefix='odoo-git-baseline-') as temp:
        destination = Path(temp)
        while pending:
            name = pending.pop()
            if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', name):
                raise ValueError('invalid dependency name')
            if name in selected:
                continue
            selected.add(name)
            manifests = [path for path in files if path.name == '__manifest__.py' and path.parent.name == name]
            if not manifests:
                if name == module:
                    raise ValueError('missing baseline target')
                continue
            if len(manifests) != 1:
                raise ValueError('ambiguous baseline addon')
            manifest = manifests[0]
            raw = blob(files[manifest], 1024 * 1024)
            try:
                parsed = ast.literal_eval(raw.decode('utf-8'))
            except (SyntaxError, UnicodeError) as exc:
                raise ValueError('invalid baseline manifest') from exc
            if not isinstance(parsed, dict) or not isinstance(parsed.get('depends', []), list):
                raise ValueError('invalid baseline dependencies')
            pending.extend(parsed.get('depends', []))
            for path, object_id in files.items():
                if not path.is_relative_to(manifest.parent):
                    continue
                data = raw if path == manifest else blob(object_id, 64 * 1024 * 1024 - total)
                total += len(data)
                if total > 64 * 1024 * 1024:
                    raise ValueError('Git baseline exceeds size limit')
                target = destination / name / path.relative_to(manifest.parent)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        return commit, dependency_archive(destination, module, addon_paths, image_addons)


def discover_addon_sources(repo, addon_paths=None):
    root = Path(repo).resolve(strict=True)
    roots = [root]
    if addon_paths is None:
        addon_paths = []
    if not isinstance(addon_paths, (list, tuple)):
        raise ValueError('invalid addon source roots')
    for configured_path in addon_paths:
        if not isinstance(configured_path, (str, os.PathLike)) or not str(configured_path):
            raise ValueError('invalid addon source root')
        source_root = Path(configured_path)
        if not source_root.is_absolute():
            source_root = root / source_root
        source_root = source_root.resolve(strict=True)
        if source_root == Path(source_root.anchor) or not source_root.is_dir():
            raise ValueError('invalid addon source root')
        if source_root not in roots:
            roots.append(source_root)

    sources = {}

    def fail(exc):
        raise exc

    for source_root in roots:
        for directory, dirs, files in os.walk(source_root, followlinks=False, onerror=fail):
            check_discovery_links(source_root, directory, dirs, files)
            if '__manifest__.py' not in files:
                continue
            candidate = Path(directory)
            name = candidate.name
            if not re.fullmatch(r'[a-z][a-z0-9_]*', name):
                continue
            entries = sources.setdefault(name, [])
            if not any(existing == candidate for _, existing in entries):
                entries.append((source_root, candidate))
            # Odoo resolves modules directly under an addons path. A manifest
            # nested inside an addon is fixture data, not another addon source.
            dirs.clear()
    if any(len(candidates) > 1 for candidates in sources.values()):
        raise ValueError('ambiguous addon source')
    return sources


def validate_addon_sources(repo, module, addon_paths=None):
    sources = discover_addon_sources(repo, addon_paths)
    if module not in sources:
        raise ValueError('missing target')
    return sources


def dependency_archive(repo, module, addon_paths=None, image_addons=None):
    sources = validate_addon_sources(repo, module, addon_paths)
    image_addons = set(image_addons or ())

    pending = [module]
    seen = set()
    output = BoundedArchive()
    with tarfile.open(fileobj=output, mode='w') as combined:
        while pending:
            name = pending.pop()
            if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', name):
                raise ValueError('invalid dependency name')
            if name in seen:
                continue
            seen.add(name)
            if name != module and name in image_addons:
                continue  # The selected Odoo image already supplies this dependency.
            candidates = sources.get(name, [])
            if not candidates:
                if name == module:
                    raise ValueError('missing target')
                continue  # Odoo image may provide this dependency.
            if len(candidates) != 1:
                raise ValueError('ambiguous addon')
            source_root, candidate = candidates[0]
            fd = os.open(source_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for part in candidate.parent.relative_to(source_root).parts:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = child
                data = addon_archive(fd, name)
            finally:
                os.close(fd)
            with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as source:
                manifest = source.extractfile(name + '/__manifest__.py')
                if manifest is None:
                    raise ValueError('missing manifest')
                try:
                    raw = manifest.read(1024 * 1024 + 1)
                    if len(raw) > 1024 * 1024:
                        raise ValueError('manifest too large')
                    parsed = ast.literal_eval(raw.decode('utf-8'))
                except (SyntaxError, UnicodeError) as exc:
                    raise ValueError('invalid manifest') from exc
                if not isinstance(parsed, dict) or not isinstance(parsed.get('depends', []), list):
                    raise ValueError('invalid dependencies')
                pending.extend(parsed.get('depends', []))
                for entry in source:
                    combined.addfile(entry, source.extractfile(entry) if entry.isfile() else None)
    return output.getvalue()


def upgrade_archive(baseline, target, module):
    def entries(data):
        groups = {}
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as source:
            for entry in source:
                name = entry.name.split('/')[0]
                content = source.extractfile(entry).read() if entry.isfile() else None
                groups.setdefault(name, []).append((entry, content))
        return groups

    old, new = entries(baseline), entries(target)
    for name in old.keys() & new.keys() - {module}:
        def signature(group):
            return [(entry.name, entry.type, entry.mode, content) for entry, content in group]
        if signature(old[name]) != signature(new[name]):
            raise ValueError('conflicting baseline dependency: ' + name)
    old.update(new)
    output = BoundedArchive()
    with tarfile.open(fileobj=output, mode='w') as combined:
        for group in old.values():
            for entry, content in group:
                combined.addfile(entry, io.BytesIO(content) if content is not None else None)
    return output.getvalue()


class BoundedArchive(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > 64 * 1024 * 1024:
            raise ValueError('archive exceeds 64 MiB')
        return super().write(data)


def addon_archive(parent, module):
    if not module.isidentifier() or '/' in module:
        raise ValueError('invalid module name')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.dup(parent) if isinstance(parent, int) else os.open(parent, flags)
    output = BoundedArchive()
    try:
        with tarfile.open(fileobj=output, mode='w') as archive:
            def add(directory, name, relative):
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    fd = os.open(name, flags, dir_fd=directory)
                    try:
                        actual = os.fstat(fd)
                        if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
                            raise ValueError('source changed during archive')
                        entry = tarfile.TarInfo(relative)
                        entry.type, entry.mode = tarfile.DIRTYPE, 0o755
                        archive.addfile(entry)
                        for child in sorted(os.listdir(fd)):
                            add(fd, child, relative + '/' + child)
                    finally:
                        os.close(fd)
                elif stat.S_ISREG(info.st_mode):
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                    with os.fdopen(fd, 'rb') as source:
                        actual = os.fstat(source.fileno())
                        if not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1 or (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
                            raise ValueError('source changed during archive')
                        entry = tarfile.TarInfo(relative)
                        entry.mode, entry.size = 0o644, actual.st_size
                        archive.addfile(entry, source)
                else:
                    raise ValueError('links and special files are forbidden')
            add(root, module, module)
    finally:
        os.close(root)
    return output.getvalue()
