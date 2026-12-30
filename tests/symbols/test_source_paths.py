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


import json
import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from s2e_env.symbols import SymbolManager


class CoverageSourcePathTestCase(TestCase):
    def setUp(self):
        # pylint: disable=consider-using-with
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

        # Source paths are normalized, so compare them with the real location
        self._root = os.path.realpath(self._tmp.name)
        self._binary = self._create('guestfs', 'vmlinux')
        self._source = self._create('sources', 'linux-6.8.2', 'init', 'main.c')

    def _create(self, *p):
        path = os.path.join(self._root, *p)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8'):
            pass
        return path

    def _get_coverage(self, lines):
        syms = SymbolManager('', [os.path.join(self._root, 'guestfs'), os.path.join(self._root, 'sources')])
        with patch('s2e_env.symbols._invoke_addrs2_lines', return_value=json.dumps(lines)):
            return syms.get_coverage('vmlinux', {0x1000: 1})

    def test_moved_sources(self):
        """ Sources of a binary built on another machine are looked up in the search paths. """
        cov = self._get_coverage({
            '/build/x86_64/linux-6.8.2/init/main.c': {'lines': [[1, 1], [2, 0]]},
            '/build/x86_64/linux-6.8.2/init/missing.c': {'lines': [[3, 1]]},
        })

        self.assertEqual(cov, {
            self._source: {1: 1, 2: 0},
            '/build/x86_64/linux-6.8.2/init/missing.c': {3: 1},
        })

    def test_same_source_file(self):
        """ Coverage is merged when several paths designate the same source file. """
        cov = self._get_coverage({
            '/build1/linux-6.8.2/init/main.c': {'lines': [[1, 1], [2, 0]]},
            '/build2/linux-6.8.2/init/main.c': {'lines': [[1, 0], [3, 1]]},
        })

        self.assertEqual(cov, {self._source: {1: 1, 2: 0, 3: 1}})
