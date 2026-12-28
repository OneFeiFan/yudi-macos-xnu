#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the actual REC receipt path using the project's private-directory fixture."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / 'tools/boot-menu'
RECIPE = runpy.run_path(str(MENU / 'session/receipt.py'))


class Transitions(unittest.TestCase):
    def setUp(self):
        template = runpy.run_path(str(ROOT / 'tests/test_fox_recovery.py'))['Recovery']
        self.host = host = template()
        self.addCleanup(host.doCleanups)
        runner = MENU / 'yudi-recovery.sh'
        read = Path.read_text
        original = read(runner)
        projected = RECIPE['writer'](original)

        def fixture(path, *args, **kwargs):
            if path == runner:
                return projected
            return read(path, *args, **kwargs)

        with patch.object(Path, 'read_text', fixture):
            host.setUp()
        self.root = host.f.tmp
        self.trace = self.root / 'flushed'
        # Exercise real file and directory fsync without requiring Toybox on CI.
        # Model the durable namespace at the last *successful* directory flush.
        host.tool(self.root / 'fsync', r'''import os, sys, pathlib
t = pathlib.Path(os.environ['TEST'])
f = pathlib.Path(sys.argv[1])
parent = f.is_dir()
record = (f / '.recovery-result' if parent else f).read_text()
fields = dict(line.split('=',1) for line in record.splitlines())
kind = 'dir' if parent else 'tmp'
key = kind + '/' + fields['step'] + '/' + fields['status']
if os.environ.get('FAIL_FLUSH') == key:
    sys.exit(1)
fd = os.open(f,os.O_RDONLY)
os.fsync(fd)
os.close(fd)
with (t/'flushed').open('a') as out:
    print(key, file=out)
if parent:
    (t/'durable').write_text(record)
''', '#!/usr/bin/env python3')

    def test_confirmed_gesture_before_stop_and_return(self):
        h = self.host
        stop = h.f.mod / 'yudi-stop.sh'
        stop.write_text(stop.read_text().replace('set -eu', '''set -eu
grep -qx step=gesture "$TEST/durable"
grep -qx status=running "$TEST/durable"'''))
        h.call('check')
        self.assertFalse(self.trace.exists())
        h.call('run')
        steps = ('selection/running', 'prepare/running', 'native/running', 'launch/running',
                 'monitor/running', 'monitor/presented', 'gesture/running', 'cleanup/running',
                 'return/returned')
        self.assertEqual(self.trace.read_text().splitlines(),
                         [kind+'/'+step for step in steps for kind in ('tmp','dir')])
        self.assertEqual((self.root/'durable').read_bytes(), h.record.read_bytes())
        h.assert_record('return','returned','none')

    def test_stop_file_and_first_error_survive_cleanup(self):
        h = self.host
        native = h.f.mod / 'yudi-native-display'
        native.write_text(native.read_text().replace('print("YUDI_NATIVE_STOP_REQUEST",flush=True)',
                                                   '(root/"live/stop").touch()'))
        stop = h.f.mod / 'yudi-stop.sh'
        stop.write_text(stop.read_text() + '\nexit 1\n')
        h.call('run', False)
        visits = self.trace.read_text().splitlines()
        self.assertIn('dir/stop/running', visits)
        self.assertEqual(visits[-1], 'dir/monitor/failed')
        h.assert_record('monitor','failed','halt-unconfirmed')

    def test_interrupted_before_rename_keeps_newer_session(self):
        h = self.host
        h.record.write_text('unrelated old session')
        h.record.chmod(0o600)
        out = h.call('run', FAIL_FLUSH='tmp/return/returned')
        self.assertIn('YUDI_RECOVERY_RESULT_UNAVAILABLE step=return', out)
        h.assert_record('cleanup','running','none')
        self.assertEqual(h.record.read_bytes(), (self.root/'durable').read_bytes())
        self.assertFalse(list(h.record.parent.glob('.recovery-result.*')))

    def test_dir_failure_does_not_claim_durability_or_block_stop(self):
        h = self.host
        out = h.call('run', FAIL_FLUSH='dir/return/returned')
        self.assertIn('YUDI_RECOVERY_RESULT_UNAVAILABLE step=return',out)
        self.assertIn('step=cleanup\nstatus=running', (self.root/'durable').read_text())
        self.assertEqual((self.root/'stops').read_text(), 'stop\n')

    def test_known_failed_launcher_never_runs(self):
        h = self.host
        # Simulate an already-selected bad kit after changing only the ramdisk.
        script = h.control.read_text()
        actual = (h.f.r/'active.conf').read_text().split('launcher_sha256=')[1].strip()
        h.control.write_text(script.replace(RECIPE['SAFETY']['FAILED'], actual))
        self.assertIn('reason=known-failed-launcher', h.call('run', False))
        self.assertFalse(h.record.exists())
        self.assertFalse((self.root/'started').exists())
        with self.assertRaises(ValueError):
            RECIPE['writer'](script)


if __name__ == '__main__':
    unittest.main()
