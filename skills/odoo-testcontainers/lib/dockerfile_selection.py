import pathlib


def default_dockerfile(repo, mode, remote_browser=False, version='13'):
    """Select the shared per-version Odoo image or a browser-specific image."""
    repo = pathlib.Path(repo).resolve()
    skill_root = repo / '.agents' / 'skills' / 'odoo-testcontainers'
    repo_name = None
    if mode == 'browser' and not remote_browser:
        repo_name = 'Dockerfile.browser'
    elif mode in ('install', 'upgrade'):
        repo_name = 'Dockerfile.' + mode
    if repo_name:
        candidate = repo / 'tests' / repo_name
        if candidate.is_file():
            return candidate, True, 'repo'
    if mode in ('unit', 'integration') or mode == 'browser':
        filename = 'Dockerfile.browser' if mode == 'browser' and not remote_browser else 'Dockerfile'
        return skill_root / 'dockerfiles' / str(version) / filename, True, 'skill'
    return None, False, None
