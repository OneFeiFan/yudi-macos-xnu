# SPDX-License-Identifier: MIT
"""The NFS layout fix moves only the two executable mappings."""
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYOUT = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/native/nfs-layout.py'))


class NfsLayout(unittest.TestCase):
    def test_fixed_page_alignment_and_nonoverlap(self):
        delta = LAYOUT['DELTA']
        self.assertEqual(delta % 16384, 0)
        first, second = sorted(LAYOUT['CODE'].values())
        self.assertLess(first[0]+first[1], second[0])
        self.assertGreaterEqual(first[0]+delta, 0x1038000)
        self.assertLess(second[0]+second[1]+delta, 0x12c6950)
        for off, size in (first, second):
            for point, expected in ((off-1, False), (off, True), (off+size-1, True), (off+size, False)):
                self.assertEqual(LAYOUT['moved'](point), expected)

    def test_adrp_signed_offset_and_destination_register(self):
        pc = 0xfffffe0009d5c710
        for inst, pages in ((0x90000010, 0), (0xb0000011, 1), (0xf0ffffe7, -1), (0xd0000003, 2)):
            dest = LAYOUT['rebase_page'](pc, inst, LAYOUT['DELTA'])
            self.assertEqual(dest & 0x9f00001f, inst & 0x9f00001f)
            self.assertEqual(LAYOUT['page'](pc+LAYOUT['DELTA'], dest), (pc & ~4095)+pages*4096)
        for delta in (1, -(1 << 32)):
            with self.assertRaises(ValueError):
                LAYOUT['rebase_page'](pc, 0x90000000, delta)

    def test_chains_preserve_flags_and_data_targets(self):
        base = 0xfffffe0007004000
        flags = (True, 57, True, 2)
        step = LAYOUT['DELTA']
        target = base+LAYOUT['CODE']['com.apple.kext.triggers'][0]+4
        class Image:
            def chained_sites(self):
                yield base+40, 1, target, *flags
                yield base+48, 2, base+120, *flags
        im = Image()
        im.base = base
        self.assertEqual(list(LAYOUT['targets'](im)), [(base+40, 1, target+step, *flags),
                                                       (base+48, 2, base+120, *flags)])
        im.chained_sites = lambda: [(target, 1, base+120, *flags)]
        with self.assertRaisesRegex(ValueError, 'chain stored'):
            list(LAYOUT['targets'](im))


if __name__ == '__main__':
    unittest.main()
