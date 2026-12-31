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
import shutil
import subprocess
import tempfile
from unittest import TestCase

from s2e_env.commands import export_project, import_project
from s2e_env.utils.templates import render_template


def _write_program(path, contents):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fp:
        fp.write(f'#!/bin/bash\n{contents}\n')
    os.chmod(path, 0o755)


class LaunchScriptTestCase(TestCase):
    """
    Runs the generated launch-s2e.sh with programs that print what they get. The
    script itself is the same on all platforms, only the output of uname differs.
    """

    def setUp(self):
        self._dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._dir)

        self._script = os.path.join(self._dir, 'launch-s2e.sh')
        self._render()

        _write_program(os.path.join(self._dir, 'build', 'qemu-debug', 'qemu-system-x86_64'), '')
        _write_program(os.path.join(self._dir, 'bin', 'gdb'), 'echo "gdb $*"; cat gdb.ini')
        _write_program(os.path.join(self._dir, 'bin', 'lldb'), 'echo "lldb $*"; cat lldb.ini')

        # Prints the command that runs QEMU instead of preloading a library that does not exist
        _write_program(os.path.join(self._dir, 'bin', 'env'), 'echo "env $*"')
        self._libs2e = os.path.join(self._dir, 'install', 'share', 'libs2e', 'libs2e-x86_64-s2e.so')

    def _render(self, **kwargs):
        context = {
            'creation_time': 'now', 'env_dir': self._dir, 'rel_image_path': None, 'qemu_arch': 'x86_64',
            'qemu_memory': '1M', 'qemu_snapshot': 'ready', 'qemu_extra_flags': '-net none', 'qemu_bios': '',
            'single_path': False
        }
        context.update(kwargs)
        render_template(context, 'launch-s2e.sh', self._script, executable=True)

    def _launch(self, system, *args):
        _write_program(os.path.join(self._dir, 'bin', 'uname'), f'echo {system}')
        env = dict(os.environ, PATH=f'{self._dir}/bin:{os.environ["PATH"]}')
        return subprocess.run([self._script, *args], cwd=self._dir, env=env, text=True, check=False,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def test_linux(self):
        ret = self._launch('Linux', '-extra')
        self.assertEqual(ret.returncode, 0, ret.stdout)
        self.assertIn(f'env LD_PRELOAD={self._libs2e} {self._dir}/install/bin/qemu-system-x86_64', ret.stdout)
        self.assertIn('-loadvm ready -extra', ret.stdout)

    def test_macos(self):
        ret = self._launch('Darwin', '-extra')
        self.assertEqual(ret.returncode, 0, ret.stdout)
        self.assertIn(f'env DYLD_INSERT_LIBRARIES={self._libs2e} {self._dir}/install/bin/qemu-system-x86_64',
                      ret.stdout)
        self.assertIn('-loadvm ready -extra', ret.stdout)

    def test_linux_debugger(self):
        ret = self._launch('Linux', 'debug', '-extra')
        self.assertRegex(ret.stdout, r'gdb --init-command=gdb.ini --args \S+/qemu-debug/qemu-system-x86_64 .* -extra')
        self.assertRegex(ret.stdout, r'set environment LD_PRELOAD=\S+/libs2e-debug/x86_64-s2e-softmmu/libs2e.so')

    def test_macos_debugger(self):
        ret = self._launch('Darwin', 'debug', '-extra')
        self.assertRegex(ret.stdout, r'lldb --source lldb.ini -- \S+/qemu-debug/qemu-system-x86_64-unsigned .* -extra')
        self.assertRegex(ret.stdout, r'"DYLD_INSERT_LIBRARIES=\S+/libs2e-debug/x86_64-s2e-softmmu/libs2e.so"')

    def test_image(self):
        self._render(rel_image_path='images/test/image.raw.s2e')
        ret = self._launch('Linux')
        self.assertEqual(ret.returncode, 1)
        self.assertIn('do not exist', ret.stdout)

        # Prints the name of the requested key
        _write_program(os.path.join(self._dir, 'bin', 'jq'), 'echo "${2#.}"')
        for name in ('image.raw.s2e', 'image.json'):
            _write_program(os.path.join(self._dir, 'images', 'test', name), '')
        ret = self._launch('Linux')
        self.assertEqual(ret.returncode, 0, ret.stdout)
        self.assertIn(f'-m memory qemu_extra_flags -drive file={self._dir}/images/test/image.raw.s2e,'
                      'format=s2e,cache=writeback -loadvm snapshot', ret.stdout)

    def test_bios(self):
        self._render(qemu_snapshot='', qemu_bios='/path/to/bios.bin')
        ret = self._launch('Linux')
        self.assertIn('-net none -bios /path/to/bios.bin -chardev', ret.stdout)
        self.assertNotIn('-loadvm', ret.stdout)

    def test_unsupported_platform(self):
        ret = self._launch('Other')
        self.assertEqual(ret.returncode, 1)
        self.assertIn('Unsupported platform: Other', ret.stdout)


class ArchivePermissionsTestCase(TestCase):
    def _test_archive(self, extension):
        with tempfile.TemporaryDirectory() as directory:
            _write_program(os.path.join(directory, 'src', 'project', 'launch-s2e.sh'), '')
            with open(os.path.join(directory, 'src', 'project', 'data'), 'w', encoding='utf-8') as fp:
                fp.write('data')

            archive = os.path.join(directory, f'project.{extension}')
            export_cmd = export_project.Command()
            export_cmd._project_name = 'project'
            export_cmd._create_archive(archive, os.path.join(directory, 'src'))

            import_cmd = import_project.Command()
            import_cmd.projects_path = lambda *p: os.path.join(directory, 'dst', *p)
            os.mkdir(os.path.join(directory, 'dst'))
            path = import_cmd._decompress_archive(archive, None, False)

            self.assertTrue(os.access(os.path.join(path, 'launch-s2e.sh'), os.X_OK))
            self.assertFalse(os.access(os.path.join(path, 'data'), os.X_OK))

    def test_zip(self):
        self._test_archive('zip')

    def test_tar(self):
        self._test_archive('tar.xz')
