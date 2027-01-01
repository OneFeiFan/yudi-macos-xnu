#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""macOS outlives OrangeFox: the session leaves its control group first."""
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAUNCH = HERE.parent/'tools/gpu-native/launch'
CAN = os.geteuid() == 0 and shutil.which('mksh') and not sp.run(
    ['unshare', '-m', 'sh', '-c', 'd=$(mktemp -d) && mount -t cgroup2 none $d && mkdir $d/yudi-try && rmdir $d/yudi-try'], capture_output=True).returncode


@unittest.skipUnless(CAN, 'needs root, mksh and cgroup2')
class Solo(unittest.TestCase):
    def run_(self, scenario):
        r = sp.run(['unshare', '-m', 'bash', HERE/'rec_solo.sh', LAUNCH, scenario], capture_output=True, text=True, timeout=60)
        return r.stdout

    def test_menu_ends_and_macos_stays(self):
        out = self.run_('normal')
        self.assertIn('ALIVE desktop nested', out)
        self.assertRegex(out, r'YUDI_SOLO_READY before_kb=\d+ after_kb=\d+')
        self.assertIn('fox gone; mtp gone; desktop alive;', out)
        # What unlocks the data is not needed any more. qseecomd is not touched.
        self.assertIn('setprop: ctl.stop recovery,ctl.stop vendor.keymint-qti,ctl.stop gatekeeper-1-0,reboot,', out)
        self.assertNotIn("sys.usb.", out)

    def test_active_composite_rebinds_after_mtp_exit(self):
        out = self.run_('usb')
        self.assertIn('YUDI_SOLO_READY', out)
        self.assertIn('YUDI_SOLO_ADB_BOUND', out)
        self.assertIn('sys.usb.ffs.mtp.ready 0,sys.usb.config none,sys.usb.config adb,', out)
        self.assertIn('fox gone; mtp gone; desktop alive;', out)

    def test_menu_returns_after_a_fault(self):
        for scenario in ('fault', 'lost'):  # an error, and a session script that was killed
            self.assertIn('ctl.stop gatekeeper-1-0,ctl.start vendor.keymint-qti,ctl.start gatekeeper-1-0,ctl.start recovery,', self.run_(scenario), scenario)

    def test_nothing_ends_while_a_process_is_held(self):
        # Started before the session left, or put back into the group.
        for scenario in ('held', 'straggler'):
            out = self.run_(scenario)
            self.assertIn('YUDI_SOLO_HELD', out, scenario)
            self.assertIn('ALIVE desktop nested', out, scenario)
            self.assertIn('fox alive; mtp alive; desktop alive;', out, scenario)
            self.assertNotIn('ctl.', out, scenario)


@unittest.skipUnless(shutil.which('mksh'), 'needs mksh')
class Trim(unittest.TestCase):
    def test_only_drivers_and_only_in_memory(self):
        from tempfile import TemporaryDirectory
        text = (LAUNCH/'yudi-recovery.sh').read_text()
        body = text[text.index('solo_trim() {'):text.index('available() { awk')]
        for root, left in (('rootfs / rootfs rw 0 0', ['modules.dep']), ('/dev/block/dm-1 / ext4 ro 0 0', ['a.ko', 'b.ko', 'modules.dep'])):
            with TemporaryDirectory() as d:
                d = Path(d)
                (d/'mounts').write_text('proc /proc proc rw 0 0\n'+root+'\n')
                (d/'m').mkdir()
                for n in ('a.ko', 'b.ko', 'modules.dep'):
                    (d/'m'/n).write_text(n)
                (d/'link').symlink_to(d/'m')
                run = body.replace('/proc/mounts', str(d/'mounts'))
                sp.run(['mksh', '-eu', '-c', run+f'solo_trim {d}/link; solo_trim {d}/none; [ "$(ls {d}/m | wc -l)" = 3 ]; solo_trim {d}/m'], check=True, capture_output=True)
                self.assertEqual(sorted(p.name for p in (d/'m').iterdir()), left)


if __name__ == '__main__':
    unittest.main()
