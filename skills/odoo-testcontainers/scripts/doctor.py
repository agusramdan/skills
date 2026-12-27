#!/usr/bin/env python3
"""Validate prerequisites without provisioning resources."""
import argparse
import importlib.util
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from odoo_testcontainers.lib.runner import discover
from odoo_testcontainers.lib.versions import ODOO_VERSIONS, POSTGRES_VERSIONS, default_postgres


def available_memory():
    try:
        for line in pathlib.Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def cgroup_available_memory():
    """Return remaining cgroup v2 memory when its limit can be read."""
    try:
        membership = pathlib.Path('/proc/self/cgroup').read_text().splitlines()
        relative = next(line.split(':', 2)[2] for line in membership if line.startswith('0::'))
        root = pathlib.Path('/sys/fs/cgroup')
        group = (root / relative.lstrip('/')).resolve()
        if not group.is_relative_to(root):
            return None
        available = []
        for directory in (group, *group.parents):
            if not directory.is_relative_to(root):
                break
            try:
                limit = (directory / 'memory.max').read_text().strip()
                if limit != 'max':
                    used = int((directory / 'memory.current').read_text().strip())
                    available.append(max(0, int(limit) - used))
            except (OSError, ValueError):
                break
        return min(available) if available else None
    except (OSError, StopIteration, ValueError, IndexError):
        return None


def doctor(repo, version, module=None, config=None, overrides=None, dockerfile=None, unit=False,
           mode=None, odoo_image=None, selenium_image=None, selenium_dockerfile=None,
           build_context=None):
    checks = {}
    details = {}
    checks['python'] = sys.version_info >= (3, 10)
    checks['dependencies'] = all(importlib.util.find_spec(x) is not None for x in ('docker', 'testcontainers', 'yaml'))
    checks['version'] = version in ODOO_VERSIONS
    root = pathlib.Path(repo).resolve()
    checks['repository'] = root.is_dir() and root != pathlib.Path('/')
    try:
        checks['disk'] = checks['repository'] and shutil.disk_usage(root).free >= 1024 ** 3
    except OSError:
        checks['disk'] = False
    host_memory = available_memory()
    cgroup_memory = cgroup_available_memory()
    effective_memory = min(host_memory, cgroup_memory) if cgroup_memory is not None else host_memory
    checks['memory'] = effective_memory >= 1024 ** 3
    details['memory'] = {'host_available_bytes': host_memory, 'cgroup_available_bytes': cgroup_memory,
                         'cgroup_status': 'observed' if cgroup_memory is not None else 'unknown_or_unlimited'}
    selected_mode = 'unit' if unit else mode
    remote_browser = bool(selenium_image or selenium_dockerfile)
    from odoo_testcontainers.lib.dockerfile_selection import skill_root
    root_skill = skill_root(root)
    default_build = selected_mode in ('unit', 'integration', 'browser') and not (dockerfile or odoo_image)
    default_source = None
    if not (dockerfile or odoo_image):
        from odoo_testcontainers.lib.dockerfile_selection import default_dockerfile as select_default
        dockerfile, default_build, default_source = select_default(
            root, selected_mode, remote_browser=remote_browser, version=version,
        )
        if default_source == 'skill' and dockerfile:
            root_skill = pathlib.Path(dockerfile).resolve().parents[2]
    build_paths = []
    if dockerfile:
        build_paths.append(pathlib.Path(dockerfile))
        if default_source == 'skill':
            build_root = pathlib.Path(build_context).resolve() if build_context else root
            build_paths.append(build_root / 'requirements.txt')
            optional_test_requirements = build_root / 'test-requirements.txt'
            if optional_test_requirements.exists():
                build_paths.append(optional_test_requirements)
            if selected_mode in ('unit', 'integration') or (selected_mode == 'browser' and remote_browser):
                unit_root = root_skill / 'unit'
                build_paths.append(unit_root / 'examples' / 'requirements.txt')
                build_paths.extend(unit_root / 'scripts' / name for name in
                                   ('run_tests.py', 'isolation.py', 'mock_odoo.py'))
    if selected_mode == 'unit':
        unit_scripts = root_skill / 'unit' / 'scripts'
        build_paths.extend([unit_scripts / 'run_tests.py', unit_scripts / 'isolation.py', unit_scripts / 'mock_odoo.py'])
    if build_context:
        checks['build_context'] = pathlib.Path(build_context).is_dir()
    if selenium_dockerfile:
        build_paths.append(pathlib.Path(selenium_dockerfile))
    build_paths = list(dict.fromkeys(build_paths))
    checks['build_inputs'] = all(path.is_file() for path in build_paths)
    details['build'] = {'status': 'not_built' if build_paths else 'not_required',
                        'missing_inputs': [str(path) for path in build_paths if not path.is_file()],
                        'context_contents': 'not_verified' if build_paths else 'not_applicable'}
    try:
        from odoo_testcontainers.lib.config import load_config
        resolved_config = load_config(root, explicit=config, overrides={**(overrides or {}), 'odoo_version': version})
        checks['configuration'] = True
        details['reports'] = {'directory': resolved_config['report_dir'], 'status': 'validated_not_written'}
    except (ValueError, OSError, TypeError, ImportError):
        checks['configuration'] = False
        details['reports'] = {'status': 'invalid_configuration'}
    checks['module'] = module is None
    if checks['repository'] and module:
        try:
            discover(root, module)
            checks['module'] = True
        except (ValueError, OSError):
            checks['module'] = False
    checks['addon_sources'] = True
    details['addon_sources'] = {'status': 'not_requested' if module is None else 'not_checked'}
    if module is not None and checks['module'] and checks['configuration']:
        try:
            from odoo_testcontainers.lib.archive import validate_addon_sources
            validate_addon_sources(root, module, resolved_config['addon_paths'])
            checks['addon_sources'] = True
            details['addon_sources'] = {'status': 'validated'}
        except (ValueError, OSError):
            checks['addon_sources'] = False
            details['addon_sources'] = {'status': 'invalid_or_ambiguous'}
    images = [] if selected_mode == 'unit' else ['postgres:%s' % (resolved_config['postgres_version'] if checks['configuration'] else default_postgres(version))]
    if odoo_image:
        images.append(odoo_image)
    elif not dockerfile and selected_mode != 'unit':
        images.append('odoo:%s.0' % version)
    if selenium_image:
        images.append(selenium_image)
    details['images'] = {'required': images, 'missing_or_unavailable': [], 'status': 'not_checked'}
    details['docker_storage'] = {'status': 'unknown'}
    client = None
    try:
        import docker
        client = docker.from_env(timeout=5)
        checks['docker'] = bool(client.ping())
    except Exception:
        checks['docker'] = False
    checks['images'] = False
    if checks['docker']:
        try:
            for image in images:
                try:
                    client.images.get(image)
                except Exception:
                    details['images']['missing_or_unavailable'].append(image)
            checks['images'] = not details['images']['missing_or_unavailable']
            details['images']['status'] = 'checked'
            # A Unix socket can be forwarded, so a local path is only an observation.
            base_url = client.api.base_url
            docker_root = client.info().get('DockerRootDir')
            if base_url.startswith('http+docker://') and docker_root and pathlib.Path(docker_root).is_dir():
                free = shutil.disk_usage(docker_root).free
                details['docker_storage'] = {'status': 'local_path_observed', 'available_bytes': free}
        except Exception:
            details['docker_storage'] = {'status': 'unknown'}
    if client is not None:
        try:
            client.close()
        except Exception:
            pass
    actions = {
        'python': 'Rebuild the CLI image, which supplies Python 3.10 or later for the runner.',
        'dependencies': 'Install the skill dependencies in the active Python environment.',
        'version': 'Use an Odoo version from 13 through 20.',
        'repository': 'Provide an accessible repository directory.',
        'disk': 'Provide at least 1 GiB free on the repository filesystem.',
        'memory': 'Provide at least 1 GiB available memory.',
        'configuration': 'Check the configuration keys, values and report directory.',
        'module': 'Check the addon name and repository discovery.',
        'addon_sources': 'Check configured addon roots and remove ambiguous addon names.',
        'build_inputs': 'Check the missing build and unit-runner files listed in details.',
        'build_context': 'Provide an existing build context directory.',
        'docker': 'Check Docker daemon access for this process.',
        'images': 'Check local image availability and Docker daemon access.',
    }
    details['suggested_actions'] = {name: actions[name] for name, ok in checks.items() if not ok and name in actions}
    return {'ok': all(checks.values()), 'checks': checks, 'details': details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--odoo-version', choices=ODOO_VERSIONS)
    parser.add_argument('--postgres-version', choices=POSTGRES_VERSIONS)
    parser.add_argument('--module')
    parser.add_argument('--config', help='Explicit configuration file')
    parser.add_argument('--report-dir', help='Report directory within an allowed repository results root')
    parser.add_argument('--mode', choices=['install', 'integration', 'upgrade', 'browser', 'unit'])
    parser.add_argument('--build-context', help='Build context for a unit Dockerfile')
    image = parser.add_mutually_exclusive_group()
    image.add_argument('--dockerfile')
    image.add_argument('--odoo-image', '--browser-image', dest='odoo_image')
    selenium = parser.add_mutually_exclusive_group()
    selenium.add_argument('--selenium-image')
    selenium.add_argument('--selenium-dockerfile')
    args = parser.parse_args()
    if args.build_context and args.mode != 'unit':
        parser.error('--build-context requires unit mode')
    if args.odoo_image and args.mode != 'browser':
        parser.error('--odoo-image requires browser mode')
    if (args.selenium_image or args.selenium_dockerfile) and args.mode != 'browser':
        parser.error('Selenium options require browser mode')
    from odoo_testcontainers.lib.config import load_config, offer_default_config
    offer_default_config(args.repo, args.config, args.odoo_version, args.postgres_version)
    try:
        version = load_config(args.repo, explicit=args.config, overrides={
            'odoo_version': args.odoo_version, 'postgres_version': args.postgres_version,
        })['odoo_version']
    except (OSError, ValueError, ImportError):
        version = args.odoo_version or '13'
    result = doctor(args.repo, version, args.module, args.config,
                    overrides={'report_dir': args.report_dir, 'postgres_version': args.postgres_version}, dockerfile=args.dockerfile,
                    mode=args.mode, odoo_image=args.odoo_image, selenium_image=args.selenium_image,
                    selenium_dockerfile=args.selenium_dockerfile, build_context=args.build_context)
    print(json.dumps(result))
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())
