# SPDX-License-Identifier: MIT
"""Offline negative tests plus an optional inspection of a real ARM64 pen build."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
B = runpy.run_path(str(ROOT/'tools/boot-menu/build-input-bridge.py'))
LABELS = [b'input_in pen'+x+b'\0' for x in (b'', b' refresh', b' disconnect')]
IN = B['REQUIRED']
DSOS = B['DIRECT']


class LinkGuard(unittest.TestCase):
    def test_all_three_paths(self):
        B['verify_bridge'](DSOS, IN, b''.join(LABELS))
        for skip in LABELS:
            with self.subTest(label=skip), self.assertRaisesRegex(ValueError, 'missing live pen'):
                B['verify_bridge'](DSOS, IN, b''.join(x for x in LABELS if x != skip))

    def test_no_cpu_frame_copy(self):
        for name in ('pread', 'pread64', 'vkMapMemory', 'vkCmdCopyBufferToImage'):
            with self.subTest(symbol=name), self.assertRaisesRegex(ValueError, 'CPU frame path'):
                B['verify_bridge'](DSOS, IN | {name+'@GLIBC_2.17'}, b''.join(LABELS))

    def test_incompatible_dependencies(self):
        with self.assertRaisesRegex(ValueError, 'NEEDED'):
            B['verify_bridge'](DSOS | {'libother.so'}, IN, b''.join(LABELS))
        with self.assertRaisesRegex(ValueError, 'missing bridge calls'):
            B['verify_bridge'](DSOS, IN-{'vkCmdBlitImage'}, b''.join(LABELS))

    def test_isolated_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root/'lib'
            lib.mkdir()
            for name in B['LIBS']:
                (lib/name).write_bytes(name.encode())
            manifest = root/'bridge-sdk.sha256'
            manifest.write_text(''.join(B['sha'](p)+'  lib/'+p.name+'\n' for p in sorted(lib.iterdir())))
            out = root/'ok'
            out.mkdir()
            self.assertEqual(B['runtime'](root, out), B['sha'](manifest))
            self.assertFalse((out/B['ORIGINAL']).exists())
            self.assertEqual({p.name for p in (out/'lib').iterdir()}, B['LIBS'])
            dest = root/'failed'
            dest.mkdir()
            sample = lib/'libc.so.6'
            sample.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'changed library'):
                B['runtime'](root, dest)
            sample.rename(root/'other')
            sample.symlink_to(root/'other')
            with self.assertRaisesRegex(ValueError, 'invalid library'):
                B['runtime'](root, dest)
            self.assertEqual(list(dest.iterdir()), [])

    def test_duplicate_runtime_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            kit = Path(tmp)/'kit'
            folder = kit/'host'
            folder.mkdir(parents=True)
            work = Path(tmp)/'out'
            work.mkdir()
            archive = folder/B['HOST']
            with tarfile.open(archive, 'w:gz') as tar:
                for name in ('./bin/display-bridge', 'bin/display-bridge'):
                    member = tarfile.TarInfo(name)
                    member.size = 4
                    tar.addfile(member, io.BytesIO(b'test'))
            digest = B['sha'](archive)
            for parent in (folder, kit):
                (parent/'SHA256SUMS').write_text(f'{digest}  ./{archive.relative_to(parent)}\n')
            with self.assertRaisesRegex(ValueError, 'repeated runtime member'):
                B['runtime'](kit, work)
            (folder/'SHA256SUMS').write_text('0'*64+'  '+archive.name+'\n')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                B['runtime'](kit, work)

    @unittest.skipUnless(os.environ.get('YUDI_REC_BRIDGE'), 'set YUDI_REC_BRIDGE to built OUT')
    def test_linked_pen_code(self):
        folder = Path(os.environ['YUDI_REC_BRIDGE'])
        meta = json.loads((folder/'bridge.json').read_text())
        binary = folder/'display-bridge'
        self.assertEqual(B['sha'](binary), meta['bridge_sha256'])
        self.assertNotEqual(meta['original_sha256'], meta['bridge_sha256'])
        self.assertEqual(set(meta['needed']), DSOS)
        self.assertEqual(set(meta['libs']), {'lib/'+name for name in B['LIBS']})
        self.assertEqual(meta['protocol'], {'record_bytes': 8, 'records_per_sample': 3,
                                            'type': 0x5950, 'tablet_events': [13, 14, 15, 16]})
        for name, digest in meta['inputs'].items():
            self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(), digest, name)
        # GCC 11 inlines bridge_pen_write. Inspect the real machine code after section GC.
        asm = subprocess.check_output(['aarch64-linux-gnu-objdump', '-d', binary], text=True)
        self.assertRegex(asm, r'\bmov\s+w\d+, #0x5950\b')
        self.assertRegex(asm, re.compile(r'\bmov\s+x2, #0x18\b[^\n]*\n'
                                         r'(?:[^\n]*\n){0,4}[^\n]*\bbl\s+\w+ <write@plt>'))


if __name__ == '__main__':
    unittest.main()
