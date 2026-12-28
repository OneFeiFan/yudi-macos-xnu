#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only offline checks of the finalized family pair. No extraction or boot."""
import os
from pathlib import Path
import runpy
import unittest

ROOT=Path(__file__).resolve().parents[1]
API=runpy.run_path(str(ROOT/'tools/boot-menu/storage/first/bind.py'))
OLD='fd25f84d'
IMAGE=API['IMAGE_SHA']


@unittest.skipUnless(os.getenv('REC_FIRST_FINAL') and os.getenv('REC_FIRST_ORIGINAL'),
                     'requires the trusted local recovery build and previous private kits')
class Final(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=Path(os.environ['REC_FIRST_FINAL']).absolute()
        cls.old=Path(os.environ['REC_FIRST_ORIGINAL']).absolute()
        cls.kit=cls.root/'installer'

    def test_module_selection(self):
        API['original'](self.old/'candidate/installer',OLD)
        API['original'](self.old/'installer','4f7b4bfc')
        with self.assertRaisesRegex(ValueError,'wrong original installer'):
            API['original'](self.old/'installer',OLD)
        self.assertEqual(API['digest'](self.kit/API['MODULE']),API['BASES'][OLD][1])

    def test_new_image_refuses_previous_runtime(self):
        self.assertEqual(API['digest'](self.root/'image/recovery.img'),IMAGE)
        self.assertEqual(API['digest'](self.kit/'SHA256SUMS'),
                         '1d4d50f390241bb7f69cf254c9bf5eef55b8726beda5e87cff081ac30f69349b')
        runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](self.kit)
        local=runpy.run_path(str(self.kit/API['PANEL']/'rec-local.py'))
        with self.assertRaisesRegex(ValueError,'unpaired file session'):
            local['check_pair'](self.root/'image',self.old/'candidate/prepared')

    def test_eight_core(self):
        api=runpy.run_path(str(ROOT/'tools/boot-menu/rec-memory.py'))
        archive=self.root/'prepared/kit-ee622f63c85f22ac.tar.gz'
        self.assertEqual(api['boot_profile'](archive)[1],8)


if __name__=='__main__':
    unittest.main()
