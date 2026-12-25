"""Run isolated addon unit tests with the bundled unit-test runner."""
import json
import pathlib
import re
import signal
import time
import uuid

from .archive import addon_archive, dependency_archive
from .image_addons import image_addon_names
from .log_diagnostics import error_context, log_read_error, partial_log_context, runner_location
from .resources import CONTAINER_MEMORY_LIMIT
from .runner import archive_id, bounded_log, cleanup_resources, local_image_id, verify_container_image


def run_unit(args, module, archive, dockerfile, default_dockerfile=False, addon_paths=None,
             dockerfile_source=None):
    unit_dir = module / 'tests' / 'unit'
    if not unit_dir.is_dir():
        print(json.dumps({'status': 'BLOCKED', 'reason': 'UNIT_TESTS_MISSING'}))
        return 2
    if args.dry_run:
        print(json.dumps({'status': 'NOT_RUN'}))
        return 0

    from testcontainers.core.container import DockerContainer, Reaper
    from testcontainers.core.docker_client import create_labels
    from .reporter import safe_summary, write_reports

    repo = pathlib.Path(args.repo).resolve()
    if dockerfile:
        source = pathlib.Path(dockerfile)
    else:
        from .dockerfile_selection import default_dockerfile as select_default
        source, default_dockerfile, dockerfile_source = select_default(
            repo, 'unit', version=args.odoo_version,
        )
    context = (pathlib.Path(args.build_context).resolve() if getattr(args, 'build_context', None)
               else repo if default_dockerfile or not dockerfile else source.parent)
    if dockerfile_source == 'skill':
        skill = source.parents[2] / 'unit'
    else:
        from .dockerfile_selection import skill_root
        skill = skill_root(repo) / 'unit'
    try:
        runner_archive = addon_archive(skill, 'scripts')
    except (OSError, ValueError):
        print(json.dumps({'status': 'BLOCKED', 'reason': 'UNIT_RUNNER_MISSING'}))
        return 2

    run_id = uuid.uuid4().hex
    labels = {'managed-by': 'odoo-testcontainers', 'test-session': run_id}
    result, cleanup, evidence, phase = 'UNKNOWN_ERROR', 'PASS', None, 'provisioning'
    test_log = None
    diagnostic = None
    capture = bool(getattr(args, 'capture_logs', False))
    error_details = read_error = failure_location = None
    coverage_observation = None
    runtime_observation = None
    stage = 'IMAGE_BUILD_FAILED'
    identity = {}
    container = None
    uncertain = []
    start = time.monotonic()

    def interrupted(signum, frame):
        if signum == signal.SIGALRM:
            raise TimeoutError('session deadline')
        raise InterruptedError('session interrupted')

    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM)}
    signal.alarm(args.timeout)
    try:
        container = DockerContainer('placeholder', labels=labels)
        client = container.get_docker_client().client
        build_args = {'ODOO_VERSION': args.odoo_version}
        if getattr(args, 'base_image', None):
            build_args['ODOO_BASE_IMAGE'] = args.base_image
        build_options = {'buildargs': build_args, 'container_limits': {'memory': 512 * 1024 ** 2}}
        if dockerfile_source == 'skill':
            from .dockerfile_selection import skill_build_context
            with skill_build_context(repo, source, context) as (build_root, dockerfile_name):
                built, _ = client.images.build(path=str(build_root), dockerfile=dockerfile_name,
                                               rm=True, **build_options)
        else:
            dockerfile_name = str(source.relative_to(context)) if source.is_relative_to(context) else str(source)
            built, _ = client.images.build(path=str(context), dockerfile=dockerfile_name,
                                           rm=True, **build_options)
        stage = 'IMAGE_RESOLUTION_FAILED'
        image = local_image_id(client, built.id)
        if archive is None:
            image_addons = (image_addon_names(client, image, args.odoo_version, labels)
                            if addon_paths else set())
            stage = 'ADDON_ARCHIVE_FAILED'
            archive = dependency_archive(repo, module.name, addon_paths, image_addons)
        identity['addon_archive_id'] = archive_id(archive)
        identity['odoo_image_id'] = image
        stage = 'CONTAINER_OPERATION_FAILED'
        if not getattr(args, 'ryuk_disabled', False):
            if getattr(args, 'check_cleanup', True):
                Reaper.get_instance()
            else:
                try:
                    Reaper.get_instance()
                except Exception:
                    pass
        expected_python = getattr(args, 'python_version', None) or ('3.7.3' if args.odoo_version == '13' else '')
        runner_args = []
        if getattr(args, 'coverage', False):
            runner_args.append('--coverage')
            if getattr(args, 'coverage_min', None) is not None:
                runner_args.extend(['--coverage-min', str(args.coverage_min)])
        if getattr(args, 'unit_selector', None):
            runner_args.extend(['--selector', args.unit_selector])
        if getattr(args, 'list_tests', False):
            runner_args.append('--list-tests')
        command = [
            '-B', '-c',
            "import importlib.util,runpy,sys; "
            "sys.path.insert(0,'/tmp/scripts'); "
            "sys.path[1:1]=[p for p in sys.argv[4].split(':') if p]; "
            "sys.exit(86) if sys.argv[3] and '.'.join(map(str,sys.version_info[:3])) != sys.argv[3] else None; "
            "sys.exit(86) if int(sys.argv[2]) >= 14 and sys.version_info < (3,8) else None; "
            "sys.exit(87) if importlib.util.find_spec('pytest') is None else None; "
            "sys.exit(88) if '--coverage' in sys.argv[5:] and importlib.util.find_spec('coverage') is None else None; "
            "print('ODOO_UNIT_PYTHON_VERSION=' + '.'.join(map(str,sys.version_info[:3]))); "
            "sys.argv=['run_tests.py']+sys.argv[5:]+['--addon',sys.argv[1]]; "
            "runpy.run_path('/tmp/scripts/run_tests.py',run_name='__main__')",
            '/mnt/extra-addons/' + module.name, args.odoo_version, expected_python,
            getattr(args, 'pythonpath', None) or '',
        ] + runner_args
        uncertain.append('NOT_VERIFIED')
        container._container = client.containers.create(
            image, entrypoint=['python3'], command=command, network_mode='none',
            environment={'PYTHONDONTWRITEBYTECODE': '1'},
            labels=create_labels(image, labels), mem_limit=CONTAINER_MEMORY_LIMIT, nano_cpus=2000000000,
        )
        uncertain.clear()
        wrapped = container.get_wrapped_container()
        verify_container_image(wrapped, image)
        if not wrapped.put_archive('/mnt/extra-addons', archive) or not wrapped.put_archive('/tmp', runner_archive):
            raise RuntimeError('upload failed')
        phase = 'target'
        wrapped.start()
        exit_code = wrapped.wait(timeout=args.timeout)['StatusCode']
        stage = 'LOG_READ_FAILED'
        log = bounded_log(wrapped, capture_partial=capture)
        test_log = log
        if getattr(args, 'list_tests', False):
            selectors = sorted({line.strip() for line in log.splitlines()
                                if '::' in line and '.py::' in line
                                and not line.lstrip().startswith(('=', '<'))})
            if exit_code not in (0, 5):
                print(json.dumps({'status': 'BLOCKED', 'mode': 'unit',
                                  'module': module.name, 'reason': 'TEST_COLLECTION_FAILED'}))
                return 2
            print(json.dumps({'status': 'DISCOVERED', 'mode': 'unit',
                              'module': module.name, 'selectors': selectors}))
            return 0
        stage = 'RESULT_EVALUATION_FAILED'
        if capture and exit_code != 0:
            error_details = error_context(log, 'tests.log')
        if args.trust_addons:
            evidence = {0: 'OBSERVED_SUCCESS_NOT_VERIFIED', 5: 'NO_TESTS_EXECUTED'}.get(exit_code, 'UNKNOWN_ERROR')
            if exit_code == 1 and re.search(r'(?m)^(?:=+\s*)?[^\n]*\b[1-9][0-9]* failed\b[^\n]*\bin [0-9.]+s(?:\s*=+)?$', log):
                evidence = 'TEST_ASSERTION_FAILED'
            elif exit_code == 1 and getattr(args, 'coverage', False) and re.search(r'(?m)^ODOO_UNIT_COVERAGE_BELOW_THRESHOLD$', log):
                evidence = 'COVERAGE_BELOW_THRESHOLD'
            if exit_code == 2 and re.search(r'(?m)^_+ ERROR collecting .+ _+$', log):
                diagnostic = 'TEST_COLLECTION_FAILED'
            if exit_code in (86, 87, 88):
                diagnostic = 'INVALID_RUNTIME' if exit_code == 86 else 'DEPENDENCY_MISSING'
            if evidence in ('TEST_ASSERTION_FAILED', 'NO_TESTS_EXECUTED', 'COVERAGE_BELOW_THRESHOLD'):
                result = evidence
            versions = re.findall(r'(?m)^ODOO_UNIT_PYTHON_VERSION=(\d{1,3}\.\d{1,3}\.\d{1,3})\s*$', log)
            if len(versions) == 1:
                runtime_observation = versions[0]
            if getattr(args, 'coverage', False):
                matches = re.findall(r'(?m)^TOTAL\s+(\d+)\s+(\d+)\s+(\d+(?:\.\d+)?)%\s*$', log)
                if len(matches) == 1:
                    statements, missing, percent = matches[0]
                    statements, missing, percent = int(statements), int(missing), float(percent)
                    if 0 <= missing <= statements <= 1000000000 and 0 <= percent <= 100:
                        coverage_observation = {'observed_coverage_statements': statements,
                                                'observed_coverage_missing': missing,
                                                'observed_coverage_percent': percent}
        else:
            evidence = 'NOT_VERIFIED'
        if diagnostic not in ('INVALID_RUNTIME', 'DEPENDENCY_MISSING'):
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
        result = 'UNKNOWN_ERROR'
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
        cleanup_result = cleanup_resources((container,), None, uncertain)
        cleanup = cleanup_result if getattr(args, 'check_cleanup', True) else None
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    summary = {'run_id': run_id, 'result': result, 'cleanup': cleanup, 'phase': phase,
               'provisional_evidence': evidence, 'mode': 'unit', 'module': module.name,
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
    if coverage_observation:
        summary.update(coverage_observation)
    if runtime_observation:
        summary['observed_python_version'] = runtime_observation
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
