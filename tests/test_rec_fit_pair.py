#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline acceptance with private, already-built REC files. Never contacts a device."""
import argparse
import json
from pathlib import Path
import runpy
import unittest

TOOLS=Path(__file__).resolve().parents[1]/'tools'
FIT=runpy.run_path(str(TOOLS/'boot-menu/memory/fit/pair.py'))
check_module=runpy.run_path(str(TOOLS/'prepare-kit.py'))['check_scan_module']


def table(root):
    modules=root/'installer/modules'
    out={s.split()[1]:s.split()[0].lower()
         for s in (modules/'Module.symvers').read_text().splitlines()}
    for row in (modules/'peers.versions').read_text().splitlines():
        crc,name=row.split()
        if name in out:
            raise ValueError('peer collision')
        out[name]=crc.lower()
    return out


class FitPair(unittest.TestCase):
    def test_imports_both_ways(self):
        old=control/'installer/rec-wlan/xnu.ko'
        new=work/'installer/rec-wlan/xnu.ko'
        prior,next_table=table(control),table(work)
        self.assertEqual(check_module(old,old,prior),104)
        self.assertEqual(check_module(old,old,next_table),104)
        self.assertEqual(check_module(old,new,next_table),105)
        self.assertEqual(set(next_table)-set(prior),{'fki_contig_fill'})
        with self.assertRaisesRegex(ValueError,'does not match'):
            check_module(old,new,prior)
        with self.assertRaisesRegex(ValueError,'does not match'):
            check_module(old,new,dict(next_table,fki_contig_fill='0x00000000'))

    def test_boot(self):
        old=profiles/'android.img'
        candidate=work/'pair/boot.img'
        report=json.loads((work/'pair/pair.json').read_text())
        self.assertEqual(FIT['sha'](candidate),report['boot'])
        self.assertNotEqual(FIT['sha'](old),report['boot'])
        self.assertEqual(FIT['sha'](old),report['control'])
        h,image,rd=FIT['parts'](candidate.read_bytes())
        h0,_,rd0=FIT['parts'](old.read_bytes())
        self.assertEqual(h[:8]+h[12:],h0[:8]+h0[12:])
        self.assertEqual(rd,rd0)
        self.assertEqual(FIT['sha256'](image).hexdigest(),FIT['IMAGE'])
        with self.assertRaisesRegex(ValueError,'zero-reservation'):
            FIT['parts']((profiles/'macos.img').read_bytes())

    def test_old_runtime_not_accepted(self):
        archive,=(control/'prepared').glob('kit-*.tar.gz')
        with self.assertRaisesRegex(ValueError,'wrong module pair'):
            FIT['delta'](archive,archive)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('profiles','control','work'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    profiles,control,work=args.profiles,args.control,args.work
    unittest.main(argv=['test_rec_fit_pair'],verbosity=2)
