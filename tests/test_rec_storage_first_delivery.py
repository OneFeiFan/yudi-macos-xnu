#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rehearse the isolated first-fetch delta with real AArch64 binaries and private AF_UNIX."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'out/rec-storage-first-next'
APP = runpy.run_path(str(ROOT/'tools/boot-menu/storage/first/deliver.py'))
ENV = ('REC_FIRST_BASE','REC_FIRST_DELIVERY','REC_FIRST_PICK','QEMU_AARCH64')
FLOW = 'c230584bc2160b0cf277a0cf1f59067408ee7f343427add7d98afacc3069bdc0'
sha = APP['digest']


@unittest.skipUnless(all(os.getenv(name) for name in ENV), 'provide the offline first-fetch build and QEMU')
class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(mode=0o700, exist_ok=True, parents=True)
        tmp = TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(tmp.cleanup)
        work = cls.work = Path(tmp.name)
        original = cls.original = Path(os.environ['REC_FIRST_BASE']).resolve()
        delta = Path(os.environ['REC_FIRST_DELIVERY']).resolve()
        cls.kit,cls.files,cls.onboard = APP['verify'](original,delta,work)
        run = cls.kit/'rec-radio/station'
        # Copy only the locally paired loader and shared libraries. Executable
        # permissions are granted only on the private copy of the ELF loader.
        libs = work/'libs'
        libs.mkdir(mode=0o700)
        for line in (run/'RUN.sha256').read_text().splitlines():
            expected, name = line.split('  ',1)
            if '.so' not in name:
                continue
            if Path(name).name!=name:
                raise ValueError('invalid runtime basename')
            member = original/'rec-radio/station/run'/name
            if sha(member)!=expected:
                raise ValueError('unpaired runtime')
            APP['copy'](member,libs/name)
        (libs/'ld-linux-aarch64.so.1').chmod(0o755)
        flow = Path(os.environ['REC_FIRST_PICK']).resolve()/'flow'
        if sha(flow)!=FLOW:
            raise ValueError('unpaired test flow')
        (work/'flow').symlink_to(flow)
        env = patch.dict(os.environ,dict(YUDI_RADIO_LIBS=str(libs), YUDI_PICK_BUILD=str(OUT),
                                         YUDI_FIRST_FLOW=str(flow), TMPDIR=str(work)))
        env.start()
        cls.addClassCleanup(env.stop)
        cls.fixture = runpy.run_path(str(ROOT/'tests/test_fox_first_save.py'))
        cls.fixture['compile_picker'](work)
        rd = work/'ramdisk'
        (rd/'system/bin').mkdir(parents=True)
        cls.files['install'](cls.kit,rd)
        cls.onboard['install'](cls.kit,rd)
        cls.user = rd/APP['PREFIX']
        (work/'user').symlink_to(cls.user)
        for name in (APP['TOOL'],APP['KIT']['BASE'],APP['ZIP']):
            print(name,sha(cls.user/name),flush=True)

    def session(self):
        return self.fixture['FirstSave'].session(self)

    def test_fetch_then_save(self):
        first=self.session()
        first.receive()
        self.assertEqual(sha(first.output), APP['LOCK']['archive'])
        self.assertEqual(first.output.read_bytes(), (self.user/APP['ZIP']).read_bytes())
        names=APP['PREVIEW']['ORIGINAL']
        members=APP['PREVIEW']['members'](first.output.read_bytes(),(*names,'Yudi-Watch.command','WATCH.md'))
        self.assertEqual(members['Yudi-Watch.command'], APP['LOCK']['watch'])
        with zipfile.ZipFile(self.original/'rec-files'/APP['ZIP']) as old, zipfile.ZipFile(first.output) as received:
            for e in old.infolist():
                self.assertEqual(old.read(e),received.read(e.filename))
                self.assertEqual(e.external_attr,received.getinfo(e.filename).external_attr)
        unpack=self.work/'unpacked'
        unpack.mkdir(mode=0o700)
        subprocess.run(['unzip','-qq',first.output,'-d',unpack],check=True,
                       timeout=8,umask=0o022,env={'PATH':'/usr/bin:/bin'})
        folder=unpack/'Yudi-Exchange'
        self.module=members['choose.pl']
        for name, digest in members.items():
            self.assertEqual(sha(folder/name),digest)
        for n in ('Yudi-Watch.command','Exchange.command','YudiWiFiConfirm.app/Contents/MacOS/YudiWiFiConfirm'):
            self.assertEqual(stat.S_IMODE((folder/n).stat().st_mode),0o755)
        print('curl verified',sha(first.output),first.output.stat().st_size,'bytes; preserved six original members',flush=True)
        self.assertTrue(first.doCleanups())
        self.assertFalse(first.output.exists())
        # A new selector grant exercises only the unchanged real Perl receive
        # path. Prior collision/sync-failure coverage remains applicable.
        self.fixture['FirstSave'].save(self,folder/'choose.pl',False)

    def test_wrong_generation(self):
        # No valid first grant for stale bytes. The controller must deny them
        # before publishing a single file even if the name is correct.
        other=self.session()
        other.source.write_bytes((self.original/'rec-files'/APP['ZIP']).read_bytes())
        other.denied('old-generation')
        self.assertTrue(other.doCleanups())
        with self.assertRaises(ValueError):
            APP['KIT']['verify'](self.kit)
        with self.assertRaises(ValueError):
            self.onboard['verify'](self.original)
        # Don't mix the new archive with the old binary, or overwrite a ramdisk.
        sha_first=sha(self.user/APP['TOOL'])
        with self.assertRaises((ValueError,FileExistsError)):
            self.onboard['install'](self.kit,self.work/'ramdisk')
        self.assertEqual(sha(self.user/APP['TOOL']),sha_first)
        self.assertEqual(sha(self.original/'rec-onboard'/APP['TOOL']),APP['OLD_CONTROLLER'])
        print('old ZIP denied; release and new verifier reject mixed generations; installed pair left intact',flush=True)


if __name__ == '__main__':
    if not all(os.getenv(name) for name in ENV):
        raise SystemExit('missing offline input, set '+', '.join(ENV))
    unittest.main()
