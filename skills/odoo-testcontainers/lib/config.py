"""Strict configuration for the implemented runner options."""
from pathlib import Path
import yaml
from .versions import ODOO_VERSIONS, POSTGRES_VERSIONS, default_postgres

DEFAULTS = {'odoo_version': '13', 'postgres_version': '10', 'addon_paths': [], 'timeout': 900,
            'report_dir': '.runtime/test-results', 'keep_on_failure': False,
            'ryuk_disabled': False, 'check_cleanup': True, 'capture_logs': False}
SECTIONS = {
    'odoo': {'version': 'odoo_version', 'addons_paths': 'addon_paths'},
    'postgres': {'version': 'postgres_version'},
    'testing': {'timeout_seconds': 'timeout', 'keep_on_failure': 'keep_on_failure',
                'ryuk_disabled': 'ryuk_disabled', 'check_cleanup': 'check_cleanup',
                'capture_logs': 'capture_logs'},
    'reports': {'directory': 'report_dir'},
}


def load_config(repo, explicit=None, overrides=None):
    root = Path(repo).resolve(strict=True)
    path = Path(explicit) if explicit else root / '.odoo-testcontainers.yaml'
    result = DEFAULTS.copy()
    postgres_explicit = False
    if explicit or path.exists():
        with path.open(encoding='utf-8') as stream:
            try:
                data = yaml.safe_load(stream)
            except yaml.YAMLError as exc:
                raise ValueError('invalid YAML') from exc
        if not isinstance(data, dict):
            raise ValueError('configuration must be a mapping')
        for section, values in data.items():
            if section not in SECTIONS or not isinstance(values, dict):
                raise ValueError('unsupported configuration section')
            for key, value in values.items():
                if key not in SECTIONS[section]:
                    raise ValueError('unsupported configuration option')
                result[SECTIONS[section][key]] = value
                if section == 'postgres' and key == 'version':
                    postgres_explicit = True
    if set(overrides or {}) - DEFAULTS.keys():
        raise ValueError('unsupported configuration override')
    result.update({k: v for k, v in (overrides or {}).items() if v is not None})
    if result['odoo_version'] not in ODOO_VERSIONS:
        raise ValueError('unsupported version')
    postgres_explicit = postgres_explicit or (overrides or {}).get('postgres_version') is not None
    if not postgres_explicit and result['odoo_version'] in ODOO_VERSIONS:
        result['postgres_version'] = default_postgres(result['odoo_version'])
    if result['odoo_version'] not in ODOO_VERSIONS or result['postgres_version'] not in POSTGRES_VERSIONS:
        raise ValueError('unsupported version')
    if not isinstance(result['addon_paths'], list):
        raise ValueError('invalid Odoo addon paths')
    from .repository_dependencies import sync_dependency_repositories
    dependency_paths = sync_dependency_repositories(root, result['odoo_version'])
    result['addon_paths'].extend(dependency_paths)
    addon_paths = []
    for configured_path in result['addon_paths']:
        if not isinstance(configured_path, str) or not configured_path:
            raise ValueError('invalid Odoo addon path')
        path = Path(configured_path)
        if not path.is_absolute():
            path = root / path
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError('invalid Odoo addon path') from exc
        if path == Path(path.anchor) or not path.is_dir():
            raise ValueError('invalid Odoo addon path')
        if path not in addon_paths:
            addon_paths.append(path)
    result['addon_paths'] = [str(path) for path in addon_paths]
    if type(result['timeout']) is not int or not 1 <= result['timeout'] <= 3600:
        raise ValueError('invalid timeout')
    if type(result['keep_on_failure']) is not bool:
        raise ValueError('invalid keep_on_failure')
    if type(result['ryuk_disabled']) is not bool:
        raise ValueError('invalid ryuk_disabled')
    if type(result['check_cleanup']) is not bool:
        raise ValueError('invalid check_cleanup')
    if type(result['capture_logs']) is not bool:
        raise ValueError('invalid capture_logs')
    if not isinstance(result['report_dir'], str) or not result['report_dir']:
        raise ValueError('invalid report directory')
    report = Path(result['report_dir'])
    runtime = root / '.runtime'
    allowed_roots = [(runtime / 'test-results', (runtime, runtime / 'test-results')),
                     (root / '.test-results', (root / '.test-results',))]
    report = (report if report.is_absolute() else root / report).resolve()
    if not any(report.is_relative_to(safe_root) and not any(path.is_symlink() for path in parents)
               for safe_root, parents in allowed_roots):
        raise ValueError('report directory outside allowed roots')
    result['report_dir'] = str(report)
    return result


def offer_default_config(repo, explicit=None, odoo_version=None, postgres_version=None,
                         stdin=None, stderr=None):
    """Warn once at CLI entry; offer exclusive creation only on a terminal."""
    import sys
    stdin = sys.stdin if stdin is None else stdin
    stderr = sys.stderr if stderr is None else stderr
    if explicit:
        return
    root = Path(repo)
    if not root.is_dir():
        return
    path = root / '.odoo-testcontainers.yaml'
    if path.exists() or path.is_symlink():
        return
    version = odoo_version or DEFAULTS['odoo_version']
    if version not in ODOO_VERSIONS:
        return
    postgres = postgres_version or default_postgres(version)
    if postgres not in POSTGRES_VERSIONS:
        return
    print('Warning: %s not found; using Odoo %s and PostgreSQL %s unless overridden.'
          % (path, version, postgres), file=stderr)
    if not stdin.isatty():
        print('To create it, run this command in an interactive terminal.', file=stderr)
        return
    print('Create this configuration (Odoo %s, PostgreSQL %s)? [y/N] '
          % (version, postgres), end='', file=stderr, flush=True)
    if stdin.readline().strip().lower() not in ('y', 'yes'):
        return
    try:
        with path.open('x', encoding='utf-8') as stream:
            stream.write('odoo:\n  version: "%s"\npostgres:\n  version: "%s"\n'
                         % (version, postgres))
    except FileExistsError:
        print('Configuration already exists; it was not overwritten.', file=stderr)
    except OSError as exc:
        print('Could not create configuration: %s' % exc.strerror, file=stderr)
    else:
        print('Created %s.' % path, file=stderr)
