"""
Copyright (c) 2017 Dependable Systems Laboratory, EPFL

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


import glob
import logging
import os
import sys

import sh
from sh import ErrorReturnCode

from s2e_env import CONSTANTS
from s2e_env.command import EnvCommand, CommandError
from s2e_env.utils.host import get_os_version, is_macos
from s2e_env.utils.podman import check_podman, get_podman

logger = logging.getLogger('build')


def _get_clang_version():
    default = CONSTANTS["clang_versions"]["default"]
    os_name, os_version = get_os_version()
    version = CONSTANTS["clang_versions"].get(f"{os_name}-{os_version}", None)
    if version:
        logger.info('Using clang-%s to build S2E', version)
        return version

    logger.info('Using clang-%s to build S2E', default)
    return default


class Command(EnvCommand):
    """
    Builds S2E.

    This command also allows the user to specify a list of S2E components (e.g.
    QEMU, libs2e, Z3, etc.) to force a rebuild for.
    """

    help = 'Build S2E.'

    def __init__(self):
        super().__init__()

        self._make = None

    def add_arguments(self, parser):
        super().add_arguments(parser)

        parser.add_argument('-g', '--debug', action='store_true',
                            help='Build S2E in debug mode')
        parser.add_argument('-r', '--rebuild-components', nargs='+',
                            required=False, dest='components',
                            help='List of S2E components to clean prior to '
                                 'the build process')

    def _build_tools(self, build_dir):
        makefile = self.env_path('source', 's2e', 'Makefile.tools')
        if not os.path.isfile(makefile):
            raise CommandError(f'{makefile} not found')

        check_podman()

        try:
            logger.info('Generating S2E build environment Podman image')
            podman = get_podman()

            # The guest tools need x86 multilib packages, which do not exist in
            # the arm64 image that Podman selects by default on Apple silicon.
            platform_args = ["--platform", "linux/amd64"] if is_macos() else []

            podman(
                "build",
                *platform_args,
                "-f", "Dockerfile.tools",
                "--target", "s2e-build-env-tools",
                "-t", "s2e-build-env-tools",
                ".",
                _out=sys.stdout,
                _err=sys.stderr,
                _cwd=self.env_path('source', 's2e')
            )

            logger.info('Building S2E tools in %s', build_dir)
            podman(
                "run",
                *platform_args,
                "-t", "--rm",
                "-e", "SYSTEM_CLANG_VERSION=15",
                "-e", f"S2E_PREFIX={self.install_path()}",
                "-w", build_dir,
                "-v", f"{self.env_path()}:{self.env_path()}",
                "s2e-build-env-tools",
                "make", "-f", makefile, "install",
                _out=sys.stdout,
                _err=sys.stderr
            )
        except ErrorReturnCode as e:
            raise CommandError(e) from e

        logger.success('S2E tools built')

    def _build_s2e(self, build_dir, **options):
        # Exit if the makefile doesn't exist
        makefile = self.env_path('source', 'Makefile')
        if not os.path.isfile(makefile):
            raise CommandError(f'{makefile} not found')

        # Set up some environment variables
        env_vars = os.environ.copy()
        env_vars['S2E_PREFIX'] = self.install_path()
        env_vars['SYSTEM_CLANG_VERSION'] = f"{_get_clang_version()}"

        components = options['components']
        self._make = sh.Command('make').bake(directory=build_dir, file=makefile, _env=env_vars)

        # If the user has specified any components to rebuild, do this before
        # the build
        if components:
            self._rebuild_components(components)

        try:
            # Run make
            if options['debug']:
                logger.info('Building S2E (debug) in %s', build_dir)
                self._make('all-debug', _out=sys.stdout, _err=sys.stderr)
            else:
                logger.info('Building S2E (release) in %s', build_dir)
                self._make('install', _out=sys.stdout, _err=sys.stderr)
        except ErrorReturnCode as e:
            raise CommandError(e) from e

        logger.success('S2E built')

    def handle(self, *args, **options):
        # If the build directory doesn't exist, create it
        build_dir = self.env_path('build')
        if not os.path.isdir(build_dir):
            os.mkdir(build_dir)

        self._build_tools(build_dir)
        self._build_s2e(build_dir, **options)

    def _get_components(self, target):
        lines = self._make(target).strip().split('\n')
        print(lines)
        if len(lines) == 1:
            components = lines[0].split(' ')
        elif len(lines) >= 2:
            components = lines[1].split(' ')
        else:
            raise CommandError(f'Invalid make output: {lines}')

        filtered_components = ['ALWAYS']
        return [f for f in components if f not in filtered_components]


    def _rebuild_components(self, components_to_rebuild):
        """
        Cleans components to force them to be rebuilt.

        After successfully building an S2E component (e.g. QEMU, libs2e, Z3,
        etc.), the S2E Makefile will create a "stamp" in the S2E build
        directory. Subsequent builds will first check if a component's stamp
        exists, and if it does the build process will not rebuild. To force a
        rebuild, the stamp must be deleted. This function will delete the
        specified stamps to force a rebuild.
        """

        s2e_comp = self._get_components('list-s2e-targets')
        qemu_comp = self._get_components('list-qemu-targets')

        available_components = sorted(list(set(s2e_comp + qemu_comp)))
        # We are only interested in components that create a "stamp" in the
        # "stamps" directory. The "stamps" directory is stripped from the
        # component

        stamps_to_delete = []
        for component in components_to_rebuild:
            if component not in available_components:
                raise CommandError(f'Component {component} is not valid. Valid components '
                               f'are: {", ".join(available_components)}')

            if component.startswith('stamps/'):
                stamps_to_delete.extend(glob.glob(self.env_path('build', component)))

        # Delete the stamps, ignoring any stamps that do not exist
        for stamp_to_delete in stamps_to_delete:
            try:
                os.remove(stamp_to_delete)
                logger.info('Deleted %s to force a rebuild', stamp_to_delete)
            except OSError:
                pass
