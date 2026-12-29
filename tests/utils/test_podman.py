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


import copy
import json
import os
import subprocess
from unittest import TestCase
from unittest.mock import patch

from s2e_env.command import CommandError
from s2e_env.utils import podman


# Default rootless setup: the calling user plus 65536 subordinate IDs
ID_MAP = [
    {'container_id': 0, 'host_id': 1000, 'size': 1},
    {'container_id': 1, 'host_id': 100000, 'size': 65536},
]

PODMAN_INFO = {
    'host': {
        'security': {'rootless': True},
        'idMappings': {'uidmap': ID_MAP, 'gidmap': ID_MAP},
    },
    'store': {'graphDriverName': 'overlay'},
}


def _completed(info):
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps(info), stderr='')


@patch('s2e_env.utils.podman.is_macos', new=lambda: False)
@patch('s2e_env.utils.podman.shutil.which', return_value='/usr/bin/podman')
@patch('s2e_env.utils.podman.subprocess.run')
class CheckPodmanTestCase(TestCase):
    def _info(self):
        return copy.deepcopy(PODMAN_INFO)

    def test_ok(self, run, _which):
        run.return_value = _completed(self._info())
        with self.assertNoLogs('podman'):
            podman.check_podman()

    def test_missing_binary(self, run, which):
        which.return_value = None
        with self.assertRaisesRegex(CommandError, 'podman is not installed'):
            podman.check_podman()
        run.assert_not_called()

    def test_info_fails(self, run, _which):
        run.side_effect = subprocess.CalledProcessError(
            125, ['podman', 'info'], stderr='sd-bus call: Permission denied')
        with self.assertRaisesRegex(CommandError, 'log out and log in'):
            podman.check_podman()

    def test_rootful(self, run, _which):
        info = self._info()
        info['host']['security']['rootless'] = False
        run.return_value = _completed(info)
        with self.assertRaisesRegex(CommandError, 'must run rootless'):
            podman.check_podman()

    def test_vfs_driver_warns(self, run, _which):
        info = self._info()
        info['store']['graphDriverName'] = 'vfs'
        run.return_value = _completed(info)
        with self.assertLogs('podman', level='WARNING') as logs:
            podman.check_podman()
        self.assertIn('driver = "overlay"', logs.output[0])

    def test_single_uid_entry(self, run, _which):
        # No subordinate UIDs: only the calling user is mapped
        info = self._info()
        info['host']['idMappings']['uidmap'] = ID_MAP[:1]
        run.return_value = _completed(info)
        with self.assertRaisesRegex(CommandError, 'maps only 1 UIDs'):
            podman.check_podman()

    def test_small_gid_range(self, run, _which):
        info = self._info()
        info['host']['idMappings']['gidmap'] = [
            {'container_id': 0, 'host_id': 1000, 'size': 1},
            {'container_id': 1, 'host_id': 100000, 'size': 65533},
        ]
        run.return_value = _completed(info)
        with self.assertRaisesRegex(CommandError, 'maps only 65534 GIDs'):
            podman.check_podman()

    def test_minimum_range(self, run, _which):
        # Container IDs 0 to 65534 are mapped, which covers nobody (65534)
        info = self._info()
        small = [
            {'container_id': 0, 'host_id': 1000, 'size': 1},
            {'container_id': 1, 'host_id': 100000, 'size': 65534},
        ]
        info['host']['idMappings'] = {'uidmap': small, 'gidmap': small}
        run.return_value = _completed(info)
        podman.check_podman()


def _commands(run):
    return [call.args[0] for call in run.call_args_list]


INIT = ['podman', 'machine', 'init', '--update-connection=false', 's2e']
VERSION = ['podman', '--version']
LIST = ['podman', 'machine', 'list', '--format', 'json']
START = ['podman', 'machine', 'start', '--update-connection=false', 's2e']
INFO = ['podman', '--connection', 's2e', 'info', '--format', 'json']

# A machine of the user, which S2E must not use
OTHER_MACHINE = {'Name': 'podman-machine-default', 'Default': True}


def _fake_podman(running=None, fail_init=False, other_running=False, version='6.2.1'):
    """
    Emulate ``podman`` with the default machine of the user and, unless
    ``running`` is None, with the machine of S2E.
    """
    machines = [dict(OTHER_MACHINE, Running=other_running)]
    if running is not None:
        machines.append({'Name': 's2e', 'Default': False, 'Running': running})

    def run(cmd, check=False, **_kwargs):
        ret = _completed(machines if cmd[1:3] == ['machine', 'list'] else PODMAN_INFO)
        if cmd == VERSION:
            ret.stdout = f'podman version {version}\n'
        elif cmd == INIT and not fail_init:
            machines.append({'Name': 's2e', 'Default': False, 'Running': False})
        elif cmd == START and len(machines) == 2 and not other_running:
            machines[1]['Running'] = True
        elif cmd in (INIT, START) or (cmd == INFO and not machines[-1]['Name'] == 's2e'):
            ret.returncode = 125
        if check and ret.returncode:
            raise subprocess.CalledProcessError(ret.returncode, cmd, stderr='Cannot connect to Podman')
        return ret

    return run


@patch('s2e_env.utils.podman.is_macos', new=lambda: True)
@patch('s2e_env.utils.podman.shutil.which', return_value='/opt/homebrew/bin/podman')
@patch('s2e_env.utils.podman.subprocess.run')
class CheckPodmanMacOSTestCase(TestCase):
    def test_ok(self, run, _which):
        run.side_effect = _fake_podman(running=True)
        with self.assertNoLogs('podman'):
            podman.check_podman()
        self.assertEqual(_commands(run)[2:], [INFO])

    def test_missing_binary(self, run, which):
        which.return_value = None
        with self.assertRaisesRegex(CommandError, 'brew install podman'):
            podman.check_podman()
        run.assert_not_called()

    def test_old_version(self, run, _which):
        run.side_effect = _fake_podman(running=False, version='5.8.11')
        with self.assertRaisesRegex(CommandError, '5.8.11 is too old'):
            podman.check_podman()
        self.assertEqual(_commands(run), [VERSION])

    def test_creates_missing_machine(self, run, _which):
        run.side_effect = _fake_podman()
        podman.check_podman()
        self.assertEqual(_commands(run)[2:], [INIT, START, INFO])

    def test_setup_without_podman(self, run, which):
        which.return_value = None
        with self.assertLogs('podman', level='WARNING') as logs:
            podman.setup_podman_machine()
        self.assertIn('brew install podman', logs.output[0])
        run.assert_not_called()

    def test_starts_stopped_machine(self, run, _which):
        run.side_effect = _fake_podman(running=False)
        podman.check_podman()
        self.assertEqual(_commands(run)[2:], [START, INFO])

    def test_other_machine_running(self, run, _which):
        run.side_effect = _fake_podman(running=False, other_running=True)
        with self.assertRaisesRegex(CommandError, 'podman machine stop podman-machine-default'):
            podman.check_podman()
        self.assertEqual(_commands(run)[2:], [START])

    def test_setup_with_other_machine_running(self, run, _which):
        run.side_effect = _fake_podman(other_running=True)
        with self.assertLogs('podman', level='WARNING') as logs:
            podman.setup_podman_machine()
        self.assertIn('podman machine stop podman-machine-default', logs.output[-1])
        self.assertEqual(_commands(run)[2:], [INIT, START])

    def test_setup_creates_machine(self, run, _which):
        run.side_effect = _fake_podman()
        podman.setup_podman_machine()
        self.assertEqual(_commands(run)[2:], [INIT, START])

    def test_setup_keeps_running_machine(self, run, _which):
        run.side_effect = _fake_podman(running=True)
        podman.setup_podman_machine()
        self.assertEqual(_commands(run), [VERSION, LIST])

    def test_setup_failure_warns(self, run, _which):
        run.side_effect = _fake_podman(fail_init=True)
        with self.assertLogs('podman', level='WARNING') as logs:
            podman.setup_podman_machine()
        self.assertIn('podman machine init', logs.output[-1])


class GetPodmanTestCase(TestCase):
    @patch('s2e_env.utils.podman.sh.Command')
    def test_connection(self, command):
        with patch('s2e_env.utils.podman.is_macos', new=lambda: True):
            podman.get_podman()
        command.return_value.bake.assert_called_once_with('--connection', 's2e')

        command.reset_mock()
        with patch('s2e_env.utils.podman.is_macos', new=lambda: False):
            podman.get_podman()
        command.return_value.bake.assert_not_called()


@patch.dict('os.environ', {'PATH': '/usr/bin'})
class FindPodmanTestCase(TestCase):
    def _find(self, macos, paths):
        def which(_name, path=None):
            return paths.get(path)

        with patch('s2e_env.utils.podman.is_macos', new=lambda: macos), \
             patch('s2e_env.utils.podman.shutil.which', side_effect=which):
            return podman.find_podman()

    def test_official_package(self):
        path = f'{podman.MACOS_PODMAN_DIR}/podman'
        self.assertEqual(self._find(True, {podman.MACOS_PODMAN_DIR: path}), path)
        self.assertEqual(os.environ['PATH'], f'/usr/bin:{podman.MACOS_PODMAN_DIR}')

    def test_podman_in_path(self):
        self.assertEqual(self._find(True, {None: '/opt/homebrew/bin/podman'}), '/opt/homebrew/bin/podman')
        self.assertEqual(os.environ['PATH'], '/usr/bin')

    def test_linux(self):
        self.assertIsNone(self._find(False, {podman.MACOS_PODMAN_DIR: 'unused'}))
        self.assertEqual(os.environ['PATH'], '/usr/bin')
