#!/usr/bin/env python3
"""Experimental isolated Odoo runner; see SKILL.md for limitations."""
import argparse
import json
import math
import os
import pathlib
import re
import shlex
import secrets
import signal
import sys
import time
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from odoo_testcontainers.lib.resources import CONTAINER_MEMORY_LIMIT
from odoo_testcontainers.lib.versions import ODOO_VERSIONS, POSTGRES_VERSIONS
from odoo_testcontainers.scripts.doctor import doctor
from odoo_testcontainers.lib.archive import dependency_archive, git_dependency_archive, upgrade_archive
from odoo_testcontainers.lib.image_addons import image_addon_names
from odoo_testcontainers.lib.guard import database_name
from odoo_testcontainers.lib.log_diagnostics import error_context, log_read_error, partial_log_context, runner_location
from odoo_testcontainers.lib.runner import archive_id, bounded_log, cleanup_resources, create_resource, discover, evaluate, image_addon_conflicts, observed_test_summary, odoo_command, runtime_identity, target_evidence, verify_container_image, verify_daemon


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--odoo-version', choices=ODOO_VERSIONS)
    parser.add_argument('--postgres-version', choices=POSTGRES_VERSIONS)
    parser.add_argument('--config')
    parser.add_argument('--keep-on-failure', action='store_true', default=None)
    parser.add_argument('--module', required=True)
    parser.add_argument('--mode', required=True, choices=['install', 'integration', 'upgrade', 'browser', 'unit'])
    image_source = parser.add_mutually_exclusive_group()
    image_source.add_argument('--browser-image', '--odoo-image', dest='browser_image', help='Local Odoo 13 image for browser mode; HttpCase requires Chromium and websocket-client')
    image_source.add_argument('--dockerfile', help='Build the Odoo image from this Dockerfile; its parent is the build context')
    selenium_source = parser.add_mutually_exclusive_group()
    selenium_source.add_argument('--selenium-image', help='Local Selenium server image with Python, pytest and selenium')
    selenium_source.add_argument('--selenium-dockerfile', help='Build the separate Selenium server and pytest image')
    baseline_source = parser.add_mutually_exclusive_group()
    baseline_source.add_argument('--baseline-dir', help='Directory containing the baseline addon for upgrade')
    baseline_source.add_argument('--baseline-git', help='Local Git commit, tag or branch for the upgrade baseline')
    parser.add_argument('--test-tags', help='Odoo native test selector (integration or upgrade)')
    parser.add_argument('--selector', help='Mode-native test selector (pytest node ID or Odoo test selector)')
    parser.add_argument('--list-tests', action='store_true', help='Discover runnable unit or integration selectors without executing tests')
    parser.add_argument('--timeout', type=int)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--trust-addons', action='store_true', help='Trust all loaded code, image and native logs; not safe for hostile addons')
    parser.add_argument('--report-dir', help='Directory for per-session summary and JUnit reports')
    parser.add_argument('--coverage', action='store_true', help='Measure addon source coverage in unit mode')
    parser.add_argument('--coverage-min', type=float, help='Minimum unit coverage percentage (default: 70)')
    parser.add_argument('--python-version', help='Require an exact Python version in unit mode (X.Y.Z)')
    parser.add_argument('--pythonpath', help='Additional container paths for unit test imports')
    parser.add_argument('--base-image', help='Override ODOO_BASE_IMAGE in a compatible unit Dockerfile')
    parser.add_argument('--build-context', help='Build context for the unit Dockerfile')
    args = parser.parse_args()
    if args.list_tests and args.mode not in ('unit', 'integration'):
        parser.error('--list-tests supports unit and integration modes')
    if args.list_tests and (args.selector is not None or args.test_tags is not None):
        parser.error('--list-tests cannot be combined with a selector')
    if args.selector is not None:
        if args.mode == 'unit':
            if args.test_tags is not None:
                parser.error('--selector cannot be combined with --test-tags')
            args.unit_selector = args.selector
        elif args.mode == 'integration':
            if args.test_tags is not None:
                parser.error('--selector cannot be combined with --test-tags')
            if args.selector == '*':
                args.test_tags = '*/' + args.module
            elif args.selector.startswith('/'):
                # Odoo defaults an omitted tag to `standard`; wildcard here so a
                # listed method remains selectable when it has only custom tags.
                args.test_tags = '*' + args.selector
            else:
                args.test_tags = args.selector
        else:
            parser.error('--selector supports unit and integration modes')
    else:
        args.unit_selector = None
    if args.mode != 'unit' and (args.coverage or args.coverage_min is not None or
                                args.python_version or args.pythonpath or args.base_image or args.build_context):
        parser.error('coverage, Python and build context options require unit mode')
    if args.coverage_min is not None and (not args.coverage or not math.isfinite(args.coverage_min) or
                                          not 0 <= args.coverage_min <= 100):
        parser.error('--coverage-min requires --coverage and a percentage from 0 through 100')
    if args.python_version and not re.fullmatch(r'\d+\.\d+\.\d+', args.python_version):
        parser.error('--python-version must be an exact version in X.Y.Z form')
    if args.build_context and not pathlib.Path(args.build_context).is_dir():
        parser.error('--build-context must be an existing directory')
    if args.test_tags is not None and (args.mode in ('install', 'unit') or not args.test_tags.strip()):
        parser.error('--test-tags requires a nonempty selector and integration or upgrade mode')
    remote_browser = bool(args.selenium_image or args.selenium_dockerfile)
    if remote_browser and args.mode != 'browser':
        parser.error('--selenium-image and --selenium-dockerfile require browser mode')
    if remote_browser and args.test_tags:
        parser.error('--test-tags applies to HttpCase, not Selenium pytest')
    if args.mode == 'browser' and not args.test_tags and not remote_browser:
        parser.error('browser requires --test-tags')
    if args.mode != 'browser' and args.browser_image:
        parser.error('--browser-image requires browser mode')
    try:
        from odoo_testcontainers.lib.config import load_config, offer_default_config
        offer_default_config(args.repo, args.config, args.odoo_version, args.postgres_version)
        config = load_config(args.repo, args.config, {k: getattr(args, k) for k in ('odoo_version', 'postgres_version', 'timeout', 'report_dir', 'keep_on_failure')})
        for key, value in config.items():
            setattr(args, key, value)
    except (OSError, ValueError, ImportError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'reason': 'INVALID_CONFIGURATION'}))
        return 2
    if getattr(args, 'ryuk_disabled', False):
        os.environ['TESTCONTAINERS_RYUK_DISABLED'] = 'true'
    else:
        os.environ.pop('TESTCONTAINERS_RYUK_DISABLED', None)
    if args.keep_on_failure:
        print(json.dumps({'status': 'BLOCKED', 'reason': 'keep-on-failure not supported with Ryuk'}))
        return 2
    dockerfile = pathlib.Path(args.dockerfile).resolve() if args.dockerfile else None
    selenium_dockerfile = pathlib.Path(args.selenium_dockerfile).resolve() if args.selenium_dockerfile else None
    default_dockerfile = False
    default_source = None
    if not (dockerfile or args.browser_image):
        from odoo_testcontainers.lib.dockerfile_selection import default_dockerfile as select_default
        dockerfile, default_dockerfile, default_source = select_default(
            args.repo, args.mode, remote_browser=remote_browser, version=args.odoo_version,
        )
    doctor_options = {'mode': args.mode, 'odoo_image': args.browser_image,
                      'selenium_image': args.selenium_image, 'selenium_dockerfile': selenium_dockerfile}
    if args.dockerfile:
        doctor_options['dockerfile'] = dockerfile
    if args.build_context:
        doctor_options['build_context'] = args.build_context
    validation = doctor(args.repo, args.odoo_version, args.module, args.config, config, **doctor_options)
    if not validation['ok']:
        print(json.dumps({'status': 'BLOCKED', 'reason': 'DOCTOR_FAILED', 'doctor': validation}))
        return 2
    addon_paths = getattr(args, 'addon_paths', [])
    baseline_archive = None
    baseline_git_commit = None
    baseline = None
    try:
        module = discover(pathlib.Path(args.repo), args.module)
        if args.mode == 'upgrade':
            if not args.baseline_git:
                if not args.baseline_dir:
                    raise ValueError('baseline directory or Git revision required')
                baseline = pathlib.Path(args.baseline_dir).resolve(strict=True)
                if baseline.name != args.module or discover(baseline.parent, args.module) != baseline:
                    raise ValueError('invalid baseline addon')
        elif args.baseline_dir or args.baseline_git:
            raise ValueError('baseline only supported for upgrade')
    except (OSError, ValueError):
        print(json.dumps({'status': 'BLOCKED', 'reason': 'invalid addon or baseline'}))
        return 2
    if module.parent == pathlib.Path('/'):
        print(json.dumps({'status': 'BLOCKED', 'reason': 'host root mount forbidden'}))
        return 2
    if args.mode == 'unit':
        from odoo_testcontainers.lib.unit import run_unit
        return run_unit(args, module, None, dockerfile, default_dockerfile, addon_paths, default_source)
    if remote_browser:
        from odoo_testcontainers.lib.selenium import run_selenium
        return run_selenium(args, module, None, dockerfile, default_dockerfile, selenium_dockerfile,
                            addon_paths, default_source)
    run_id = uuid.uuid4().hex
    db = database_name(args.odoo_version, args.module)
    command = odoo_command(db, args.module, args.mode, args.test_tags)
    if args.list_tests and args.mode == 'integration':
        inventory = (
            "import json,sys; from odoo import tools; from odoo.tests import loader; "
            "database,module=sys.argv[1:3]; tools.config.parse_config(['--database='+database, "
            "'--db_host=db','--db_user=odoo','--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons']); "
            "tools.config['test_tags']='*'; selectors=set(); "
            "[(selectors.add('/%s:%s.%s' % (module, type(case).__name__, case._testMethodName))) "
            "for position in ('at_install','post_install') for case in loader.unwrap_suite(loader.make_suite([module], position))]; "
            "print('ODOO_TEST_INVENTORY='+json.dumps(sorted(selectors)))"
        )
        install = shlex.join(odoo_command(db, args.module, 'install'))
        inventory_command = shlex.join(['python3', '-c', inventory, db, args.module])
        command = ['/bin/sh', '-c', install + ' && ' + inventory_command]
    if args.dry_run:
        print(json.dumps({'status': 'NOT_RUN'}))
        return 0
    # Reaper owns only its session; it complements finally on abrupt exits.
    from requests.exceptions import Timeout as RequestsTimeout
    from urllib3.exceptions import TimeoutError as UrllibTimeout
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.network import Network
    from testcontainers.core.docker_client import create_labels
    from testcontainers.core.container import Reaper
    from docker.types import EndpointConfig
    from docker import version as docker_version
    labels = {'managed-by': 'odoo-testcontainers', 'test-session': run_id}
    password = secrets.token_hex(24)
    network_candidate = network = pg = app = None
    result, cleanup, test_count = 'UNKNOWN_ERROR', 'PASS', None
    odoo_log = None
    observed_tests = None
    diagnostic = None
    capture = bool(getattr(args, 'capture_logs', False))
    error_details = read_error = failure_location = None
    stage = 'NETWORK_SETUP_FAILED'
    phase, evidence, origin_conflicts = 'provisioning', None, None
    uncertain = []
    identity = {}
    start = time.monotonic()
    def interrupted(signum, frame):
        if signum == signal.SIGALRM:
            raise TimeoutError('session deadline')
        raise InterruptedError('session interrupted')
    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM)}
    signal.alarm(args.timeout)
    try:
        network_candidate = Network(docker_network_kw={'labels': labels, 'internal': True})
        client = network_candidate._docker.client
        daemon_id = client.info().get('ID')
        verify_daemon(client, daemon_id)
        image_reference = args.browser_image if args.mode == 'browser' else 'odoo:%s.0' % args.odoo_version
        if dockerfile:
            stage = 'IMAGE_BUILD_FAILED'
            if default_source == 'skill':
                from odoo_testcontainers.lib.dockerfile_selection import skill_build_context
                with skill_build_context(args.repo, dockerfile) as (context, dockerfile_name):
                    built_image, _ = client.images.build(path=str(context), dockerfile=dockerfile_name, rm=True)
            else:
                context = pathlib.Path(args.repo).resolve() if default_dockerfile else dockerfile.parent
                dockerfile_name = str(dockerfile.relative_to(context))
                built_image, _ = client.images.build(path=str(context), dockerfile=dockerfile_name, rm=True)
            image_reference = built_image.id
        stage = 'IMAGE_RESOLUTION_FAILED'
        image_addons = (image_addon_names(client, image_reference, args.odoo_version, labels)
                        if addon_paths else set())
        stage = 'ADDON_ARCHIVE_FAILED'
        if args.mode == 'upgrade':
            if args.baseline_git:
                baseline_git_commit, baseline_archive = git_dependency_archive(
                    args.repo, args.baseline_git, args.module, addon_paths, image_addons,
                )
            else:
                baseline_archive = dependency_archive(baseline.parent, baseline.name,
                                                      addon_paths, image_addons)
        target_archive = dependency_archive(args.repo, module.name, addon_paths, image_addons)
        if baseline_archive is not None:
            target_archive = upgrade_archive(baseline_archive, target_archive, args.module)
        stage = 'IMAGE_RESOLUTION_FAILED'
        identity = runtime_identity(client, image_reference, target_archive, args.postgres_version)
        stage = 'NETWORK_SETUP_FAILED'
        network = create_resource(uncertain, network_candidate.create)
        uncertain.clear()
        stage = 'CONTAINER_OPERATION_FAILED'
        pg = DockerContainer(identity['postgres_image_id'], labels=labels, mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=1000000000).with_env('POSTGRES_USER', 'odoo').with_env('POSTGRES_PASSWORD', password).with_network(network).with_network_aliases('db')
        verify_daemon(pg.get_docker_client().client, daemon_id)
        if not getattr(args, 'ryuk_disabled', False):
            if getattr(args, 'check_cleanup', True):
                create_resource(uncertain, Reaper.get_instance)
                uncertain.clear()
            else:
                try:
                    Reaper.get_instance()
                except Exception:
                    pass
        pg_client = pg.get_docker_client().client
        pg._container = create_resource(uncertain, lambda: pg_client.containers.create(identity['postgres_image_id'], environment={'POSTGRES_USER': 'odoo', 'POSTGRES_PASSWORD': password}, network=network.name, networking_config={network.name: EndpointConfig(docker_version.__version__, aliases=['db'])}, labels=create_labels(identity['postgres_image_id'], labels), mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=1000000000))
        uncertain.clear()
        verify_container_image(pg.get_wrapped_container(), identity['postgres_image_id'])
        pg.get_wrapped_container().start()
        stage = 'DATABASE_READINESS_FAILED'
        deadline = time.monotonic() + min(args.timeout, 120)
        while time.monotonic() < deadline:
            if pg.get_wrapped_container().exec_run(['pg_isready', '-U', 'odoo']).exit_code == 0:
                break
            time.sleep(1)
        else:
            raise TimeoutError('database readiness')
        if args.mode == 'upgrade':
            phase = 'baseline'
            stage = 'BASELINE_SETUP_FAILED'
            initial = odoo_command(db, args.module, 'install')
            image = identity['odoo_image_id']
            app = DockerContainer(image, labels=labels, mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=2000000000).with_network(network)
            client = app.get_docker_client().client
            verify_daemon(client, daemon_id)
            app._container = create_resource(uncertain, lambda: client.containers.create(image, command=initial, environment={'PASSWORD': password}, network=network.name, labels=create_labels(image, labels), mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=2000000000))
            uncertain.clear()
            baseline_container = app.get_wrapped_container()
            verify_container_image(baseline_container, image)
            origin_conflicts = image_addon_conflicts(baseline_container, target_archive, args.odoo_version)
            if origin_conflicts:
                raise ValueError('addon origin conflict')
            if not baseline_container.put_archive('/mnt/extra-addons', baseline_archive):
                raise RuntimeError('baseline upload failed')
            baseline_container.start()
            baseline_exit = baseline_container.wait(timeout=args.timeout)['StatusCode']
            stage = 'LOG_READ_FAILED'
            baseline_log = bounded_log(baseline_container, capture_partial=capture)
            odoo_log = baseline_log
            stage = 'BASELINE_SETUP_FAILED'
            baseline_check = pg.get_wrapped_container().exec_run(['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'odoo', '-d', db, '-At', '-c', "SELECT state FROM ir_module_module WHERE name = '%s'" % args.module])
            baseline_state = baseline_check.output.decode('utf-8', errors='replace').strip() if baseline_check.exit_code == 0 else None
            # Provisional baseline evidence only; the final verdict still requires trust.
            if evaluate(baseline_exit, baseline_log, 'install', baseline_state, args.module, trusted=True, log_complete=True) != 'PASS':
                if capture:
                    error_details = error_context(baseline_log, 'odoo.log')
                raise RuntimeError('baseline installation not verified')
            app.stop()
            app = None
        phase = 'target'
        odoo_log = None
        stage = 'CONTAINER_OPERATION_FAILED'
        archive = target_archive
        image = identity['odoo_image_id']
        app = DockerContainer(image, labels=labels, mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=2000000000).with_env('PASSWORD', password).with_network(network).with_command(command)
        client = app.get_docker_client().client
        verify_daemon(client, daemon_id)
        app._container = create_resource(uncertain, lambda: client.containers.create(image, command=command, environment={'PASSWORD': password}, network=network.name, labels=create_labels(image, labels), mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=2000000000))
        uncertain.clear()
        wrapped = app.get_wrapped_container()
        verify_container_image(wrapped, image)
        origin_conflicts = image_addon_conflicts(wrapped, archive, args.odoo_version)
        if origin_conflicts:
            raise ValueError('addon origin conflict')
        if not wrapped.put_archive('/mnt/extra-addons', archive):
            raise RuntimeError('source upload failed')
        wrapped.start()
        exit_code = wrapped.wait(timeout=args.timeout)['StatusCode']
        stage = 'LOG_READ_FAILED'
        log = bounded_log(wrapped, capture_partial=capture)
        odoo_log = log
        stage = 'RESULT_EVALUATION_FAILED'
        if args.list_tests and args.mode == 'integration':
            inventories = re.findall(r'(?m)^ODOO_TEST_INVENTORY=(\[[^\n]*\])\s*$', log)
            if exit_code != 0 or len(inventories) != 1:
                print(json.dumps({'status': 'BLOCKED', 'mode': 'integration',
                                  'module': args.module, 'reason': 'TEST_DISCOVERY_FAILED'}))
                return 2
            selectors = json.loads(inventories[0])
            print(json.dumps({'status': 'DISCOVERED', 'mode': 'integration',
                              'module': args.module, 'selectors': selectors}))
            return 0
        observed_tests = observed_test_summary(log)
        if capture and (exit_code != 0 or
                        (observed_tests and observed_tests.get('observed_test_status') == 'FAILURES_OBSERVED')):
            error_details = error_context(log, 'odoo.log')
        # Identifiers are validated by discover and database_name; no shell is used.
        query = "SELECT state FROM ir_module_module WHERE name = '%s'" % args.module
        check = pg.get_wrapped_container().exec_run(
            ['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'odoo', '-d', db, '-At', '-c', query])
        state = check.output.decode('utf-8', errors='replace').strip() if check.exit_code == 0 else None
        # ponytail: image addon origins are unverified; inspect all image addon paths before allowing PASS.
        result, evidence, test_count = target_evidence(exit_code, log, args.mode, state, args.module, args.trust_addons, log_complete=True)
        phase = 'target_evaluated'
    except Exception as exc:
        pending: list[BaseException] = [exc]
        seen = set()
        timed_out = False
        while pending and len(seen) < 32:
            current = pending.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            if isinstance(current, (TimeoutError, RequestsTimeout, UrllibTimeout)):
                timed_out = True
                break
            if current.__cause__ is not None:
                pending.append(current.__cause__)
            elif not current.__suppress_context__ and current.__context__ is not None:
                pending.append(current.__context__)
        result = 'ADDON_ORIGIN_CONFLICT' if origin_conflicts else ('TIMEOUT' if timed_out or time.monotonic() - start >= args.timeout else 'UNKNOWN_ERROR')
        if not origin_conflicts:
            diagnostic = stage
            failure_location = runner_location(exc)
            if stage == 'LOG_READ_FAILED':
                read_error = log_read_error(exc, 'odoo.log')
                if capture:
                    odoo_log, error_details = partial_log_context(exc, 'odoo.log')
    finally:
        signal.alarm(0)
        # Ignore repeated termination signals while best-effort cleanup runs.
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        cleanup_result = cleanup_resources((app, pg), network, uncertain, network_candidate=network_candidate)
        cleanup = cleanup_result if getattr(args, 'check_cleanup', True) else None
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    summary = {'run_id': run_id, 'database': db, 'result': result, 'cleanup': cleanup, 'phase': phase, 'provisional_evidence': evidence, 'native_test_count': test_count, 'trusted_addons': args.trust_addons, 'duration_seconds': round(time.monotonic() - start, 2), 'module': args.module, 'mode': args.mode, 'odoo_version': args.odoo_version, 'postgres_version': args.postgres_version}
    summary['capture_logs'] = capture
    if read_error:
        summary['log_read_error'] = read_error
    if failure_location:
        summary['runner_location'] = failure_location
    if error_details:
        summary['error_context'] = error_details
    if observed_tests:
        summary.update(observed_tests)
    if cleanup is not None:
        summary['cleanup'] = cleanup
    else:
        summary.pop('cleanup', None)
    summary['diagnostic'] = diagnostic
    summary.update(identity)
    if baseline_archive is not None:
        summary['baseline_archive_id'] = archive_id(baseline_archive)
    if baseline_git_commit is not None:
        summary['baseline_git_commit'] = baseline_git_commit
    summary['origin_conflicts'] = origin_conflicts
    if args.report_dir:
        try:
            from odoo_testcontainers.lib.reporter import write_reports
            logs = {'odoo.log': odoo_log} if capture and odoo_log is not None else None
            write_reports(args.report_dir, summary, logs=logs)
        except OSError:
            summary['report_error'] = True
    from odoo_testcontainers.lib.reporter import safe_summary
    published = safe_summary(summary)
    if summary.get('report_error'):
        published['report_error'] = True
    print(json.dumps(published))
    return 0 if result == 'PASS' and (not getattr(args, 'check_cleanup', True) or cleanup == 'PASS') and not summary.get('report_error') else 1


if __name__ == '__main__':
    sys.exit(main())
