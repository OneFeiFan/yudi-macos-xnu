# SPDX-License-Identifier: MIT
"""Exercise the stopped RX incident filters without running any device actions."""
from pathlib import Path
import subprocess
import unittest

SCRIPT = (Path(__file__).resolve().parents[1]/'tools/boot-menu/wifi/native/rx-exit.sh').read_text()
TRACE = """xnu: guest halted, run ended
YUDI_STARTUP_CAPTURE_READY zero-diag-recovery-aa-11
fki: xnu: XNU panic:
fki: "default packetCompletion()" @IOSkywalkPacketQueue.cpp:321
fki: xnu: panic caller 0xfffffff00960a7e4
fki: xnu:   frame 0xfffffff009609e5c
fki: xnu:   frame 0xfffffff008031914
fki: xnu: run stopped by the host (stop_run)
fki: xnu: run stopped by the host (stop_run)
fki: xnu: run ended by stage hook, r = 0x0000000000000001
"""


class RxExit(unittest.TestCase):
    def test_trace(self):
        def good(text):
            body = SCRIPT.split('awk -v tag="$tag" ')[1].split("'")[1]
            return subprocess.run(['awk', '-v', 'tag=zero-diag-recovery-aa-11', body],
                                  input=text, text=True).returncode == 0
        self.assertTrue(good(TRACE))
        for old in ('aa-11', 'XNU panic:', 'packetCompletion', '0xfffffff00960a7e4',
                    '0xfffffff009609e5c', '0xfffffff008031914', 'stop_run', 'by stage hook'):
            self.assertFalse(good(TRACE.replace(old, 'other')))
        for extra in ('guest halted, run ended', 'guest requested restart', 'arm_init returned',
                      'CPU did not leave XNU', TRACE):
            self.assertFalse(good(TRACE+extra+'\n'))

    def test_no_loan(self):
        src = 'unissued() {' + SCRIPT.split('unissued() {')[1].split('\n}')[0] + '\n}\nunissued "$1"'
        def good(value):
            return subprocess.run(['sh', '-c', src, 'test', value]).returncode == 0
        status = ('enabled=1 stopped=1 seq=1 pages=1 owner=0 wait_mask=0 failed=0 grants=0 '
                  'bytes=0 begins=0 sync_fd=0 completed=0 returned=0')
        self.assertTrue(good(status))
        for field in status.split():
            self.assertFalse(good(status.replace(field, field[:-1]+'2')))
            self.assertFalse(good(status.replace(field, '')))
        self.assertFalse(good(status.replace('stopped=1', 'stopped=0')))

    def test_release_order(self):
        body = SCRIPT.split('echo RX_EXIT_INSPECTED')[1]
        checkpoints = ['[ "$mode" = release-host ] || exit 0', 'finish bridge', 'finish host',
                       'sync\nguard', 'cat "$m/refcnt")" = 0', 'rmmod xnu || die unload', 'snapshot']
        for item in checkpoints:
            body = body.split(item, 1)[1]
        self.assertNotIn('rmmod -f', SCRIPT)
        self.assertNotIn('kill -KILL', SCRIPT)


if __name__ == '__main__':
    unittest.main()
