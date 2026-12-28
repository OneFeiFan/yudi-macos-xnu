#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Synthetic paths and statvfs counters only. No system supply or guest access."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'out/rec-storage-host'
DAY = runpy.run_path(str(ROOT / 'tests/test_fox_storage_day.py'))
STORAGE = DAY['MENU'] / 'storage'
STAGE = runpy.run_path(str(STORAGE / 'host/stage.py'))


class Backing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
        lab = tempfile.TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(lab.cleanup)
        base = cls.base = Path(lab.name)
        candidate = base / 'projected'
        STAGE['project'](candidate)
        cls.program = (candidate / STAGE['WATCH']).read_text()
        for path in ('IOKit/pwr_mgt/IOPMPowerSource.h', 'kern/clock.h', 'mach/mach_time.h'):
            (base/path).parent.mkdir(parents=True, exist_ok=True)
            (base/path).touch()
        for node in ('battery', 'usb'):
            (base/'supply'/node).mkdir(parents=True)
        disk = base/'data/local/tmp/test-private/work.img'
        disk.parent.mkdir(parents=True)
        disk.write_bytes(b'x')
        disk.chmod(0)
        (base/'other').write_bytes(b'y')
        disk.with_name('directory.raw').mkdir()
        disk.with_name('alias.raw').symlink_to('work.img')
        (disk.parent.parent/'alias').symlink_to('test-private')
        template = (ROOT / 'tests/test_fox_power_wake.cpp').read_text()
        fixture = template[:template.index('static void send(')].replace(
            '#include "host.h"', '#include <sys/statvfs.h>\n#ifndef OLD_DRIVER\n'
            'static int ys_statvfs(int, struct statvfs *);\n#endif\n#include "host.h"')
        fixture += (ROOT / 'tests/fox_storage_host.cpp').read_text()
        env = dict(os.environ, TMPDIR=str(base))
        for headers, flags in ((candidate, []), (DAY['MENU'] / 'power-wake', ['-DOLD_DRIVER'])):
            subprocess.run(['nice', '-n', '15', 'g++', '-std=c++20', '-Wall', '-Wextra', '-Werror',
                            '-Wno-missing-field-initializers', '-Wno-unused-function',
                            '-I', base, '-I', headers, '-I', ROOT/'source/graphics/display-bridge',
                            *flags, '-x', 'c++', '-', '-o', 'fixture'], cwd=base, text=True,
                           check=True, input=fixture, env=env)
            output = subprocess.check_output([base/'fixture'], cwd=base, timeout=6, text=True)
            if not flags:
                cls.frames = output.split('--\n')[:-1]
                assert len(cls.frames) == 11 and 'test-private' not in output
        assert (base/'stream').stat().st_size == 11*40
        print('PASS only O_PATH metadata; synthetic private, symlink, removed/changed, reserved blocks, zero, '
              'invalid counters, delays, sequence wrap, prefix loss/tearing, 45s expiry, old driver accepts 11/11 batches')

    def watch(self, rows, *, before=False, shell='/bin/sh'):
        with tempfile.TemporaryDirectory(dir=self.base) as tmp:
            work = Path(tmp)
            if before:
                original = work / 'watch'
                runpy.run_path(str(STORAGE / 'day/stage.py'))['build'](original)
                program = original.read_text()
            else:
                program = self.program
            for name, fake in DAY['OLD']['PROGRAMS'].items():
                path = next(p+name for p in ('/usr/bin/', '/usr/sbin/', '/bin/') if p+name in program)
                program = program.replace(path, fake)
            self.assertFalse(any(name in program for name in ('/sys/', 'osascript', '/bin/df', '/dev/disk')))
            ticks = []
            for i, (stamp, data, *blocks) in enumerate(rows):
                path = work/f'frame{i}'
                if isinstance(data, tuple):
                    (work/(path.name+'.b')).write_text(data[1])
                    data = data[0]
                if data:
                    path.write_text(data + ' | "Other" = "private-marker"\n')
                ticks.append(f'{1000000+stamp},{path.name},{blocks[0] if blocks else 4000000},ok\n')
            (work/'samples').write_text(''.join(ticks))
            result = subprocess.run([shell, '-s', '--'], text=True, input=DAY['GUI']+program, timeout=7,
                                    cwd=work, capture_output=True, check=True,
                                    env=dict(PATH='/usr/bin:/bin', HOME=tmp, TEST_UID='501', TMPDIR=tmp))
            self.assertNotIn('private-marker', result.stdout + result.stderr)
            return [l for l in result.stdout.splitlines() if l.startswith('POST ')], result.stdout

    def test_critical_recovery_and_baseline(self):
        rows = [(100+15*i, packet) for i, packet in enumerate(self.frames)]
        self.assertEqual(self.watch(rows, before=True)[0], [])
        for shell in ('/bin/sh', '/bin/bash'):
            posts, status = self.watch(rows, shell=shell)
            self.assertEqual([p.split()[1] for p in posts], ['1000115', '1000145', '1000250'])
            self.assertIn('紧急提醒', posts[1])
            self.assertEqual(status.count('暂时无法测量'), 1)
            for p in posts:
                self.assertIn('工作盘所在分区', p)
                self.assertNotIn('用户卷', p)
                self.assertNotIn('电量', p)
        print('old watcher=0; new watcher at 1 GiB, 256 MiB, then 1 GiB after two normal readings; APFS healthy')

    def test_unknown_stale_and_reordered(self):
        one, two = self.frames[:2]
        torn = two.replace(' = 462', ' = 403')
        self.assertNotEqual(torn, two)
        for bad in (torn, (two, torn), two+'  | "YudiWorkSpace" = 463\n',
                    two.replace(' = 462', ' = -1'), None):
            with self.subTest(packet=bad):
                posts, output = self.watch([(100, one), (115, bad)])
                self.assertEqual(posts, [])
                self.assertIn('暂时无法测量', output)
        posts, output = self.watch([(100, one), (161, two), (175, self.frames[5]), (190, self.frames[6])])
        self.assertFalse(posts)
        self.assertIn('读数已过期', output)

    def test_legacy_power_and_independent_apfs(self):
        packet = DAY['packet']
        posts, output = self.watch([(100, packet(100, 80)), (115, packet(115, 5), 262144)])
        self.assertEqual(len(posts), 1)
        self.assertIn('平板电量', posts[0])
        self.assertIn('用户卷', posts[0])
        self.assertNotIn('工作盘', posts[0])
        self.assertIn('暂时无法测量', output)
        data = packet(115, 4)+'  | "YudiWorkSpace" = 463\n'
        posts, _ = self.watch([(100, self.frames[0]), (115, data, 262144)])
        self.assertEqual(len(posts), 1)
        for msg in ('用户卷', '平板电量', '工作盘', '紧急提醒'):
            self.assertIn(msg, posts[0])


if __name__ == '__main__':
    unittest.main()
