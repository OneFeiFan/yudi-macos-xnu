#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline package boundary only. Do not rebuild drivers or repeat transport tests."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'out/rec-storage-first'
MENU = ROOT/'tools/boot-menu'
BUILD = runpy.run_path(str(MENU/'storage/first/build.py'))
ORIGINAL = os.environ.get('REC_FIRST_ZIP')
PREVIEW = os.environ.get('REC_FIRST_PREVIEW')
WATCH = runpy.run_path(str(ROOT/'tests/test_fox_storage_host.py'))
FILES = runpy.run_path(str(MENU/'rec-files.py'))


@unittest.skipUnless(ORIGINAL, 'supply the pinned desktop companion ZIP via REC_FIRST_ZIP')
class First(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
        lab = TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(lab.cleanup)
        cls.base = Path(lab.name)
        cls.original = Path(ORIGINAL)
        cls.generated = cls.base/'built'
        cls.record = BUILD['build'](cls.original, cls.generated)
        cls.bundle = (Path(PREVIEW) if PREVIEW else cls.generated)/BUILD['ARCHIVE']
        with ZipFile(cls.bundle) as z:
            cls.program = z.read('Yudi-Exchange/Yudi-Watch.command').decode()

    def test_preview_preserves_six_members(self):
        self.assertFalse(self.record['deployable'])
        self.assertEqual((self.generated/BUILD['ARCHIVE']).read_bytes(), self.bundle.read_bytes())
        self.assertEqual(json.loads((self.bundle.parent/'preview.json').read_text()), self.record)
        self.assertEqual(sha256(self.original.read_bytes()).hexdigest(), self.record['original'])
        self.assertEqual(sha256(self.bundle.read_bytes()).hexdigest(), self.record['preview'])
        with ZipFile(self.original) as old, ZipFile(self.bundle) as new:
            self.assertEqual(new.namelist(), old.namelist() + [
                'Yudi-Exchange/Yudi-Watch.command', 'Yudi-Exchange/WATCH.md'])
            self.assertEqual(len(old.namelist()), 6)
            for entry in old.infolist():
                self.assertEqual(new.read(entry.filename), old.read(entry))
                self.assertEqual(new.getinfo(entry.filename).external_attr, entry.external_attr)
            self.assertEqual(new.getinfo('Yudi-Exchange/Yudi-Watch.command').external_attr >> 16, 0o100755)
            self.assertIn('暂时无法测量', new.read('Yudi-Exchange/WATCH.md').decode())
        self.assertEqual(self.record['members']['choose.pl'],
                         'e9c26c465425e92c910a13d28979f17fd54316f1a2b43711c2b3842366ce7a64')
        print('preserved six files including Finder, Perl, Wi-Fi and permissions; preview SHA', self.record['preview'])

    def test_zip_watcher_on_old_kc(self):
        # Only reuse the isolated GUI substitution; no fixture compilation.
        self.assertEqual(sha256(self.program.encode()).hexdigest(), BUILD['WATCH'])
        packet = WATCH['DAY']['packet']
        rows = [(100, packet(100, 80), 2222981), (115, packet(115, 80), 2222981),
                (130, packet(130, 80), 1048576), (145, packet(145, 15), 262144)]
        posts, output = WATCH['Backing'].watch(self, rows)
        self.assertEqual(output.count('暂时无法测量工作盘所在分区的余量'), 1)
        self.assertEqual([p.split()[1] for p in posts], ['1000130', '1000145'])
        self.assertTrue(all('macOS 用户卷' in p and '工作盘所在分区' not in p for p in posts))
        self.assertIn('紧急提醒', posts[-1])
        self.assertIn('平板电量', posts[-1])
        print('ZIP watcher only: host unknown once, 2.12 GiB no warning, 1 GiB warning, 256 MiB and low battery combined')

    def test_no_implicit_upgrade_or_overwrite(self):
        self.assertTrue(FILES['has_client'](self.record['original']))
        with self.assertRaisesRegex(ValueError, 'unrecognized Finder package'):
            FILES['has_client'](self.record['preview'])
        tampered = self.base/'tampered.zip'
        tampered.write_bytes(self.original.read_bytes()+b'x')
        for src in (tampered, self.bundle):
            target = self.base/'bad'
            with self.assertRaises(ValueError):
                BUILD['build'](src, target)
            self.assertFalse(target.exists())
        with self.assertRaises(ValueError):
            BUILD['build'](self.original, self.generated)
        self.assertEqual(sha256(self.original.read_bytes()).hexdigest(), BUILD['BASE'])
        print('release verifier still rejects preview; wrong inputs and existing destinations refused')


if __name__ == '__main__':
    unittest.main()
