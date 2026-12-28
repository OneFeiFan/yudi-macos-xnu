# SPDX-License-Identifier: MIT
"""Replay the exact shutdown signature without executing the release path."""
from pathlib import Path
import runpy
import subprocess
import unittest

HERE = Path(__file__).resolve().parent
FIX = runpy.run_path(str(HERE/'test_rec_fault_release.py'))
DRIVER = runpy.run_path(str(FIX['MENU']/'wifi/queue/bsd/stopped-host.py'))


class StoppedHost(unittest.TestCase):
    def test_media_shutdown(self):
        driver = runpy.run_path(str(FIX['MENU']/'wifi/queue/media/stopped-host.py'))
        code = driver['render']()
        for name in ('REC_SCRIPT', 'LAUNCHER', 'KC'):
            self.assertIn(driver[name], code)
        self.assertNotIn(DRIVER['LAUNCHER'], code)
        self.assertIn('|| die outstanding', code)
        self.assertIn('|| die referenced', code)
        self.assertIn('|| die supervisor', code)
        self.assertNotIn('rmmod -f', code)
        subprocess.run(['sh', '-n'], input=code, text=True, check=True)
        # Exercise the generated loan predicate with normal files only.
        check = next(line for line in code.splitlines() if '|| die loans' in line)
        predicate = check.split(' "$m/parameters/fki_loan_status"')[0]
        self.assertTrue(predicate.strip().startswith('grep -Fxq '))
        actual = driver['LOANS']
        for key in ('', 'owner=0', 'pages=0', 'stopped=1', 'failed=0', 'returned=2', 'wait_mask=0'):
            sample = actual.replace(key, key[:-1]+'3') if key else actual
            r = subprocess.run(['sh', '-c', predicate], input=sample+'\n', text=True)
            self.assertEqual(r.returncode, int(bool(key)), key)

    def test_shutdown_only(self):
        code = DRIVER['render']()
        subprocess.run(['sh', '-n'], input=code, text=True, check=True)
        self.assertIn(DRIVER['REC_SCRIPT'], code)
        self.assertIn(DRIVER['LAUNCHER'], code)
        self.assertIn('|| die supervisor', code)
        self.assertIn('|| die loans', code)
        self.assertIn('|| die outstanding', code)
        self.assertIn('|| die referenced', code)
        self.assertNotIn('rmmod -f', code)
        def matches(lines):
            return FIX['accepts'](code,'tag',lines,tag='zero-diag-recovery-aa-10')
        trace = FIX['TRACE'].replace('t fki: xnu: XNU panic:\n',
            't fki: xnu] unmount(0) /System/Volumes/Data\n'
            't fki: xnu: XNU panic:\n'
            't fki:  initproc exited -- exit reason namespace 2 subcode 0xa description: none\n')
        self.assertTrue(matches(trace))
        self.assertFalse(matches(FIX['TRACE']))
        for key in ('aa-10', 'unmount(0)', 'XNU panic:', '0xa', 'stop_run', 'stage hook'):
            self.assertFalse(matches(trace.replace(key,'absent')), key)
        self.assertFalse(matches(trace+'t guest halted, run ended\n'))


if __name__ == '__main__':
    unittest.main()
