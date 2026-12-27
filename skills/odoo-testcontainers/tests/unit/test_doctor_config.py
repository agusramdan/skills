import importlib.util
import pathlib
import shutil
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('tc_doctor', ROOT / 'scripts/doctor.py')
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)


class DoctorConfigTests(unittest.TestCase):
    def test_invalid_repository_configuration_fails_doctor(self):
        with tempfile.TemporaryDirectory() as repo:
            (pathlib.Path(repo) / '.odoo-testcontainers.yaml').write_text('testing:\n  timeout_seconds: true\n')
            result = doctor.doctor(repo, '13')
        self.assertFalse(result['checks']['configuration'])
        self.assertFalse(result['ok'])

    def test_runner_doctor_uses_effective_overrides_and_explicit_config(self):
        import json
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as repo:
            root = pathlib.Path(repo)
            addon = root / 'demo'
            addon.mkdir()
            (addon / '__manifest__.py').write_text("{'depends': []}")
            (root / '.odoo-testcontainers.yaml').write_text('testing:\n  timeout_seconds: true\n')
            config = root / 'custom.yaml'
            config.write_text('testing:\n  timeout_seconds: 20\n')
            for extra in (['--config', str(config)], ['--timeout', '20']):
                cmd = [sys.executable, str(ROOT / 'scripts/run_test.py'), '--repo', repo, '--module', 'demo', '--mode', 'install', '--dry-run'] + extra
                result = subprocess.run(cmd, capture_output=True, text=True)
                output = json.loads(result.stdout)
                self.assertNotEqual(output.get('doctor', {}).get('checks', {}).get('configuration'), False, output)
                self.assertNotEqual(output.get('reason'), 'INVALID_CONFIGURATION', output)

    def test_memory_failure_is_mandatory(self):
        with tempfile.TemporaryDirectory() as repo, patch.object(doctor, 'available_memory', return_value=0):
            result = doctor.doctor(repo, '13')
        self.assertFalse(result['checks']['memory'])
        self.assertFalse(result['ok'])


class DoctorModeTests(unittest.TestCase):
    def setUp(self):
        import docker
        from unittest.mock import Mock
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = pathlib.Path(self.temp.name)
        skill = self.repo / '.agents' / 'skills' / 'odoo-testcontainers'
        dockerfiles = skill / 'dockerfiles' / '13'
        dockerfiles.mkdir(parents=True)
        for name in ('Dockerfile', 'Dockerfile.browser'):
            (dockerfiles / name).write_text('FROM example\n')
        (self.repo / 'requirements.txt').write_text('')
        unit = self.repo / '.agents' / 'skills' / 'odoo-testcontainers' / 'unit'
        (unit / 'scripts').mkdir(parents=True)
        (unit / 'examples').mkdir()
        for path in ('scripts/run_tests.py', 'scripts/isolation.py', 'scripts/mock_odoo.py', 'examples/requirements.txt'):
            (unit / path).write_text('')
        self.client = Mock()
        self.client.ping.return_value = True
        self.client.api.base_url = 'tcp://remote:2375'
        self.client.info.return_value = {'DockerRootDir': '/nonexistent'}
        self.docker_patch = patch.object(docker, 'from_env', return_value=self.client)
        self.docker_patch.start()
        self.addCleanup(self.docker_patch.stop)

    def test_mode_specific_default_images_and_inputs(self):
        expectations = {'unit': [], 'install': ['postgres:10', 'odoo:13.0'],
                        'upgrade': ['postgres:10', 'odoo:13.0'],
                        'integration': ['postgres:10'], 'browser': ['postgres:10']}
        for mode, expected in expectations.items():
            with self.subTest(mode=mode):
                self.client.images.get.reset_mock()
                result = doctor.doctor(self.repo, '13', mode=mode)
                self.assertTrue(result['checks']['images'])
                self.assertTrue(result['checks']['build_inputs'])
                self.assertEqual(result['details']['images']['required'], expected)
                self.assertEqual([call.args[0] for call in self.client.images.get.call_args_list], expected)
                self.assertEqual(result['details']['docker_storage']['status'], 'unknown')
                if mode in ('unit', 'integration', 'browser'):
                    self.assertEqual(result['details']['build']['status'], 'not_built')

    def test_optional_test_requirements_are_checked_when_present(self):
        optional = self.repo / 'test-requirements.txt'
        result = doctor.doctor(self.repo, '13', mode='integration')
        self.assertTrue(result['checks']['build_inputs'])
        self.assertNotIn(str(optional), result['details']['build']['missing_inputs'])
        optional.write_text('test-package\n')
        result = doctor.doctor(self.repo, '13', mode='integration')
        self.assertTrue(result['checks']['build_inputs'])
        self.assertNotIn(str(optional), result['details']['build']['missing_inputs'])
        original_is_file = pathlib.Path.is_file

        def optional_file_is_missing(path):
            if path == optional:
                return False
            return original_is_file(path)

        with patch.object(pathlib.Path, 'is_file', optional_file_is_missing):
            result = doctor.doctor(self.repo, '13', mode='integration')
        self.assertFalse(result['checks']['build_inputs'])
        self.assertIn(str(optional), result['details']['build']['missing_inputs'])

    def test_ambiguous_configured_dependency_blocks_doctor(self):
        target = self.repo / 'demo'
        target.mkdir()
        (target / '__manifest__.py').write_text("{'depends': ['shared']}")
        (self.repo / 'shared').mkdir()
        (self.repo / 'shared' / '__manifest__.py').write_text("{'depends': []}")
        extra = self.repo.parent / f'{self.repo.name}-enterprise-addons'
        self.addCleanup(lambda: shutil.rmtree(extra, ignore_errors=True))
        extra.mkdir()
        (extra / 'shared').mkdir()
        (extra / 'shared' / '__manifest__.py').write_text("{'depends': []}")
        (self.repo / '.odoo-testcontainers.yaml').write_text(
            f'odoo:\n  addons_paths:\n    - ../{extra.name}\n'
        )

        result = doctor.doctor(self.repo, '13', 'demo', mode='integration')
        self.assertFalse(result['checks']['addon_sources'])
        self.assertEqual(result['details']['addon_sources']['status'], 'invalid_or_ambiguous')
        self.assertIn('addon_sources', result['details']['suggested_actions'])

    def test_legacy_mode_dockerfile_is_not_selected_automatically(self):
        (self.repo / 'tests').mkdir()
        project_dockerfile = self.repo / 'tests' / 'Dockerfile.integration'
        project_dockerfile.write_text('FROM project\n')
        result = doctor.doctor(self.repo, '13', mode='integration')
        from odoo_testcontainers.lib.dockerfile_selection import default_dockerfile
        self.assertEqual(default_dockerfile(self.repo, 'integration', version='13')[0],
                         self.repo / '.agents' / 'skills' / 'odoo-testcontainers' / 'dockerfiles' / '13' / 'Dockerfile')
        self.assertTrue(result['checks']['build_inputs'])
        self.assertEqual(result['details']['build']['missing_inputs'], [])
        self.assertEqual(result['details']['images']['required'], ['postgres:10'])

    def test_unit_custom_context_checks_its_build_inputs(self):
        context = self.repo / 'context'
        unit = context / '.agents' / 'skills' / 'odoo-testcontainers' / 'unit'
        (unit / 'examples').mkdir(parents=True)
        (unit / 'scripts').mkdir()
        (unit / 'examples' / 'requirements.txt').write_text('')
        for name in ('run_tests.py', 'isolation.py', 'mock_odoo.py'):
            (unit / 'scripts' / name).write_text('')
        (context / 'requirements.txt').write_text('')
        skill = self.repo / '.agents' / 'skills' / 'odoo-testcontainers'
        version_dir = skill / 'dockerfiles' / '16'
        version_dir.mkdir(parents=True, exist_ok=True)
        (version_dir / 'Dockerfile').write_text('FROM example\n')
        result = doctor.doctor(self.repo, '16', mode='unit', build_context=context)
        self.assertTrue(result['checks']['build_inputs'])
        self.assertTrue(result['checks']['build_context'])
        (unit / 'examples' / 'requirements.txt').unlink()
        result = doctor.doctor(self.repo, '16', mode='unit', build_context=context)
        self.assertFalse(result['checks']['build_inputs'])

    def test_repository_install_and_upgrade_dockerfiles_are_detected(self):
        (self.repo / 'tests').mkdir()
        for mode in ('install', 'upgrade'):
            with self.subTest(mode=mode):
                (self.repo / 'tests' / ('Dockerfile.' + mode)).write_text('FROM project\n')
                result = doctor.doctor(self.repo, '13', mode=mode)
                self.assertTrue(result['checks']['build_inputs'])
                self.assertNotIn('odoo:13.0', result['details']['images']['required'])

    def test_custom_images_selenium_and_missing_build_inputs(self):
        self.client.images.get.side_effect = lambda image: (_ for _ in ()).throw(RuntimeError('missing')) if image == 'selenium:missing' else object()
        result = doctor.doctor(self.repo, '13', mode='browser', odoo_image='odoo:custom', selenium_image='selenium:missing')
        self.assertEqual(result['details']['images']['required'], ['postgres:10', 'odoo:custom', 'selenium:missing'])
        self.assertEqual(result['details']['images']['missing_or_unavailable'], ['selenium:missing'])
        self.assertFalse(result['ok'])
        self.assertIn('images', result['details']['suggested_actions'])
        result = doctor.doctor(self.repo, '13', mode='integration', dockerfile=self.repo / 'missing.Dockerfile')
        self.assertFalse(result['checks']['build_inputs'])
        self.assertIn(str(self.repo / 'missing.Dockerfile'), result['details']['build']['missing_inputs'])

    def test_selenium_dockerfile_uses_shared_unit_integration_default(self):
        selenium = self.repo / 'Dockerfile.selenium'
        selenium.write_text('FROM selenium\n')
        result = doctor.doctor(self.repo, '13', mode='browser', selenium_dockerfile=selenium)
        self.assertTrue(result['checks']['build_inputs'])
        self.assertEqual(result['details']['images']['required'], ['postgres:10'])
        self.assertEqual(result['details']['build']['context_contents'], 'not_verified')

    def test_cgroup_v2_uses_most_restrictive_ancestor(self):
        values = {
            '/proc/self/cgroup': '0::/team/task\n',
            '/sys/fs/cgroup/team/task/memory.max': '4096',
            '/sys/fs/cgroup/team/task/memory.current': '1024',
            '/sys/fs/cgroup/team/memory.max': '8192',
            '/sys/fs/cgroup/team/memory.current': '7168',
            '/sys/fs/cgroup/memory.max': 'max',
        }
        def read_text(path, *args, **kwargs):
            try:
                return values[str(path)]
            except KeyError as exc:
                raise OSError('not available') from exc
        with patch.object(pathlib.Path, 'read_text', read_text):
            self.assertEqual(doctor.cgroup_available_memory(), 1024)
            del values['/sys/fs/cgroup/team/memory.max']
            self.assertEqual(doctor.cgroup_available_memory(), 3072)

    def test_unreadable_cgroup_is_unknown(self):
        with patch.object(pathlib.Path, 'read_text', side_effect=OSError('unavailable')):
            self.assertIsNone(doctor.cgroup_available_memory())

    def test_unavailable_docker_and_cgroup_limit(self):
        self.client.ping.side_effect = RuntimeError('unavailable')
        with patch.object(doctor, 'cgroup_available_memory', return_value=512 * 1024 ** 2), patch.object(doctor, 'available_memory', return_value=4 * 1024 ** 3):
            result = doctor.doctor(self.repo, '13', mode='integration')
        self.assertFalse(result['checks']['memory'])
        self.assertFalse(result['checks']['docker'])
        self.assertEqual(result['details']['images']['status'], 'not_checked')
        self.assertEqual(result['details']['images']['required'], ['postgres:10'])
        self.client.close.assert_called()

    def test_runner_reports_doctor_details_and_selected_images(self):
        import contextlib
        import io
        import json
        import sys
        from odoo_testcontainers.scripts import run_test
        validation = {'ok': False, 'checks': {'images': False},
                      'details': {'images': {'missing_or_unavailable': ['selenium:missing']}}}
        config = {'odoo_version': '13', 'postgres_version': '10', 'timeout': 30,
                  'report_dir': str(self.repo / '.test-results'), 'keep_on_failure': False}
        argv = ['run_test', '--repo', str(self.repo), '--module', 'demo', '--mode', 'browser',
                '--odoo-image', 'odoo:custom', '--selenium-image', 'selenium:missing']
        with patch.object(sys, 'argv', argv), patch('odoo_testcontainers.lib.config.load_config', return_value=config), \
             patch.object(run_test, 'doctor', return_value=validation) as preflight, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(run_test.main(), 2)
        self.assertEqual(json.loads(output.getvalue())['doctor'], validation)
        self.assertEqual(preflight.call_args.kwargs['mode'], 'browser')
        self.assertEqual(preflight.call_args.kwargs['odoo_image'], 'odoo:custom')
        self.assertEqual(preflight.call_args.kwargs['selenium_image'], 'selenium:missing')

    def test_direct_and_runner_checks_match_for_same_mode(self):
        import contextlib
        import io
        import json
        import sys
        from odoo_testcontainers.scripts import run_test
        addon = self.repo / 'demo'
        addon.mkdir()
        (addon / '__manifest__.py').write_text("{'depends': []}")
        self.client.images.get.side_effect = RuntimeError('missing image')
        direct = doctor.doctor(self.repo, '13', 'demo', mode='integration')
        argv = ['run_test', '--repo', str(self.repo), '--module', 'demo', '--mode', 'integration']
        with patch.object(sys, 'argv', argv), patch.object(run_test, 'doctor', side_effect=doctor.doctor), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(run_test.main(), 2)
        self.assertEqual(json.loads(output.getvalue())['doctor']['checks'], direct['checks'])
        self.assertEqual(json.loads(output.getvalue())['doctor']['details']['images'],
                         direct['details']['images'])

    def test_doctor_cli_report_dir_override_and_validation(self):
        import contextlib
        import io
        import json
        import sys
        custom = '.runtime/test-results/custom'
        argv = ['doctor', '--repo', str(self.repo), '--mode', 'unit', '--report-dir', custom]
        with patch.object(sys, 'argv', argv), patch.object(doctor, 'available_memory', return_value=2 * 1024 ** 3), \
             patch.object(doctor, 'cgroup_available_memory', return_value=2 * 1024 ** 3), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(doctor.main(), 0)
        self.assertEqual(json.loads(output.getvalue())['details']['reports'],
                         {'directory': str(self.repo / custom), 'status': 'validated_not_written'})
        self.assertFalse((self.repo / '.runtime').exists())
        argv[-1] = '../outside'
        with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(doctor.main(), 2)
        self.assertFalse(json.loads(output.getvalue())['checks']['configuration'])
