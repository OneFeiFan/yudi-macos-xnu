#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""yudi-keyboard.sh against a made-up /sys, with the tablet's commands replaced."""
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT/'tools/boot-menu/keyboard/yudi-keyboard.sh'
MKSH = shutil.which('mksh')
TOOLS = {
    'getprop': 'case $1 in ro.product.device) echo ${MODEL:-yudi} ;; ro.boot.slot_suffix) echo _a ;; esac',
    # The driver binds and has its attributes when the kernel takes it.
    'insmod': 'echo "$1" >> $R/insmod; [ -z "${REJECT:-}" ] || exit 1; mkdir -p $R/sys/module/nanosic_driver; [ -n "${NODEV:-}" ] || '
              '{ mkdir -p $R/sys/bus/i2c/devices/7-004c/driver; printf "%s\\n" "$STATE" > $R/sys/bus/i2c/devices/7-004c/_version176x; }',
    'mount': 'case "$*" in *" -t ${FS:-erofs} "*) mkdir -p "$5/lib/modules"; echo vendor > "$5/lib/modules/nanosic_driver.ko" ;; *) exit 1 ;; esac',
    'umount': 'echo "$1" >> $R/umount; rm -rf "$1"/*',
    'dmesg': 'echo "[nanodev] nanosic_803_probe, panel not ready, wait retry!!!"',
    'sleep': ':',
}
ON = 'Connected=[1] Power=[1] POGOPIN=[1] versionKeyboard=[1] versionTouchpad=[1]'


@unittest.skipUnless(MKSH, 'needs mksh')
class Keyboard(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root, self.bin = Path(d.name, 'r'), Path(d.name, 'bin')
        self.bin.mkdir()
        for name, body in TOOLS.items():
            (self.bin/name).write_text('#!/bin/sh\n'+body+'\n')
            (self.bin/name).chmod(0o755)
        for m in ('qti_battery_charger_main', 'panel_event_notifier'):
            (self.root/'sys/module'/m).mkdir(parents=True)
        (self.root/'sys/bus/i2c/devices/7-004c').mkdir(parents=True)
        (self.root/'tmp').mkdir()

    def run_(self, action='start', **env):
        env = dict(os.environ, PATH=f'{self.bin}:/usr/bin:/bin', R=str(self.root), YUDI_KEYBOARD_ROOT=str(self.root), **{'STATE': ON, **env})
        r = sp.run([MKSH, SCRIPT, action], env=env, capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def vendor(self):
        p = self.root/'dev/block/mapper/vendor_dlkm_a'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()

    def test_from_the_recovery(self):
        (self.root/'lib/modules').mkdir(parents=True)
        (self.root/'lib/modules/nanosic_driver.ko').write_text('recovery')
        code, out, _ = self.run_()
        self.assertEqual(code, 0)
        self.assertIn('known=0', out)
        self.assertIn('YUDI_KEYBOARD_READY connected=1 power=1', out)
        # Again: nothing is loaded twice.
        self.assertEqual(self.run_()[0], 0)
        self.assertEqual(len((self.root/'insmod').read_text().splitlines()), 1)
        self.assertIn('connected=1', self.run_('status')[1])

    def test_from_the_tablets_own_partition(self):
        for fs in ('erofs', 'ext4'):
            self.vendor()
            code, out, err = self.run_(FS=fs, STATE='Connected=[0] Power=[0]')
            self.assertEqual((code, err), (0, ''))
            self.assertIn('source=vendor_dlkm', out)
            self.assertIn('connected=0 power=0', out)
            shutil.rmtree(self.root/'sys/module/nanosic_driver')
        self.assertEqual(len((self.root/'umount').read_text().splitlines()), 2)

    def test_failures_say_why(self):
        self.assertIn('没有找到', self.run_()[2])
        self.vendor()
        self.assertIn('内核拒绝', self.run_(REJECT='1')[2])
        code, _, err = self.run_(NODEV='1')
        self.assertEqual(code, 1)
        self.assertIn('panel not ready', err)
        shutil.rmtree(self.root/'sys/module/nanosic_driver')
        shutil.rmtree(self.root/'sys/module/panel_event_notifier')
        self.assertIn('缺少 panel_event_notifier', self.run_()[2])
        self.assertIn('只支持 yudi', self.run_(MODEL='other')[2])

    def test_unreadable_state(self):
        self.vendor()
        self.assertIn('connected=unknown', self.run_(STATE='')[1])


if __name__ == '__main__':
    unittest.main()
