#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the unsigned family projection and reject stale menu or archive generations."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import runpy
import unittest
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PAIR = runpy.run_path(str(ROOT/'tools/boot-menu/storage/first/pair.py'))
CTL, ZIP = PAIR['CONTROL'], PAIR['ARCHIVE']
PIN = '92ddcde91a0bf42d6b8455c3e2329900aba766c5e4057702a711837684747e5d'


def record(name, content):
    label = name.encode()+b'\0'
    fields = [0,0o100644,0,0,1,0,len(content),0,0,0,0,len(label),0]
    header = b'070701'+''.join('%08x'%x for x in fields).encode()+label
    return header+b'\0'*(-len(header)%4)+content+b'\0'*(-len(content)%4)


class Format(unittest.TestCase):
    def test_duplicate_missing_trailer_and_outside_change(self):
        ctl = record(CTL,b'c')
        archive = record(ZIP,b'z')
        end = record('TRAILER!!!',b'')
        expected = {CTL:sha256(b'c').hexdigest(),ZIP:sha256(b'z').hexdigest()}
        def measure(raw):
            return PAIR['cpio'](BytesIO(raw),expected)
        for bad in (ctl+ctl+archive+end,archive+end,ctl+archive,ctl+archive+end+b'X'):
            with self.assertRaises(ValueError):
                measure(bad)
        self.assertNotEqual(measure(ctl+archive+record('x',b'a')+end),
                            measure(ctl+archive+record('x',b'b')+end))


@unittest.skipUnless(os.getenv('REC_FIRST_PAIR') and os.getenv('REC_FIRST_IMAGE'), 'provide pair and image directories')
class Candidate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dest = Path(os.environ['REC_FIRST_PAIR']).absolute()
        cls.source = Path(os.environ['REC_FIRST_IMAGE']).absolute()
        PAIR['check'](dest,PIN)
        api = runpy.run_path(str(dest/'installer'/PAIR['PANEL']/'input-pair.py'))
        cls.switch = api['switch_api']()
        cls.ram = {name:h for h,name in (row.split('  ') for row in
                   (dest/'ramdisk.sha256').read_text().splitlines())}
        with (dest/'ramdisk.cpio').open('rb') as src:
            files = api['cpio_files'](src,tuple(cls.ram))
        cls.xml = ET.fromstring(files[api['THEME'][0]])
        cls.binary = files['system/bin/recovery']

    def test_two_deltas_only(self):
        previous = {name:h for h,name in (row.split('  ') for row in
                    (self.source/'ramdisk.sha256').read_text().splitlines())}
        self.assertEqual(previous.keys(),self.ram.keys())
        self.assertEqual(len(previous),18)
        self.assertEqual({k for k in self.ram if self.ram[k]!=previous[k]}, {CTL,ZIP})
        self.assertEqual(previous[ZIP],PAIR['APP']['LOCK']['parent'])

    def test_mixed_switch_rejected(self):
        with self.assertRaisesRegex(ValueError,'unknown or ambiguous projection'):
            self.switch['projection'](self.source.parent/'projection')
        old = self.switch['locked']()
        self.assertEqual(old['archive'],PAIR['APP']['LOCK']['parent'])
        stale = {**self.ram,ZIP:old['archive']}
        with self.assertRaisesRegex(ValueError,'incomplete two-choice display'):
            self.switch['actions'](self.xml,self.binary,stale,True)
        wrong_family = {**self.ram,self.switch['LAUNCH']:old['launcher']}
        with self.assertRaisesRegex(ValueError,'incomplete two-choice display'):
            self.switch['actions'](self.xml,self.binary,wrong_family,True)


if __name__=='__main__':
    unittest.main()
