"""Sync repository-level Odoo addon dependencies into a private runtime cache."""
import pathlib
import subprocess


def sync_dependency_repositories(repo, odoo_version):
    root = pathlib.Path(repo).resolve(strict=True)
    script = pathlib.Path(__file__).with_name('sync_oca_dependencies.sh')
    if not script.is_file():
        raise ValueError('dependency sync helper is missing')
    try:
        result = subprocess.run(
            ['bash', str(script), str(root), str(odoo_version)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError('cannot sync repository addon dependencies') from exc

    dependency_root = root / '.runtime' / 'oca-dependencies' / 'repos'
    if not dependency_root.exists():
        return []
    dependency_root = dependency_root.resolve(strict=True)
    paths = []
    for name in result.stdout.decode('utf-8').splitlines():
        if not name:
            continue
        if not name[0].isalnum() or any(
            not (character.isalnum() or character in '_.-') for character in name
        ):
            raise ValueError('invalid synced repository name')
        path = (dependency_root / name).resolve(strict=True)
        if not path.is_relative_to(dependency_root) or not path.is_dir():
            raise ValueError('invalid synced addon repository path')
        if path not in paths:
            paths.append(path)
    return [str(path) for path in paths]
