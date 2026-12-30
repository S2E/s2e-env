"""
Copyright (c) 2026 Vitaly Chipounov

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


import os
import subprocess
import sys
import tarfile
import tempfile
from unittest import TestCase
from unittest.mock import patch

import sh

from s2e_env import CONSTANTS
from s2e_env.command import CommandError
from s2e_env.commands import build, export_project, image_build, init, run, testsuite
from s2e_env.commands.code_coverage import lcov


class InstallDependenciesTestCase(TestCase):
    @patch('s2e_env.commands.init.is_macos', new=lambda: True)
    @patch('s2e_env.commands.init.shutil.which', return_value='/opt/homebrew/bin/brew')
    @patch('s2e_env.commands.init.setup_podman_machine')
    @patch('s2e_env.commands.init.sh.Command')
    def test_macos_uses_homebrew(self, command, setup_podman_machine, _which):
        init.install_dependencies()

        command.assert_called_once_with('brew')
        args, _ = command.return_value.call_args
        self.assertEqual(args, ('install', *CONSTANTS['macos_dependencies']))
        self.assertNotIn('podman', args)
        setup_podman_machine.assert_called_once()

    @patch('s2e_env.commands.init.is_macos', new=lambda: True)
    @patch('s2e_env.commands.init.shutil.which', return_value=None)
    @patch('s2e_env.commands.init.sh.Command')
    def test_macos_without_homebrew(self, command, _which):
        with self.assertLogs('init', level='WARNING') as logs:
            init.install_dependencies()

        command.assert_not_called()
        self.assertIn('Homebrew not found', logs.output[0])

    @patch('s2e_env.commands.init.is_macos', new=lambda: False)
    @patch('s2e_env.commands.init._compute_dependencies', return_value=[])
    @patch('s2e_env.commands.init._install_macos_dependencies')
    def test_linux_does_not_use_homebrew(self, install, compute):
        init.install_dependencies()

        install.assert_not_called()
        compute.assert_called_once()


class BuildToolsTestCase(TestCase):
    def _podman_calls(self, macos):
        cmd = build.Command()
        with patch('s2e_env.commands.build.is_macos', new=lambda: macos), \
             patch('s2e_env.commands.build.check_podman'), \
             patch('s2e_env.commands.build.logger'), \
             patch('s2e_env.commands.build.os.path.isfile', return_value=True), \
             patch('s2e_env.commands.build.get_podman') as get_podman, \
             patch.object(build.Command, 'env_path', side_effect=lambda *p: '/'.join(('/env',) + p)), \
             patch.object(build.Command, 'install_path', return_value='/env/install'):
            cmd._build_tools('/env/build')
            return [c.args for c in get_podman.return_value.call_args_list]

    def test_macos_runs_x86_containers(self):
        for args in self._podman_calls(True):
            self.assertEqual(args[1:3], ('--platform', 'linux/amd64'))

    def test_linux_uses_native_containers(self):
        calls = self._podman_calls(False)
        self.assertEqual([args[0] for args in calls], ['build', 'run'])
        for args in calls:
            self.assertNotIn('--platform', args)


class BuildTestsuiteTestCase(TestCase):
    def _build_test(self, macos, build_options=None, podman_error=None):
        with patch('s2e_env.commands.testsuite.is_macos', new=lambda: macos), \
             patch('s2e_env.commands.testsuite.get_podman') as get_podman, \
             patch('s2e_env.commands.testsuite.sh.Command') as command:
            get_podman.return_value.side_effect = podman_error
            testsuite._build_test({}, '/env', '/env/s2e', '/env/s2e/testsuite/t',
                                  {'build-options': build_options or {}})
        return get_podman, command

    def test_macos_uses_container(self):
        get_podman, command = self._build_test(True)

        command.assert_not_called()
        args = get_podman.return_value.call_args.args
        self.assertEqual(args[0], 'run')
        self.assertIn('CFLAGS=-I/env/s2e/guest/common/include', args)
        self.assertEqual(args[-5:], ('s2e-build-env-tools', 'make', '-C', '/env/s2e/testsuite/t', 'all'))

    def test_macos_without_container_image(self):
        error = sh.ErrorReturnCode_1('podman', b'', b'')
        with self.assertRaisesRegex(CommandError, 's2e build'):
            self._build_test(True, podman_error=error)

    def test_no_container(self):
        for args in ((False,), (True, {'windows-build-server': True})):
            get_podman, command = self._build_test(*args)
            get_podman.assert_not_called()
            command.assert_called_once_with('make')


class RunTestCase(TestCase):
    def test_preexec(self):
        """The hook that runs before S2E starts must work on the current OS."""
        # pylint: disable=subprocess-popen-preexec-fn
        ret = subprocess.run([sys.executable, '-c', ''], preexec_fn=run._s2e_preexec, check=False)
        self.assertEqual(ret.returncode, 0)


class ImageBuildTestCase(TestCase):
    @patch('s2e_env.commands.image_build.is_macos', new=lambda: True)
    @patch('s2e_env.commands.image_build.os.path.exists', return_value=True)
    @patch('s2e_env.commands.image_build.translate_image_name', return_value={'debian'})
    @patch('s2e_env.commands.image_build.get_all_images', return_value=({'debian'}, {}, {}))
    @patch('s2e_env.commands.image_build.get_app_templates', return_value={})
    @patch('s2e_env.commands.image_build.get_image_templates', return_value={})
    def test_macos_cannot_build_images(self, *_):
        cmd = image_build.Command()
        options = {'gui': False, 'no_kvm': False, 'cores': 1, 'clean': False, 'name': ['debian'],
                   'download': False, 'archive': False, 'iso_dir': None, 'ftp_port': 1}
        with patch.object(image_build.Command, 'image_path', return_value='/env/images'), \
             patch.object(image_build.Command, 'source_path', return_value='/env/source'), \
             patch.object(image_build.Command, '_invoke_make') as make:
            with self.assertRaisesRegex(CommandError, 'not supported on macOS'):
                cmd.handle(**options)
            make.assert_not_called()


class LcovTestCase(TestCase):
    @patch('s2e_env.commands.code_coverage.lcov.sh.Command', side_effect=sh.CommandNotFound('genhtml'))
    def test_missing_genhtml(self, _):
        with self.assertRaisesRegex(CommandError, 'lcov'):
            lcov._gen_html('in.info', 'out')


class ExportProjectTestCase(TestCase):
    def test_archive_has_no_extra_entries(self):
        """tar on macOS must not add "._*" entries for extended attributes."""
        with tempfile.TemporaryDirectory() as directory:
            os.mkdir(os.path.join(directory, 'project'))
            path = os.path.join(directory, 'project', 'file')
            with open(path, 'w', encoding='utf-8') as fp:
                fp.write('data')
            if sys.platform == 'darwin':
                subprocess.run(['xattr', '-w', 'user.test', 'value', path], check=True)

            archive = os.path.join(directory, 'project.tar.xz')
            cmd = export_project.Command()
            cmd._project_name = 'project'
            cmd._create_archive(archive, directory)

            with tarfile.open(archive) as tar:
                self.assertEqual(sorted(tar.getnames()), ['project', 'project/file'])
