# SPDX-License-Identifier: MIT
"""Extend the recorded low-stop shape with synthetic host and guest responses."""
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIT = ROOT/'tools/boot-menu/memory/fit'
READ = runpy.run_path(str(FIT/'read.py'))
BOOT = runpy.run_path(str(ROOT/'tests/test_rec_fki_end.py'))
LAUNCH = f"""BOOT_START mode=desktop boot_id={BOOT['BOOT']}
FKI_BUDGET total_kb=15881200 free_kb=13268276 host_guard_mb=1984 ram_min_mb=3072 ram_mb=10432
FKI_REC boot_bytes=94846976 margin_mb=256 ram_mb=10432
FKI_REC_CPU cpus=8 cpu_first=0
BOOT_INSMOD disk=/fixture ram_mb=10432 shared_copy_only=1
"""
CONTROL = BOOT['MARK']+"""[ 120.010000] YUDI_FKI_END1 stop=oom64 rc=0 goal_mib=10496 held_mib=7616 nr=17 min_free_kib=5389968 guard_kib=2031616 reject_kib=0 gap_kib=0 proposed_kib=0 s512=15/14/1 s256=2/1/1 s128=2/1/1 s64=2/1/1
[ 120.020000] YUDI_FKI_EXTENTS1 stop=low base_mib=7616 base_nr=17 final_mib=7616 nr=17 calls=11 oom=4 low=4 partial=3 n32=0 n16=0 n8=0 n4=0 n2=0 gaps=1
"""


def fixture(added,early=False):
    n=added//64
    lines=[f'[ 121.{i:06}] YUDI_FKI_FIT1 rc=0 steps=18 invalid=1 excluded=1 busy=0 tries=1 reclaimed=35 migrated=2\n'
           for i in range(n)]
    reason='goal'
    rc=0
    if added<2880:
        reason='host'
        rc=-28 if early else -12
        if not early:
            lines.append('[ 122.000000] YUDI_FKI_FIT1 rc=-12 steps=22 invalid=0 excluded=20 busy=2 tries=0 reclaimed=0 migrated=0\n')
    total=7616+added
    return CONTROL+''.join(lines)+f"""[ 123.000000] YUDI_FKI_FILL1 stop={reason} rc={rc} calls={n+int(rc!=0)} base_mib=7616 final_mib={total} nr={17+n} gaps={int(n==0)}
[ 124.000000] fki: xnu: FKI runs {17+n:#018x}
[ 124.000001] fki: xnu: FKI owned {total<<20:#018x}
[ 124.000002] fki: xnu: FKI span {max(total,7680)<<20:#018x}
[ 156.000000] fki: darwin console: Fx_RAM_BYTES {total<<20}
[ 156.000001] fki: darwin console: Fx_CPU 8
"""


def read(log):
    return READ['BASE']['analyze'](LAUNCH,log,(94846976,8),BOOT['SESSION'],read_fill=READ['read'])


class Trace(unittest.TestCase):
    def test_offline(self):
        for added in [0,64,128,2880]:
            r=read(fixture(added))
            self.assertEqual(r['guest_mib'],7616+added)
            self.assertIsNone(r['verified_gain_mib'])
            self.assertEqual(r['status'],'paired')
            self.assertEqual(r['fill']['migrated_pages'],added//64*2)
            self.assertEqual(r['extents']['added_mib'],0)
            self.assertEqual(r['fill']['added_mib'],added)
        self.assertEqual(read(fixture(64,True))['fill']['rc'],-28)

    def test_errors(self):
        log=fixture(64)
        for find,repl in (('rc=-12','rc=0'),('FILL1','FILL2'),('123.000000','124.010000'),
                          ('Fx_CPU 8','Fx_CPU 4'),('tries=1','tries=9'),('steps=18','steps=2'),
                          ('base_mib=7616 final','base_mib=7600 final'),('gaps=0','gaps=3'),
                          ('calls=2','calls=1'),('FIT1 rc=0','OTHER rc=0'),
                          ('nr=18','nr=19'),('121.000000','120.000001'),
                          (' 8053063680',' 7985954816')):
            with self.subTest(find=find):
                self.assertIn(find,log)
                with self.assertRaises(ValueError):
                    read(log.replace(find,repl))
        with self.assertRaises(ValueError):
            READ['BASE']['analyze'](LAUNCH,log,(94846976,8),BOOT['SESSION'])


if __name__=='__main__':
    unittest.main()
