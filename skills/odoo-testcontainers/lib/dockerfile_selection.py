from contextlib import contextmanager
import pathlib
import shutil
import tempfile


def installed_skill_root():
    """Find skill assets when this module is imported from an installed CLI package."""
    package_root = pathlib.Path(__file__).resolve().parents[1]
    if (package_root / 'dockerfiles').is_dir():
        return package_root
    global_root = pathlib.Path.home() / '.agents' / 'skills' / 'odoo-testcontainers'
    if (global_root / 'dockerfiles').is_dir():
        return global_root
    return package_root


def skill_root(repo):
    """Return the project copy when present, otherwise this installed skill."""
    repo = pathlib.Path(repo).resolve()
    project_skill = repo / '.agents' / 'skills' / 'odoo-testcontainers'
    if (project_skill / 'unit' / 'scripts' / 'run_tests.py').is_file():
        return project_skill
    return installed_skill_root()


def default_dockerfile(repo, mode, remote_browser=False, version='13'):
    """Select the shared per-version Odoo image or a browser-specific image."""
    repo = pathlib.Path(repo).resolve()
    project_skill = repo / '.agents' / 'skills' / 'odoo-testcontainers'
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
        candidate = project_skill / 'dockerfiles' / str(version) / filename
        if project_skill.is_dir():
            return candidate, True, 'skill'
        installed = installed_skill_root() / 'dockerfiles' / str(version) / filename
        return installed, True, 'skill'
    return None, False, None


@contextmanager
def skill_build_context(repo, dockerfile, base_context=None):
    """Stage project requirements and installed skill assets inside a Docker context."""
    repo = pathlib.Path(repo).resolve()
    base = pathlib.Path(base_context).resolve() if base_context else repo
    source_dockerfile = pathlib.Path(dockerfile).resolve()
    skill = source_dockerfile.parents[2]
    dependency_requirements = repo / '.runtime' / 'oca-dependencies' / 'requirements.txt'
    has_dependency_requirements = dependency_requirements.exists()
    if has_dependency_requirements and (dependency_requirements.is_symlink() or not dependency_requirements.is_file()):
        raise ValueError('invalid repository dependency requirements')
    if (source_dockerfile.is_relative_to(base) and skill.is_relative_to(base)
            and not has_dependency_requirements):
        yield base, source_dockerfile.relative_to(base).as_posix()
        return
    with tempfile.TemporaryDirectory(prefix='odoo-testcontainers-build-') as temporary:
        context = pathlib.Path(temporary)
        shutil.copy2(base / 'requirements.txt', context / 'requirements.txt')
        test_requirements = base / 'test-requirements.txt'
        if test_requirements.is_file():
            shutil.copy2(test_requirements, context / 'test-requirements.txt')
        if has_dependency_requirements:
            staged_requirements = context / 'test-requirements.txt'
            if staged_requirements.is_file():
                with staged_requirements.open('a', encoding='utf-8') as output:
                    if output.tell():
                        output.write('\n')
                    output.write(dependency_requirements.read_text(encoding='utf-8'))
            else:
                shutil.copy2(dependency_requirements, staged_requirements)
        staged_dockerfile = context / source_dockerfile.name
        shutil.copy2(source_dockerfile, staged_dockerfile)
        if source_dockerfile.name == 'Dockerfile':
            unit_context = context / '.agents' / 'skills' / 'odoo-testcontainers' / 'unit'
            unit_context.mkdir(parents=True)
            for directory in ('scripts', 'examples'):
                shutil.copytree(skill / 'unit' / directory, unit_context / directory)
        yield context, staged_dockerfile.name
