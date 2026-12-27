"""Run pytest browser tests against isolated Odoo and Selenium containers."""
import json
import pathlib
import re
import secrets
import signal
import time
import uuid

from .archive import dependency_archive
from .guard import database_name
from .image_addons import image_addon_names
from .log_diagnostics import error_context, log_read_error, partial_log_context, runner_location
from .resources import CONTAINER_MEMORY_LIMIT
from .runner import (archive_id, bounded_log, cleanup_resources, create_resource,
                     image_addon_conflicts, local_image_id, verify_container_image,
                     verify_daemon)


def run_selenium(args, module, archive, dockerfile, default_dockerfile, selenium_dockerfile,
                 addon_paths=None, dockerfile_source=None):
    if not (module / 'tests' / 'browser').is_dir():
        print(json.dumps({'status': 'BLOCKED', 'reason': 'BROWSER_TESTS_MISSING'}))
        return 2
    if args.dry_run:
        print(json.dumps({'status': 'NOT_RUN'}))
        return 0

    from docker.types import EndpointConfig
    from docker import version as docker_version
    from testcontainers.core.container import DockerContainer, Reaper
    from testcontainers.core.docker_client import create_labels
    from testcontainers.core.network import Network
    from .reporter import safe_summary, write_reports

    run_id = uuid.uuid4().hex
    db = database_name(args.odoo_version, module.name)
    password = secrets.token_hex(24)
    labels = {'managed-by': 'odoo-testcontainers', 'test-session': run_id}
    result, evidence, cleanup, phase = 'UNKNOWN_ERROR', None, 'PASS', 'provisioning'
    test_log = None
    diagnostic = None
    capture = bool(getattr(args, 'capture_logs', False))
    error_details = read_error = failure_location = None
    stage = 'NETWORK_SETUP_FAILED'
    uncertain, resources, identity = [], [], {}
    network_candidate = network = pg = odoo = browser = tests = None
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
        odoo_ref = args.browser_image or 'odoo:%s.0' % args.odoo_version
        if dockerfile:
            stage = 'IMAGE_BUILD_FAILED'
            if dockerfile_source == 'skill':
                from .dockerfile_selection import skill_build_context
                with skill_build_context(args.repo, dockerfile) as (context, dockerfile_name):
                    built, _ = client.images.build(path=str(context), dockerfile=dockerfile_name, rm=True)
            else:
                context = pathlib.Path(args.repo).resolve() if default_dockerfile else dockerfile.parent
                built, _ = client.images.build(path=str(context), dockerfile=str(dockerfile.relative_to(context)), rm=True)
            odoo_ref = built.id
        selenium_ref = args.selenium_image
        if selenium_dockerfile:
            stage = 'IMAGE_BUILD_FAILED'
            built, _ = client.images.build(path=str(selenium_dockerfile.parent), dockerfile=selenium_dockerfile.name, rm=True)
            selenium_ref = built.id
        stage = 'IMAGE_RESOLUTION_FAILED'
        pg_image = local_image_id(client, 'postgres:%s' % args.postgres_version)
        odoo_image = local_image_id(client, odoo_ref)
        selenium_image = local_image_id(client, selenium_ref)
        if archive is None:
            image_addons = (image_addon_names(client, odoo_image, args.odoo_version, labels)
                            if addon_paths else set())
            stage = 'ADDON_ARCHIVE_FAILED'
            archive = dependency_archive(args.repo, module.name, addon_paths, image_addons)
        identity['addon_archive_id'] = archive_id(archive)
        identity.update(postgres_image_id=pg_image, odoo_image_id=odoo_image,
                        selenium_image_id=selenium_image)
        stage = 'NETWORK_SETUP_FAILED'
        network = create_resource(uncertain, network_candidate.create)
        uncertain.clear()
        if not getattr(args, 'ryuk_disabled', False):
            if getattr(args, 'check_cleanup', True):
                create_resource(uncertain, Reaper.get_instance)
                uncertain.clear()
            else:
                try:
                    Reaper.get_instance()
                except Exception:
                    pass

        def prepare(image, alias, **kwargs):
            container = DockerContainer(image, labels=labels)
            container_client = container.get_docker_client().client
            verify_daemon(container_client, daemon_id)
            endpoint = {network.name: EndpointConfig(docker_version.__version__, aliases=[alias])}
            container._container = create_resource(uncertain, lambda: container_client.containers.create(
                image, network=network.name, networking_config=endpoint,
                labels=create_labels(image, labels), mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=2000000000, **kwargs))
            uncertain.clear()
            resources.insert(0, container)
            verify_container_image(container.get_wrapped_container(), image)
            return container

        stage = 'CONTAINER_OPERATION_FAILED'
        pg = prepare(pg_image, 'db', environment={'POSTGRES_USER': 'odoo', 'POSTGRES_PASSWORD': password})
        pg.get_wrapped_container().start()
        stage = 'DATABASE_READINESS_FAILED'
        deadline = time.monotonic() + min(args.timeout, 120)
        while time.monotonic() < deadline:
            if pg.get_wrapped_container().exec_run(['pg_isready', '-U', 'odoo']).exit_code == 0:
                break
            time.sleep(1)
        else:
            raise TimeoutError('database readiness')

        stage = 'CONTAINER_OPERATION_FAILED'
        command = ['odoo', '--database=' + db, '--db_host=db', '--db_user=odoo',
                   '--addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons',
                   '--init=' + module.name, '--without-demo=all', '--http-interface=0.0.0.0']
        odoo = prepare(odoo_image, 'odoo', command=command, environment={'PASSWORD': password})
        app = odoo.get_wrapped_container()
        if image_addon_conflicts(app, archive, args.odoo_version):
            result = 'ADDON_ORIGIN_CONFLICT'
            raise ValueError('addon origin conflict')
        if not app.put_archive('/mnt/extra-addons', archive):
            raise RuntimeError('addon upload failed')
        app.start()
        browser = prepare(selenium_image, 'selenium')
        browser.get_wrapped_container().start()
        stage = 'BROWSER_READINESS_FAILED'
        # The Selenium image must provide Python, pytest and selenium for its test container.
        readiness = ("import json,urllib.request; "
                     "urllib.request.urlopen('http://odoo:8069/web/login', timeout=3); "
                     "assert json.load(urllib.request.urlopen('http://selenium:4444/status', timeout=3))['value']['ready']")
        deadline = time.monotonic() + min(args.timeout, 120)
        while time.monotonic() < deadline:
            if browser.get_wrapped_container().exec_run(['python3', '-c', readiness]).exit_code == 0:
                break
            time.sleep(2)
        else:
            raise TimeoutError('Odoo or Selenium readiness')

        phase = 'target'
        stage = 'CONTAINER_OPERATION_FAILED'
        path = '/tmp/' + module.name + '/tests/browser'
        tests = prepare(selenium_image, 'browser-tests', entrypoint=['python3'],
                        command=['-m', 'pytest', '-q', '--import-mode=importlib', '--rootdir=' + path,
                                 '--confcutdir=' + path, path],
                        environment={'ODOO_URL': 'http://odoo:8069',
                                     'ODOO_DATABASE': db,
                                     'SELENIUM_REMOTE_URL': 'http://selenium:4444/wd/hub',
                                     'PYTHONDONTWRITEBYTECODE': '1'})
        test_container = tests.get_wrapped_container()
        if not test_container.put_archive('/tmp', archive):
            raise RuntimeError('test upload failed')
        test_container.start()
        exit_code = test_container.wait(timeout=args.timeout)['StatusCode']
        stage = 'LOG_READ_FAILED'
        log = bounded_log(test_container, capture_partial=capture)
        test_log = log
        stage = 'RESULT_EVALUATION_FAILED'
        if capture and exit_code != 0:
            error_details = error_context(log, 'tests.log')
        if args.trust_addons:
            evidence = {0: 'OBSERVED_SUCCESS_NOT_VERIFIED', 5: 'NO_TESTS_EXECUTED'}.get(exit_code, 'UNKNOWN_ERROR')
            if exit_code == 1 and re.search(r'(?m)^(?:=+\s*)?[^\n]*\b[1-9][0-9]* failed\b[^\n]*\bin [0-9.]+s(?:\s*=+)?$', log):
                evidence = 'TEST_ASSERTION_FAILED'
            elif exit_code == 1 and re.search(r'(?m)^.*No module named pytest$', log):
                diagnostic = 'DEPENDENCY_MISSING'
            if exit_code == 2 and re.search(r'(?m)^_+ ERROR collecting .+ _+$', log):
                diagnostic = 'TEST_COLLECTION_FAILED'
            if evidence in ('TEST_ASSERTION_FAILED', 'NO_TESTS_EXECUTED'):
                result = evidence
        else:
            evidence = 'NOT_VERIFIED'
        if diagnostic != 'DEPENDENCY_MISSING':
            phase = 'target_evaluated'
    except TimeoutError as exc:
        result = 'TIMEOUT'
        diagnostic = stage
        failure_location = runner_location(exc)
        if stage == 'LOG_READ_FAILED':
            read_error = log_read_error(exc, 'tests.log')
            if capture:
                test_log, error_details = partial_log_context(exc, 'tests.log')
    except Exception as exc:
        if result != 'ADDON_ORIGIN_CONFLICT':
            diagnostic = stage
            failure_location = runner_location(exc)
            if stage == 'LOG_READ_FAILED':
                read_error = log_read_error(exc, 'tests.log')
                if capture:
                    test_log, error_details = partial_log_context(exc, 'tests.log')
    finally:
        signal.alarm(0)
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        cleanup_result = cleanup_resources(resources, network, uncertain, network_candidate=network_candidate)
        cleanup = cleanup_result if getattr(args, 'check_cleanup', True) else None
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    summary = {'run_id': run_id, 'result': result, 'cleanup': cleanup, 'phase': phase,
               'provisional_evidence': evidence, 'mode': 'browser', 'module': module.name,
               'odoo_version': args.odoo_version, 'postgres_version': args.postgres_version,
               'trusted_addons': args.trust_addons, 'capture_logs': capture,
               'duration_seconds': round(time.monotonic() - start, 2)}
    if cleanup is not None:
        summary['cleanup'] = cleanup
    summary['diagnostic'] = diagnostic
    if read_error:
        summary['log_read_error'] = read_error
    if failure_location:
        summary['runner_location'] = failure_location
    if error_details:
        summary['error_context'] = error_details
    summary.update(identity)
    if args.report_dir:
        try:
            logs = {'tests.log': test_log} if capture and test_log is not None else None
            write_reports(args.report_dir, summary, logs=logs)
        except OSError:
            summary['report_error'] = True
    published = safe_summary(summary)
    if summary.get('report_error'):
        published['report_error'] = True
    print(json.dumps(published))
    return 1
