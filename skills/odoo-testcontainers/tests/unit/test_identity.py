import pathlib
import sys
import unittest
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class IdentityTests(unittest.TestCase):
    def test_archive_identity_changes_with_addon_content(self):
        import hashlib
        import tempfile
        from lib.archive import dependency_archive
        from lib.runner import archive_id
        with tempfile.TemporaryDirectory() as directory:
            addon = pathlib.Path(directory) / 'demo'
            addon.mkdir()
            (addon / '__manifest__.py').write_text("{'depends': []}")
            first = dependency_archive(directory, 'demo')
            self.assertEqual(archive_id(first), 'sha256:' + hashlib.sha256(first).hexdigest())
            (addon / '__init__.py').write_text('changed')
            self.assertNotEqual(archive_id(first), archive_id(dependency_archive(directory, 'demo')))

    def test_report_publishes_archive_identity_without_unvalidated_data(self):
        from lib.reporter import safe_summary
        digest = 'sha256:' + 'b' * 64
        self.assertEqual(safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'addon_archive_id': digest})['addon_archive_id'], digest)
        self.assertNotIn('addon_archive_id', safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'addon_archive_id': 'secret'}))

    def test_upgrade_baseline_hash_is_reported_and_validated(self):
        from lib.reporter import safe_summary
        digest = 'sha256:' + 'd' * 64
        summary = safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'baseline_archive_id': digest})
        self.assertEqual(summary['baseline_archive_id'], digest)
        self.assertNotIn('baseline_archive_id', safe_summary({'run_id': 'abc', 'result': 'UNKNOWN_ERROR', 'baseline_archive_id': 'secret'}))

    def test_runtime_identity_pins_both_images_and_archive(self):
        from lib.runner import runtime_identity
        pg_id = 'sha256:' + 'a' * 64
        odoo_id = 'sha256:' + 'c' * 64
        references = []
        def get(reference):
            references.append(reference)
            return SimpleNamespace(id=pg_id if reference == 'postgres:10' else odoo_id)
        client = SimpleNamespace(images=SimpleNamespace(get=get))
        result = runtime_identity(client, 'browser:local', b'archive')
        self.assertEqual(references, ['postgres:10', 'browser:local'])
        self.assertEqual(result['postgres_image_id'], pg_id)
        self.assertEqual(result['odoo_image_id'], odoo_id)
        self.assertEqual(result['addon_archive_id'], 'sha256:' + __import__('hashlib').sha256(b'archive').hexdigest())

    def test_cli_uses_pinned_images_and_uploads_exact_bytes(self):
        import contextlib
        import importlib.util
        import io
        import json
        from unittest.mock import patch
        import docker
        import testcontainers.core.container as tc
        import testcontainers.core.network as tn

        def mock_is_file(path):
            # This fixture exercises the skill default, not a project override.
            return not (path.parent == pathlib.Path('/workspace/tests')
                        and path.name.startswith('Dockerfile.'))

        spec = importlib.util.spec_from_file_location('odoo_testcontainers', ROOT / '__init__.py', submodule_search_locations=[str(ROOT)])
        package = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'odoo_testcontainers': package}):
            from odoo_testcontainers.scripts import run_test
            pg_id, app_id = 'sha256:' + '1' * 64, 'sha256:' + '2' * 64
            archive = b'exact archive bytes'
            created, uploads = [], []
            class Wrapped:
                upload_ok = True
                def exec_run(self, command):
                    return SimpleNamespace(exit_code=0, output=b'installed')
                def put_archive(self, path, data):
                    uploads.append((path, data))
                    return self.upload_ok
                def start(self): pass
                def wait(self, timeout): return {'StatusCode': 0}
            class Container:
                def __init__(self, image, **kw):
                    created.append(('wrapper', image, kw))
                    self._container = None
                    self.image = image
                def with_env(self, *args): return self
                def with_network(self, *args): return self
                def with_network_aliases(self, *args): return self
                def with_command(self, *args): return self
                def start(self):
                    self._container = Wrapped()
                    self._container.attrs = {'Image': self.image}
                def stop(self): pass
                def get_wrapped_container(self): return self._container
                def get_docker_client(self):
                    def create(image, **kw):
                        created.append(('create', image, kw))
                        return Wrapped()
                    return SimpleNamespace(client=SimpleNamespace(containers=SimpleNamespace(create=create)))
            client = SimpleNamespace(images=SimpleNamespace(get=lambda ref: SimpleNamespace(id=pg_id if ref == 'postgres:10' else app_id), build=lambda **kw: (SimpleNamespace(id=app_id), [])), close=lambda: None)
            class Network:
                def __init__(self, **kw):
                    self.name = 'network'
                    self._docker = SimpleNamespace(client=client)
                def create(self): return self
                def remove(self): pass
            client.info = lambda: {'ID': 'daemon-a'}
            def create(image, **kw):
                created.append(('create', image, kw))
                wrapped = Wrapped()
                wrapped.attrs = {'Image': image}
                return wrapped
            client.containers = SimpleNamespace(create=create)
            docker_wrapper = SimpleNamespace(client=client)
            Container.get_docker_client = lambda self: docker_wrapper
            Wrapped.attrs = {'Image': app_id}
            config = {'odoo_version': '13', 'postgres_version': '10', 'addon_paths': [], 'timeout': 30, 'report_dir': None, 'keep_on_failure': False}
            argv = ['run_test', '--repo', '/workspace', '--module', 'demo', '--mode', 'integration']
            with patch.object(pathlib.Path, 'is_file', mock_is_file), patch.object(sys, 'argv', argv), patch('odoo_testcontainers.lib.config.load_config', return_value=config), patch.object(run_test, 'doctor', return_value={'ok': True}), patch.object(run_test, 'discover', return_value=pathlib.Path('/workspace/demo')), patch.object(run_test, 'dependency_archive', return_value=archive), patch.object(docker, 'from_env', return_value=client), patch.object(tc, 'DockerContainer', Container), patch.object(tc.Reaper, 'get_instance'), patch.object(tn, 'Network', Network), patch.object(run_test, 'image_addon_conflicts', return_value=[]), patch.object(run_test, 'bounded_log', return_value=''), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(run_test.main(), 1)
                successful_output = out.getvalue()
                from requests.exceptions import ReadTimeout
                from docker.errors import DockerException
                wrapped_timeout = DockerException('transport')
                wrapped_timeout.__cause__ = ReadTimeout('transport')
                with patch.object(Wrapped, 'wait', side_effect=wrapped_timeout):
                    self.assertEqual(run_test.main(), 1)
                timeout_output = out.getvalue()[len(successful_output):]
                self.assertEqual(json.loads(timeout_output)['result'], 'TIMEOUT')
                try:
                    try:
                        raise ReadTimeout('hidden')
                    except ReadTimeout:
                        raise DockerException('transport') from None
                except DockerException as hidden_timeout:
                    with patch.object(Wrapped, 'wait', side_effect=hidden_timeout):
                        self.assertEqual(run_test.main(), 1)
                hidden_output = out.getvalue()[len(successful_output) + len(timeout_output):]
                self.assertEqual(json.loads(hidden_output)['result'], 'UNKNOWN_ERROR')
                start = len(out.getvalue())
                with patch.object(run_test, 'bounded_log', side_effect=ValueError('truncated log frame')):
                    self.assertEqual(run_test.main(), 1)
                read_failure = json.loads(out.getvalue()[start:])
                self.assertEqual(read_failure['diagnostic'], 'LOG_READ_FAILED')
                self.assertEqual(read_failure['log_read_error']['reason'], 'TRUNCATED_FRAME')
                self.assertEqual(read_failure['runner_location']['file'], 'scripts/run_test.py')

                start = len(out.getvalue())
                config['capture_logs'] = True
                failure_log = ('startup\nERROR failed\nTraceback (most recent call last):\n'
                               '  File "/mnt/extra-addons/demo/models/item.py", line 9, in load\n'
                               '    fail()\nValueError: bad\n')
                with patch.object(Wrapped, 'wait', return_value={'StatusCode': 1}), \
                     patch.object(run_test, 'bounded_log', return_value=failure_log):
                    self.assertEqual(run_test.main(), 1)
                failure_output = json.loads(out.getvalue()[start:])
                self.assertEqual(failure_output['error_context']['log_start_line'], 2)
                self.assertEqual(failure_output['error_context']['source_line'], 9)
                self.assertEqual(len(failure_output['error_context']['lines']), 5)
                del config['capture_logs']
                del created[4:]
                del uploads[1:]
                out.seek(0)
                out.truncate()
                out.write(successful_output)
                Wrapped.upload_ok = False
                self.assertEqual(run_test.main(), 1)
                failed_output = out.getvalue()[len(successful_output):]
            self.assertEqual(json.loads(failed_output)['result'], 'UNKNOWN_ERROR')
            self.assertEqual(json.loads(failed_output)['phase'], 'target')
            self.assertEqual([x[0] for x in created], ['wrapper', 'create', 'wrapper', 'create'] * 2)
            self.assertEqual([x[1] for x in created], [pg_id, pg_id, app_id, app_id] * 2)
            self.assertEqual(created[1][2]['networking_config']['network']['Aliases'], ['db'])
            self.assertEqual(created[1][2]['environment']['POSTGRES_USER'], 'odoo')
            self.assertEqual([item[2]['mem_limit'] for item in created if item[0] == 'create'], ['512m'] * 4)
            self.assertEqual(uploads, [('/mnt/extra-addons', archive)] * 2)
            self.assertEqual(created[-1][2]['network'], 'network')
            self.assertIn('--init=demo', created[-1][2]['command'])
            summary = json.loads(successful_output)
            self.assertEqual(summary['result'], 'UNKNOWN_ERROR')
            self.assertEqual(summary['addon_archive_id'], 'sha256:' + __import__('hashlib').sha256(archive).hexdigest())

            import tempfile
            import hashlib
            with tempfile.TemporaryDirectory() as directory:
                dockerfile = pathlib.Path(directory) / 'Dockerfile.test'
                dockerfile.write_text('FROM odoo:13.0\n')
                build_calls = []
                def build(**kwargs):
                    build_calls.append(kwargs)
                    return SimpleNamespace(id=app_id), []
                client.images.build = build
                argv = ['run_test', '--repo', '/workspace', '--module', 'demo', '--mode', 'integration', '--dockerfile', str(dockerfile)]
                Wrapped.upload_ok = True
                with patch.object(pathlib.Path, 'is_file', mock_is_file), patch.object(sys, 'argv', argv), patch('odoo_testcontainers.lib.config.load_config', return_value=config), patch.object(run_test, 'doctor', return_value={'ok': True}) as doctor, patch.object(run_test, 'discover', return_value=pathlib.Path('/workspace/demo')), patch.object(run_test, 'dependency_archive', return_value=archive), patch.object(tc, 'DockerContainer', Container), patch.object(tc.Reaper, 'get_instance'), patch.object(tn, 'Network', Network), patch.object(run_test, 'image_addon_conflicts', return_value=[]), patch.object(run_test, 'bounded_log', return_value=''), contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(run_test.main(), 1)
                self.assertEqual(build_calls, [{'path': directory, 'dockerfile': 'Dockerfile.test', 'rm': True}])
                self.assertEqual(doctor.call_args.kwargs['dockerfile'], dockerfile)
                self.assertEqual(json.loads(output.getvalue())['odoo_image_id'], app_id)

            for mode in ('integration', 'browser'):
                with self.subTest(default_mode=mode):
                    build_calls = []
                    client.images.build = lambda **kwargs: (build_calls.append(kwargs) or SimpleNamespace(id=app_id), [])
                    argv = ['run_test', '--repo', '/workspace', '--module', 'demo', '--mode', mode]
                    if mode == 'browser':
                        argv += ['--test-tags', '/demo']
                    with patch.object(pathlib.Path, 'is_file', mock_is_file), patch.object(sys, 'argv', argv), patch('odoo_testcontainers.lib.config.load_config', return_value=config), patch.object(run_test, 'doctor', return_value={'ok': True}), patch.object(run_test, 'discover', return_value=pathlib.Path('/workspace/demo')), patch.object(run_test, 'dependency_archive', return_value=archive), patch.object(tc, 'DockerContainer', Container), patch.object(tc.Reaper, 'get_instance'), patch.object(tn, 'Network', Network), patch.object(run_test, 'image_addon_conflicts', return_value=[]), patch.object(run_test, 'bounded_log', return_value=''), contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(run_test.main(), 1)
                    dockerfile_name = 'Dockerfile.browser' if mode == 'browser' else 'Dockerfile'
                    self.assertEqual(build_calls, [{'path': '/workspace', 'dockerfile': f'.agents/skills/odoo-testcontainers/dockerfiles/13/{dockerfile_name}', 'rm': True}])
                    self.assertEqual(json.loads(output.getvalue())['odoo_image_id'], app_id)

            with tempfile.TemporaryDirectory() as directory:
                baseline = pathlib.Path(directory) / 'demo'
                baseline.mkdir()
                baseline_bytes, combined = b'baseline bytes', b'combined bytes'
                for mode in ('browser', 'upgrade'):
                    created.clear()
                    uploads.clear()
                    Wrapped.upload_ok = True
                    argv = ['run_test', '--repo', '/workspace', '--module', 'demo', '--mode', mode]
                    argv += ['--browser-image', 'browser:local', '--test-tags', '/demo'] if mode == 'browser' else ['--baseline-dir', str(baseline)]
                    def discover(repo, name):
                        return baseline if pathlib.Path(repo) == baseline.parent else pathlib.Path('/workspace/demo')
                    def make_archive(repo, name, addon_paths=None, image_addons=None):
                        return baseline_bytes if pathlib.Path(repo) == baseline.parent else archive
                    references = []
                    client.images.get = lambda ref: (references.append(ref) or SimpleNamespace(id=pg_id if ref == 'postgres:10' else app_id))
                    with patch.object(pathlib.Path, 'is_file', mock_is_file), patch.object(sys, 'argv', argv), patch('odoo_testcontainers.lib.config.load_config', return_value=config), patch.object(run_test, 'doctor', return_value={'ok': True}), patch.object(run_test, 'discover', side_effect=discover), patch.object(run_test, 'dependency_archive', side_effect=make_archive), patch.object(run_test, 'upgrade_archive', return_value=combined), patch.object(run_test, 'evaluate', return_value='PASS'), patch.object(tc, 'DockerContainer', Container), patch.object(tc.Reaper, 'get_instance'), patch.object(tn, 'Network', Network), patch.object(run_test, 'image_addon_conflicts', return_value=[]), patch.object(run_test, 'bounded_log', return_value=''), contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(run_test.main(), 1)
                    result = json.loads(out.getvalue())
                    self.assertEqual(references, ['postgres:10', 'browser:local' if mode == 'browser' else 'odoo:13.0'])
                    self.assertEqual(result['addon_archive_id'], 'sha256:' + hashlib.sha256(combined if mode == 'upgrade' else archive).hexdigest())
                    if mode == 'upgrade':
                        self.assertEqual(uploads, [('/mnt/extra-addons', baseline_bytes), ('/mnt/extra-addons', combined)])
                        self.assertEqual(result['baseline_archive_id'], 'sha256:' + hashlib.sha256(baseline_bytes).hexdigest())
                        self.assertIn('--update=demo', created[-1][2]['command'])
                        from lib.reporter import write_reports
                        report = write_reports(directory, result)
                        self.assertEqual(json.loads((report / 'summary.json').read_text())['baseline_archive_id'], result['baseline_archive_id'])
                        self.assertEqual(json.loads((report / 'environment.json').read_text())['addon_archive_id'], result['addon_archive_id'])
                    else:
                        self.assertEqual(uploads, [('/mnt/extra-addons', archive)])
                        self.assertNotIn('--no-http', created[-1][2]['command'])
                        self.assertIn('--test-tags=/demo', created[-1][2]['command'])

    def test_image_conflict_checks_archive_names_and_fails_closed(self):
        import io
        import tarfile
        from docker.errors import NotFound
        from lib.runner import image_addon_conflicts
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w') as tar:
            info = tarfile.TarInfo('demo/__manifest__.py')
            content = b"{'depends': []}"
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        paths = []
        def get_archive(path):
            paths.append(path)
            if path.endswith('/demo.zip'):
                return io.BytesIO(b'image data'), {}
            raise NotFound('missing')
        self.assertEqual(image_addon_conflicts(SimpleNamespace(get_archive=get_archive), output.getvalue()), ['demo'])
        self.assertEqual(paths, ['/usr/lib/python3/dist-packages/odoo/addons/demo', '/usr/lib/python3/dist-packages/odoo/addons/demo.zip'])
        def fail(path):
            raise RuntimeError('daemon unavailable')
        with self.assertRaises(RuntimeError):
            image_addon_conflicts(SimpleNamespace(get_archive=fail), output.getvalue())

    def test_cli_identity_failures_cleanup(self):
        import contextlib
        import importlib.util
        import io
        import json
        from unittest.mock import Mock, patch
        import testcontainers.core.container as tc
        import testcontainers.core.network as tn

        spec = importlib.util.spec_from_file_location('odoo_testcontainers', ROOT / '__init__.py', submodule_search_locations=[str(ROOT)])
        package = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'odoo_testcontainers': package}):
            from odoo_testcontainers.scripts import run_test
            pg_id, app_id = 'sha256:' + '1' * 64, 'sha256:' + '2' * 64
            config = {'odoo_version': '13', 'postgres_version': '10', 'addon_paths': [], 'timeout': 30, 'report_dir': None, 'keep_on_failure': False}
            for failure in ('resolution', 'daemon', 'reaper', 'missing_image', 'image', 'odoo_daemon'):
                with self.subTest(failure=failure):
                    client = Mock()
                    client.info.return_value = {'ID': 'daemon-a'}
                    client.images.build.return_value = (SimpleNamespace(id=app_id), [])
                    client.images.get.side_effect = (RuntimeError('resolution failed') if failure == 'resolution' else lambda ref: SimpleNamespace(id=pg_id if ref == 'postgres:10' else app_id))
                    network = Mock()
                    network._docker = SimpleNamespace(client=client)
                    network.create.return_value = network
                    network.name = 'network'
                    pg = Mock()
                    pg._container = None
                    pg.with_env.return_value = pg
                    pg.with_network.return_value = pg
                    pg.with_network_aliases.return_value = pg
                    pg.get_docker_client.return_value.client.info.return_value = {'ID': 'daemon-b' if failure == 'daemon' else 'daemon-a'}
                    pg_client = pg.get_docker_client.return_value.client
                    pg_container = Mock()
                    pg_container.attrs = {'Image': pg_id if failure == 'odoo_daemon' else 'sha256:' + '3' * 64}
                    pg_container.exec_run.return_value = SimpleNamespace(exit_code=0)
                    pg_client.containers.create.return_value = pg_container
                    if failure == 'missing_image':
                        from docker.errors import ImageNotFound
                        pg_client.containers.create.side_effect = ImageNotFound('missing')
                    pg.get_wrapped_container.side_effect = lambda: pg._container
                    app = Mock()
                    app._container = None
                    app.with_env.return_value = app
                    app.with_network.return_value = app
                    app.with_command.return_value = app
                    app.get_docker_client.return_value.client.info.return_value = {'ID': 'daemon-b'}
                    argv = ['run_test', '--repo', '/workspace', '--module', 'demo', '--mode', 'integration']
                    with patch.object(pathlib.Path, 'is_file', return_value=True), patch.object(sys, 'argv', argv), patch('odoo_testcontainers.lib.config.load_config', return_value=config), patch.object(run_test, 'doctor', return_value={'ok': True}), patch.object(run_test, 'discover', return_value=pathlib.Path('/workspace/demo')), patch.object(run_test, 'dependency_archive', return_value=b'archive'), patch.object(tc, 'DockerContainer', side_effect=[pg, app]) as containers, patch.object(tc.Reaper, 'get_instance', side_effect=RuntimeError('reaper failed') if failure == 'reaper' else None), patch.object(tn, 'Network', return_value=network), contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(run_test.main(), 1)
                    result = json.loads(out.getvalue())
                    self.assertEqual(result['result'], 'UNKNOWN_ERROR')
                    self.assertEqual(result['diagnostic'], 'IMAGE_RESOLUTION_FAILED' if failure == 'resolution' else 'CONTAINER_OPERATION_FAILED')
                    self.assertEqual(result['cleanup'], 'NOT_VERIFIED' if failure in ('missing_image', 'reaper') else 'PASS')
                    client.close.assert_called_once()
                    if failure == 'resolution':
                        network.create.assert_not_called()
                        network.remove.assert_not_called()
                        containers.assert_not_called()
                    else:
                        network.remove.assert_called_once()
                        if failure in ('daemon', 'reaper'):
                            pg.start.assert_not_called()
                            pg_client.containers.create.assert_not_called()
                            pg.stop.assert_called_once()
                        else:
                            pg.start.assert_not_called()
                            pg_client.containers.create.assert_called_once()
                            pg_client.images.pull.assert_not_called()
                            if failure in ('image', 'missing_image'):
                                pg_container.start.assert_not_called()
                            else:
                                pg_container.start.assert_called_once()
                            pg.stop.assert_called_once()
                        if failure == 'odoo_daemon':
                            app.stop.assert_called_once()
                            app.get_docker_client.return_value.client.containers.create.assert_not_called()
                        self.assertEqual(containers.call_count, 2 if failure == 'odoo_daemon' else 1)

    def test_daemon_and_created_image_fail_closed(self):
        from lib.runner import verify_daemon, verify_container_image
        client = SimpleNamespace(info=lambda: {'ID': 'daemon-a'})
        verify_daemon(client, 'daemon-a')
        for info in ({}, {'ID': 'daemon-b'}, {'ID': ''}):
            with self.assertRaises(ValueError):
                verify_daemon(SimpleNamespace(info=lambda: info), 'daemon-a')
        image = 'sha256:' + 'a' * 64
        verify_container_image(SimpleNamespace(attrs={'Image': image}), image)
        for attrs in ({}, {'Image': 'sha256:' + 'b' * 64}):
            with self.assertRaises(ValueError):
                verify_container_image(SimpleNamespace(attrs=attrs), image)

    def test_image_identity_requires_valid_local_content_id(self):
        from lib.runner import local_image_id
        digest = 'sha256:' + 'a' * 64
        client = SimpleNamespace(images=SimpleNamespace(get=lambda ref: SimpleNamespace(id=digest)))
        self.assertEqual(local_image_id(client, 'odoo:13.0'), digest)
        client.images.get = lambda ref: SimpleNamespace(id='odoo:13.0')
        with self.assertRaises(ValueError):
            local_image_id(client, 'odoo:13.0')
