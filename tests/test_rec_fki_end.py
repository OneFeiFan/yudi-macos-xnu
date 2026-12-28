# SPDX-License-Identifier: MIT
"""Feed the patched C allocator's own output to the REC reader. No device."""
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import unittest

TEST = Path(__file__).resolve()
FIX = runpy.run_path(str(TEST.with_name('test_rec_fki_trace.py')))
END = runpy.run_path(str(TEST.parents[1]/'tools/boot-menu/memory/end.py'))
read = END['analyze']
BOOT = '12345678-1234-1234-1234-123456789abc'
SESSION = 'zero-diag-recovery-'+BOOT+'-405'
LAUNCH = f"""BOOT_START mode=desktop boot_id={BOOT}
FKI_BUDGET total_kb=15881200 free_kb=12605228 host_guard_mb=1984 ram_min_mb=3072 ram_mb=9792
FKI_REC boot_bytes=94846976 margin_mb=256 ram_mb=9920
FKI_REC_CPU cpus=8 cpu_first=0
BOOT_INSMOD disk=/test-only ram_mb=9920 shared_copy_only=1
"""
PROFILE = (94846976, 8)
MARK = '[ 120.000000] YUDI_STARTUP_CAPTURE_READY '+SESSION+'\n'


class AllocationEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.logs = []
        trace = FIX['TRACE']
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copyfile(trace['HEADER'], root/'fki_extents.h')
            trace['project'](root)
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-x', 'c', '-',
                            '-o', 'case'], cwd=root, text=True, input=FIX['DRIVER'], check=True)
            for case in range(11):
                p = subprocess.run([root/'case', str(case)], text=True, capture_output=True, check=True)
                text = MARK+'[ 120.100000] '+p.stderr
                run = re.search(r'^rc=(-?\d+) n=(\d+) held=(\d+) span=(\d+)', p.stdout, re.M)
                rc, nr, held, span = map(int, run.groups())
                if not rc:
                    text += f"""[ 120.100010] fki: xnu: FKI runs {nr:#018x}
[ 120.100011] fki: xnu: FKI owned {held << 20:#018x}
[ 120.100012] fki: xnu: FKI span {span << 20:#018x}
[ 195.000000] fki: darwin console: echo F8_RAM_BYTES $(/usr/sbin/sysctl -n hw.memsize)
[ 195.100000] fki: darwin console: F8_RAM_BYTES {held << 20}
[ 195.200000] fki: darwin console: F8_CPU 8
"""
                cls.logs.append(text)

    def test_real_format(self):
        for i, log in enumerate(self.logs):
            with self.subTest(scenario=i):
                result = read(LAUNCH, log, PROFILE, SESSION)
                self.assertNotIn(BOOT, json.dumps(result))
                self.assertNotIn('/test-only', json.dumps(result))
                self.assertIsNone(result['verified_gain_mib'])
                if i in (5, 6, 8, 10):
                    self.assertEqual(result['status'], 'allocation_failed')
                    self.assertIsNone(result['owned_mib'])
                    self.assertFalse(result['release_confirmed'])
                else:
                    self.assertEqual(result['status'], 'paired')
                    actual = 9984 if i == 0 else 4544 if i == 9 else 7936
                    self.assertEqual(result['guest_mib'], actual)
                    self.assertEqual(result['goal_minus_owned_mib'], 9984-actual)
        self.assertEqual(read(LAUNCH, self.logs[2], PROFILE, SESSION)['low_candidate']['prefix_only_upper_mib'], 128)
        self.assertEqual(read(LAUNCH, self.logs[7], PROFILE, SESSION)['low_candidate']['prefix_only_upper_mib'], 0)

    def test_markers_and_copies(self):
        log = self.logs[2]
        old = self.logs[0].replace(SESSION, SESSION+'1')
        launch = LAUNCH+'\n'.join(line for line in log.splitlines() if 'xnu: FKI ' in line)
        self.assertEqual(read(launch, old+log, PROFILE)['guest_mib'], 7936)
        self.assertEqual(read(LAUNCH, old+log, PROFILE, SESSION)['trace']['stop'], 'low_boot')
        for a, k, tag in [(launch, log+old, SESSION), (launch, log+log, SESSION),
                          (launch, old, None), (LAUNCH, log, None), (LAUNCH, old, SESSION),
                          (LAUNCH+old.splitlines()[1], log, SESSION),
                          (launch, log.replace('120.100010','120.100009'), None),
                          (launch.replace(BOOT, 'f'+BOOT[1:]), log, None)]:
            with self.assertRaises(ValueError):
                read(a, k, PROFILE, tag)

    def test_guard_boundaries(self):
        log = self.logs[7]
        # Keep the arithmetic consistent but change the gap to a value at
        # which the same 256 MiB candidate just fits. The C test is strict.
        def candidate(gap):
            return re.sub(r'gap_kib=\d+ proposed_kib=\d+',
                          f'gap_kib={gap*1024} proposed_kib={(8192+gap)*1024}', log)
        with self.assertRaisesRegex(ValueError, 'fits bootstrap guard'):
            read(LAUNCH, candidate(2403), PROFILE, SESSION)
        self.assertEqual(read(LAUNCH, candidate(2404), PROFILE, SESSION)['low_candidate']
                         ['prefix_only_upper_mib'], 0)
        self.assertFalse(read(LAUNCH, candidate(9000), PROFILE, SESSION)['low_candidate']['within_span'])
        with self.assertRaisesRegex(ValueError, 'mixed REC boot probe'):
            read(LAUNCH+LAUNCH.splitlines()[1]+'\n', log, PROFILE, SESSION)
        with self.assertRaisesRegex(ValueError, 'unexplained size downgrade'):
            read(LAUNCH, log.replace('s512=16/15/1', 's512=15/15/0'), PROFILE, SESSION)

    def test_damaged_or_incomplete(self):
        log = self.logs[2]
        partial = log.split('[ 195.')[0]
        self.assertEqual(read(LAUNCH, partial, PROFILE, SESSION)['status'], 'guest_unconfirmed')
        for old, new in [('YUDI_FKI_END1', 'other'), ('stop=low_boot', 'stop=oom64'),
                         ('goal_mib=9984', 'goal_mib=7936'), ('guard_kib=2031616', 'guard_kib=1'),
                         ('s512=16/15/1', 's512=16/14/2'), ('s128=1/0/0', 's128=1/0/1'),
                         ('nr=16', 'nr=17'), ('gap_kib=0', 'gap_kib=4'),
                         ('reject_kib=131072', 'reject_kib=262144'),
                         ('FKI span', 'old span'), ('FKI owned 0x', 'FKI owned 0x1'),
                         ('F8_RAM_BYTES 8321499136', 'F8_RAM_BYTES 8589934592'),
                         ('195.100000', '119.100000'), ('F8_CPU 8', 'F7_CPU 8'),
                         ('F8_CPU 8', 'F8_CPU 4')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.assertIn(old, log)
                read(LAUNCH, log.replace(old, new), PROFILE, SESSION)
        for bad in [log+log.splitlines()[1], self.logs[5]+log[len(MARK):],
                    self.logs[5]+log[log.index('[', len(MARK)+1):],
                    log.replace('[ 195.000000]', '[ 121.000000] fki: xnu: guest halted, run ended\n[ 195.000000]'),
                    log.rsplit('\n', 2)[0]]:
            with self.assertRaises(ValueError):
                read(LAUNCH, bad, PROFILE, SESSION)
        for profile in [(94846976,4), (94600000,8)]:
            with self.assertRaises(ValueError):
                read(LAUNCH, log, profile, SESSION)
        with self.assertRaises(ValueError):
            read(LAUNCH.replace('disk=/test-only ram_mb=9920', 'disk=/test-only ram_mb=9792'),
                 log, PROFILE, SESSION)


if __name__ == '__main__':
    unittest.main()
