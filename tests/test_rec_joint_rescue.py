#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the next REC projection without private inputs or tablet access."""
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
RESCUE=ROOT/'tools/boot-menu/joint-day/rescue'
API=runpy.run_path(str(RESCUE/'bundle.py'))
FIX=runpy.run_path(str(ROOT/'tests/test_rec_restore_safety.py'))
CODE=API['project']()
SELECT=CODE['next-rec/select-kit.sh'].decode()
BLOCKED=API['REJECT']


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        box=TemporaryDirectory()
        cls.addClassCleanup(box.cleanup)
        cls.root=Path(box.name)
        (cls.root/'yudi-once.hpp').write_bytes(CODE['next-rec/yudi-once.hpp'])
        (cls.root/'pick.hpp').write_bytes((API['MENU']/'files/pick.hpp').read_bytes())
        cls.binary=cls.root/'review'
        sp.run(['c++','-std=c++14','-Wall','-Wextra','-Werror','-I',cls.root,
                '-x','c++','-','-o',cls.binary],check=True,text=True,input="""
#include "yudi-once.hpp"
#include <cstdio>
int main(int argc,char**argv) {
    if(argc!=2) return 2;
    const auto r=yudi::review(argv[1]);
    if(r.valid()) puts(r.previous.c_str());
}
""")
        sp.run(['sh','-n'],input=SELECT,check=True,text=True)
        sp.run(['sh','-n',RESCUE/'protect.sh'],check=True)

    def setUp(self):
        self.kit=FIX['Selection']()
        self.kit.temp=self.root
        self.addCleanup(self.kit.doCleanups)
        self.kit.setUp()
        self.kit.code=SELECT

    def test_review_uses_full_digest(self):
        k=self.kit
        for sha in BLOCKED:
            with self.subTest(sha=sha[:8]):
                k.first.write_text(FIX['config'](sha))
                self.assertEqual(sp.check_output([self.binary,k.root]),b'')
                near=sha[:-1]+('a' if sha[-1]!='a' else 'b')
                k.first.write_text(FIX['config'](near))
                self.assertEqual(sp.check_output([self.binary,k.root],text=True).strip(),near)
        k.first.unlink()
        self.assertEqual(sp.check_output([self.binary,k.root]),b'')

    def test_android_and_direct_refusals(self):
        k=self.kit
        for sha in BLOCKED:
            with self.subTest(sha=sha[:8]):
                target=k.bad if sha==BLOCKED[0] else sha
                k.first.write_text(FIX['config'](target))
                self.assertIn('known-failed-launcher',k.refuse('select',target))
                self.assertIn('known-failed-launcher',k.refuse('restore',k.cur,SERVICE='stopped'))
                self.assertEqual(k.first.read_text(),FIX['config'](target))

    def test_old_swipe_cannot_apply_any_rejected_id(self):
        k=self.kit
        for sha in BLOCKED:
            # Give each policy entry in turn the genuine digest of the negative
            # fixture. Keep the literal legacy rescue branch outside this test.
            k.code=SELECT
            if sha!=BLOCKED[0]:
                k.code=k.code.replace(BLOCKED[0]+') return 0','f'*64+') return 0').replace(sha,k.bad)
            self.assertIn('known-failed-launcher',k.refuse('restore-reviewed',k.cur,k.bad))
            k.original_edges()

    def test_ordinary_rollback(self):
        k=self.kit
        k.ok('select',k.good)
        k.ok('restore-reviewed',k.good,k.cur)
        self.assertEqual(k.active.read_text(),FIX['config'](k.cur))


if __name__=='__main__':
    unittest.main()
