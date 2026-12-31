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
import signal
import subprocess
import sys
import tempfile
import time
from unittest import TestCase

from s2e_env.commands.testsuite import _cancel_test

# Like "s2e run", starts a process in another process group and terminates it on SIGTERM
RUNNER = '''
import signal, subprocess, sys, time

child = subprocess.Popen(['sleep', '60'], start_new_session=True)

def handler(*_):
    time.sleep(0.5)
    child.terminate()
    child.wait()
    sys.exit(0)

signal.signal(signal.SIGTERM, handler)
with open(sys.argv[1], 'w') as fp:
    fp.write(str(child.pid))

while True:
    time.sleep(1)
'''


def _is_running(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


class CancelTestCase(TestCase):
    def _start(self, script, *args):
        # pylint: disable=consider-using-with
        process = subprocess.Popen(['bash', '-c', script, 'bash', *args], start_new_session=True)
        self.addCleanup(process.wait)
        return process

    def test_terminates_s2e(self):
        """ The runner has time to terminate a process that is in another process group. """
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = os.path.join(tmp, 'pid')
            process = self._start('"$1" -c "$2" "$3"; true', sys.executable, RUNNER, pid_file)

            deadline = time.monotonic() + 10
            while not (os.path.exists(pid_file) and os.path.getsize(pid_file)):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)

            with open(pid_file, 'r', encoding='utf-8') as fp:
                pid = int(fp.read())

        self.assertTrue(_is_running(pid))
        _cancel_test(process)
        self.assertFalse(_is_running(pid))

    def test_kills_stuck_test(self):
        """ A test that ignores SIGTERM is killed after the timeout. """
        process = self._start('trap "" TERM; while true; do sleep 1; done')
        time.sleep(0.3)
        _cancel_test(process, timeout=0.5)
        self.assertEqual(process.returncode, -signal.SIGKILL)
