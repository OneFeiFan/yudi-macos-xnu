#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline tests for native REC pairing. No device or private archives required."""
from pathlib import Path
import runpy
import tempfile
import unittest

REC = runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/gpu-native/launch/verify-rec.py'))
digest = REC['digest']


class Pairing(unittest.TestCase):
    def test_only_the_menu_may_change(self):
        menu = digest(b'native menu')
        controller = digest(b'base controller')
        raw = f"{controller}  {REC['ENTRY']}\n"
        raw += ''.join(f'{digest(bytes([i]))}  system/bin/part-{i}\n' for i in range(17))
        stock = raw.replace('  system/', '  /system/').encode()
        active = stock.replace(controller.encode(), menu.encode())
        lock = dict(stock_sha256=digest(stock), rec_sha256=digest(active))
        self.assertEqual(REC['ramdisk'](raw, menu, lock), (stock, active))
        for bad, replacement in ((raw, controller), (raw, digest(b'other menu')),
                                 (raw.replace('part-1\n', 'part-2\n'), menu),
                                 (raw.replace('part-0', 'old-module'), menu)):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                REC['ramdisk'](bad, replacement, lock)

    def test_reject_old_selection_before_loading_files(self):
        with tempfile.TemporaryDirectory() as td:
            slot = Path(td)
            (slot/'active.conf').write_text('revision=kit-old\nlauncher_sha256='+'1'*64+'\n')
            with self.assertRaisesRegex(ValueError, 'active.conf'):
                REC['runtime'](slot, dict(launcher_sha256='2'*64), b'', b'')

    def test_manifest_is_unique_and_local(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root/'module').write_bytes(b'correct')
            (root/'link').symlink_to(root/'module')
            row = digest(b'correct')+'  module\n'
            self.assertEqual(REC['verify_list'](root, row), {'module'})
            for bad in (row*2, row.replace('module', 'link'), row.replace('module', '../other'),
                        row.replace('module', './module'), digest(b'wrong')+'  module\n'):
                with self.subTest(row=bad), self.assertRaises(ValueError):
                    REC['verify_list'](root, bad)


if __name__ == '__main__':
    unittest.main()
