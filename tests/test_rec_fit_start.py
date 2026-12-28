#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""No device or private build required. Replace the block device with a regular fixture."""
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
K=runpy.run_path(str(ROOT/'tools/boot-menu/memory/fit/start/kit.py'))
BASE=ROOT/'tools/device-launch/boot-probe.sh'


def digest(b):
    return hashlib.sha256(b).hexdigest()


class Start(unittest.TestCase):
    def test_project(self):
        probe=BASE.read_text()
        new=K['project'](probe)
        self.assertLess(new.index('phase=fit_pair'),new.index('phase=memory'))
        self.assertLess(new.index('phase=fit_pair'),new.index('@MEMORY_PLAN@'))
        self.assertIn('fit_boot=/dev/block/by-name/boot$fit_slot\n[ -b "$fit_boot" ]',new)
        self.assertEqual(new.count('@MODULE_SHA@'),1)
        self.assertEqual(new[new.index('phase=memory'):],probe[probe.index('phase=memory'):].replace(K['SUM'],''))
        for invalid in [new,probe+K['SUM'],probe.replace('phase=memory',''),probe.replace(K['SUM'],'')]:
            with self.assertRaises(ValueError):
                K['project'](invalid)

    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.dir=d=Path(work.name)
        (d/'modules').mkdir()
        (d/'modules/xnu.ko').write_bytes(b'new module')
        (d/'boot_a').write_bytes(b'new kernel')
        (d/'boot_b').write_bytes(b'old kernel')
        (d/'notes').write_bytes(K['NOTES'])
        (d/'getprop').write_text('''#!/bin/sh
case "$1" in
  init.svc.recovery) echo running;;
  ro.product.device) echo yudi;;
  twrp.user.0.decrypt) echo "$UNLOCKED";;
  ro.boot.slot_suffix) echo "$SLOT";;
  *) exit 9;;
esac
''')
        (d/'getprop').chmod(0o700)
        script=K['guard']().replace('@MODULE_SHA@',digest(b'new module')).replace(
            K['BOOT'],digest(b'new kernel')).replace('/sys/kernel/notes','./notes').replace(
            '/dev/block/by-name/','./').replace('[ -b ','[ -f ')
        self.script='set -eu\nhere=.\nfail() { echo "$1" >&2; exit 7; }\n'+script+'echo memory\n'

    def run_gate(self,rc=None,slot='_a',unlock='1'):
        p=subprocess.run(['sh','-s'],input=self.script,text=True,cwd=self.dir,capture_output=True,
                         env=dict(PATH=str(self.dir)+':'+os.defpath,SLOT=slot,UNLOCKED=unlock))
        if rc:
            self.assertEqual(p.returncode,7,p)
            self.assertIn(rc,p.stderr)
            self.assertEqual(p.stdout,'')
        else:
            self.assertEqual(p.returncode,0,p)
            self.assertIn('YUDI_FIT_PAIR_OK slot='+slot,p.stdout)
            self.assertTrue(p.stdout.endswith('\nmemory\n'))

    def test_slot(self):
        self.run_gate()
        self.run_gate('mismatched slot-boot',slot='_b')
        (self.dir/'boot_a').replace(self.dir/'boot_b')
        self.run_gate(slot='_b')
        self.run_gate('missing boot partition')
        for bad in ('','a','_A','_a/../boot_b','_a _b'):
            self.run_gate('invalid slot',slot=bad)
        self.run_gate('needs decrypted',unlock='0')

    def test_wrong_live_kernel(self):
        for invalid in (K['NOTES'][:-1],K['NOTES']+b'\x00',bytes(len(K['NOTES']))):
            (self.dir/'notes').write_bytes(invalid)
            self.run_gate('mismatched running-kernel')
        (self.dir/'notes').unlink()
        self.run_gate('unreadable running-kernel')

    def test_wrong_module(self):
        (self.dir/'modules/xnu.ko').write_bytes(b'old module')
        self.run_gate('mismatched module')


if __name__=='__main__':
    unittest.main()
