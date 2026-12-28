# SPDX-License-Identifier: MIT
"""Detect an old, mixed or partial receipt before claiming a FIT1 boot."""
from pathlib import Path
import runpy
import unittest

ROOT=Path(__file__).resolve().parents[1]
F=runpy.run_path(str(ROOT/'tests/test_rec_fit_read.py'))
R=runpy.run_path(str(ROOT/'tools/boot-menu/memory/fit/start/read.py'))
K=R['K']
S=F['BOOT']['SESSION']
PROOF=f"YUDI_FIT_PAIR_OK slot=_a kernel={K['BUILD_ID']} boot={K['BOOT'][:16]} module={K['MODULE'][:16]}"
LOG=F['LAUNCH'].replace('FKI_BUDGET',PROOF+'\nFKI_BUDGET')
PROFILE=(94846976,8)


class Receipt(unittest.TestCase):
    def test_match(self):
        for size in (0,64,2880):
            r=R['read'](LOG,F['fixture'](size),PROFILE,S)
            self.assertEqual(r['status'],'paired')
            self.assertEqual(r['fit_pair']['slot'],'_a')
            self.assertEqual(r['guest_mib'],7616+size)
            self.assertIsNone(r['verified_gain_mib'])
        half=F['fixture'](0).split('[ 156.')[0]
        self.assertEqual(R['read'](LOG,half,PROFILE,S)['status'],'guest_unconfirmed')

    def test_unmatched(self):
        kernel=F['fixture'](64)
        for launch in (F['LAUNCH'],PROOF+'\n'+F['LAUNCH'],LOG+PROOF+'\n',
                       LOG.replace('_a kernel','_c kernel'),LOG.replace(K['BUILD_ID'],'1'*40),
                       LOG.replace(K['BOOT'][:16],'0'*16),LOG.replace(K['MODULE'][:16],'1'*16),
                       LOG+'BOOT_PRECONDITION_FAILED\n',F['LAUNCH']+PROOF+'\n'):
            with self.assertRaises(ValueError):
                R['read'](launch,kernel,PROFILE,S)
        for tag in (None,S+'2'):
            with self.assertRaises(ValueError):
                R['read'](LOG,kernel,PROFILE,tag)


if __name__=='__main__':
    unittest.main()
