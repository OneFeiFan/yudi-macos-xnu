#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Public inputs and synthetic transport checks. No device, identity or firmware."""
import hashlib
import io
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = runpy.run_path(str(ROOT/'tools/boot-menu/rebuild/bundle.py'))
KIT = PKG['KIT']


class Rebuild(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()

    def test_layout(self):
        table, groups, sums = KIT['layout']()
        self.assertEqual(hashlib.sha256(sums).hexdigest(), KIT['PIN'])
        self.assertEqual(len(PKG['listing']()), 162)
        self.assertEqual(sum('kc.bin' in v for v in groups.values()), 7)
        rendered = KIT['generated']()
        self.assertEqual(len(rendered), 19)
        template = 'guest/release/guest-install.sh'
        self.assertEqual(set(rendered) | {template},
                         {k for k, v in table.items() if v[0] == 'render'})
        self.assertEqual(sum(v[0] == 'component' for v in table.values()), 109)
        for name, spec in table.items():
            if spec[0] == 'component' or name == template:
                continue
            raw = (rendered[name] if spec[0] == 'render'
                   else KIT['read_checked'](ROOT/spec[0], spec))
            self.assertEqual([len(raw), hashlib.sha256(raw).hexdigest()], spec[2:], name)

    def test_paths(self):
        for name in ('/outside', '../old', 'input/../old', 'a//z', ''):
            with self.assertRaises(ValueError):
                KIT['relative'](name)
        (self.tmp/'real').write_bytes(b'x')
        (self.tmp/'alias').symlink_to('real')
        with self.assertRaises(ValueError):
            KIT['regular'](self.tmp/'alias')
        with self.assertRaises(ValueError):
            with PKG['fresh'](self.tmp/'real'):
                self.fail('existing file')
        with self.assertRaises(ValueError):
            with PKG['fresh'](self.tmp/'failed') as stage:
                (stage/'incomplete').write_text('incomplete')
                raise ValueError('fail before publication')
        self.assertFalse((self.tmp/'failed').exists())

    def test_damaged_component(self):
        with self.assertRaises(ValueError):
            PKG['copy_blob'](io.BytesIO(b'x'), io.BytesIO(), 2)
        (self.tmp/'index.json').write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'different private index'):
            PKG['unpack'](self.tmp, '0'*64, self.tmp/'rejected')
        def blob(p, data):
            (self.tmp/'components.zst').write_bytes(data)
            (self.tmp/'index.json').write_bytes(PKG['encode'](p))
            return PKG['sha'](self.tmp/'index.json')
        meta = dict(schema=PKG['SCHEMA'], kit=KIT['PIN'], files=dict.fromkeys(PKG['listing']()),
                    blob=hashlib.sha256(b'correct').hexdigest())
        for data in (b'truncated', b'correct'):
            if data == b'correct':
                meta['files']['../stray'] = []
            with self.assertRaisesRegex(ValueError, 'component cache'):
                PKG['unpack'](self.tmp, blob(meta, data), self.tmp/'rejected')
        self.assertFalse((self.tmp/'rejected').exists())

    def test_clock_only(self):
        def archive(folder, timestamp, raw=b'abc'):
            folder = self.tmp/folder
            folder.mkdir()
            p = folder/'kit-example.tar.gz'
            with tarfile.open(p, 'x:gz') as tar:
                member = tarfile.TarInfo('./helper')
                member.mtime, member.size = timestamp, len(raw)
                tar.addfile(member, io.BytesIO(raw))
            return p
        old = archive('old', 10.125)
        new = archive('new', 11.5)
        clock = PKG['inspect_clock'](old, PKG['sha'](old))
        target = self.tmp/old.name
        PKG['repack'](new, target, clock)
        self.assertEqual(old.read_bytes(), target.read_bytes())
        (self.tmp/'fail').mkdir()
        with self.assertRaisesRegex(ValueError, 'transport differs'):
            PKG['repack'](archive('bad', 10.125, b'abd'), self.tmp/'fail'/old.name, clock)
        hashes = set()
        for i, src in enumerate((old, new)):
            folder = self.tmp/str(i)
            folder.mkdir()
            PKG['repack'](src, folder/old.name, None)
            hashes.add(PKG['sha'](folder/old.name))
        self.assertEqual(len(hashes), 1)


if __name__ == '__main__':
    unittest.main()
