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

# Checks that the host can run the rootless Podman containers that build the S2E
# tools and the guest kernels.

import json
import logging
import os
import shutil
import subprocess

import sh

from s2e_env.command import CommandError
from s2e_env.utils.host import is_macos


logger = logging.getLogger('podman')

# The Debian and Ubuntu base images contain files owned by UID and GID 65534
# (nobody). Pulling them fails unless the user namespace maps container IDs 0
# to 65534, i.e., at least 65535 IDs.
MIN_MAPPED_IDS = 65535

STORAGE_CONF_HINT = (
    'Add the following to ~/.config/containers/storage.conf (or to '
    '/etc/containers/storage.conf) to use the faster overlay driver, then run '
    '"podman system reset". That command deletes all existing Podman images '
    'and containers.\n\n'
    '\t[storage]\n'
    '\tdriver = "overlay"'
)

# On macOS, Podman runs containers in a virtual machine, called a Podman machine.
# S2E has its own machine, so that it does not affect the other machines of the
# user. The connection to this machine has the same name.
MACHINE_NAME = 's2e'

# The official macOS package installs Podman here. It also adds this directory to
# the PATH, but only for terminals that are opened after the installation.
MACOS_PODMAN_DIR = '/opt/podman/bin'

# First version whose machine commands have the --update-connection option
MIN_MACOS_MAJOR_VERSION = 6

MACOS_INSTALL_HINT = (
    'Podman is not installed. Install it with the installer from https://podman.io or with '
    '"brew install podman".'
)

MACHINE_HINT = (
    'Create and start this machine with:\n\n'
    f'\tpodman machine init --update-connection=false {MACHINE_NAME}\n'
    f'\tpodman machine start --update-connection=false {MACHINE_NAME}'
)


def find_podman():
    """
    Return the path to Podman, or None if it is not installed.

    On macOS, this function adds the directory of the official package to the PATH
    if Podman is only there.
    """
    path = shutil.which('podman')
    if not path and is_macos():
        path = shutil.which('podman', path=MACOS_PODMAN_DIR)
        if path:
            os.environ['PATH'] = f'{os.environ.get("PATH", os.defpath)}{os.pathsep}{MACOS_PODMAN_DIR}'

    return path


def _podman_args():
    """
    Return the command that runs Podman, with the options that select the Podman
    machine of S2E on macOS.
    """
    return ['podman', '--connection', MACHINE_NAME] if is_macos() else ['podman']


def get_podman():
    """
    Return the ``sh`` command that runs Podman.
    """
    name, *args = _podman_args()
    podman = sh.Command(name)
    return podman.bake(*args) if args else podman


def _check_macos_version():
    """
    Check that Podman supports the ``--update-connection`` option.
    """
    result = subprocess.run(['podman', '--version'], capture_output=True, text=True, check=True)
    version = result.stdout.split()[-1]
    if int(version.split('.')[0]) < MIN_MACOS_MAJOR_VERSION:
        raise CommandError(f'Podman {version} is too old. S2E requires Podman {MIN_MACOS_MAJOR_VERSION} or '
                           'later on macOS. Please update it.')


def _start_machine():
    """
    Start the Podman machine of S2E if it is not running, and create it if it does
    not exist. This function never stops the other machines of the user.
    """
    _check_macos_version()

    result = subprocess.run(['podman', 'machine', 'list', '--format', 'json'],
                            capture_output=True, text=True, check=True)
    machines = json.loads(result.stdout)
    machine = next((m for m in machines if m['Name'] == MACHINE_NAME), None)

    if not machine:
        logger.info('Creating the Podman machine %s', MACHINE_NAME)
        subprocess.run(['podman', 'machine', 'init', '--update-connection=false', MACHINE_NAME], check=True)
    elif machine['Running']:
        return

    logger.info('Starting the Podman machine %s', MACHINE_NAME)
    try:
        subprocess.run(['podman', 'machine', 'start', '--update-connection=false', MACHINE_NAME], check=True)
    except subprocess.CalledProcessError as e:
        running = next((m['Name'] for m in machines if m['Running']), None)
        if not running:
            raise
        raise CommandError(f'Could not start the Podman machine {MACHINE_NAME}, because Podman can run only one '
                           f'machine at a time and {running} is running. If you do not need that machine now, '
                           f'stop it, then start the machine of S2E:\n\n'
                           f'\tpodman machine stop {running}\n'
                           f'\tpodman machine start --update-connection=false {MACHINE_NAME}') from e


def setup_podman_machine():
    """
    Create and start the Podman machine of S2E if needed. Only for macOS.

    This function only prints a warning on failure, because fetching the S2E
    sources does not require Podman.
    """
    if not find_podman():
        logger.warning('%s Do this before you run ``s2e build``.', MACOS_INSTALL_HINT)
        return

    try:
        _start_machine()
    except CommandError as e:
        logger.warning('%s', e)
    except (OSError, subprocess.CalledProcessError) as e:
        logger.warning('Could not set up the Podman machine: %s. %s', e, MACHINE_HINT)


def _podman_info():
    """
    Run ``podman info`` and return its parsed JSON output.

    Raises a ``CommandError`` when podman is missing or ``podman info`` fails.
    """
    if not find_podman():
        if is_macos():
            raise CommandError(MACOS_INSTALL_HINT)
        raise CommandError('podman is not installed. Install the podman and uidmap '
                           'packages, then log out and log in.')

    try:
        if is_macos():
            # The machine does not start automatically after a reboot
            _start_machine()

        result = subprocess.run([*_podman_args(), 'info', '--format', 'json'],
                                capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as e:
        if is_macos():
            raise CommandError('Podman does not work. Check that the Podman machine '
                               f'{MACHINE_NAME} is running. '
                               f'{MACHINE_HINT}\n\n{(e.stderr or "").strip()}') from e
        raise CommandError('"podman info" failed. If you have just installed podman, '
                           'log out and log in so that the user session bus is '
                           f'available.\n\n{e.stderr.strip()}') from e

    return json.loads(result.stdout)


def _mapped_ids(id_map):
    """
    Return the number of container IDs mapped by a ``podman info`` UID or GID map.
    """
    return sum(entry['size'] for entry in id_map or [])


def check_podman():
    """
    Check that rootless Podman is installed and usable.

    Raises a ``CommandError`` when Podman is missing, does not work, runs rootful,
    or when the user's subordinate UID or GID range is too small. Warns when
    Podman uses the slow ``vfs`` storage driver.
    """
    info = _podman_info()

    if not info['host']['security']['rootless']:
        raise CommandError('Podman must run rootless. Do not run s2e with sudo, '
                           'and do not point CONTAINER_HOST to a rootful Podman service.')

    id_mappings = info['host']['idMappings']
    for kind in ('uid', 'gid'):
        count = _mapped_ids(id_mappings[f'{kind}map'])
        if count < MIN_MAPPED_IDS:
            raise CommandError(f'Rootless Podman maps only {count} {kind.upper()}s, at least '
                               f'{MIN_MAPPED_IDS} are required. Add a subordinate {kind.upper()} '
                               f'range for your user to /etc/sub{kind}, for example with:\n\n'
                               '\tsudo usermod --add-subuids 100000-165535 '
                               '--add-subgids 100000-165535 $(whoami)\n\n'
                               'Then run "podman system migrate".')

    if info['store']['graphDriverName'] == 'vfs':
        logger.warning('Podman uses the vfs storage driver, which stores a full copy of every '
                       'image layer and makes builds slow. %s', STORAGE_CONF_HINT)
