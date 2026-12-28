# SPDX-License-Identifier: MIT
"""Pair real projected C summaries with synthetic monotonic guest receipts."""
import json
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

P = Path(__file__).resolve()
FIX = runpy.run_path(str(P.with_name('test_rec_extents.py')))
BASE = runpy.run_path(str(P.with_name('test_rec_fki_end.py')))
READ = runpy.run_path(str(FIX['PROJ']['HERE']/'read.py'))
TAG = BASE['SESSION']
PROFILE = (128 << 20, 8)


def boot(free_mib, target):
    return f"""BOOT_START mode=desktop boot_id={BASE['BOOT']}
FKI_BUDGET total_kb=8388608 free_kb={free_mib*1024} host_guard_mb=1024 ram_min_mb=3072 ram_mb={free_mib-1536}
FKI_REC boot_bytes={128<<20} margin_mb=256 ram_mb={target}
FKI_REC_CPU cpus=8 cpu_first=0
BOOT_INSMOD disk=/fixture ram_mb={target} shared_copy_only=1
"""


def kernel(rows, nr, owned, span):
    return BASE['MARK'] + f"""[ 120.010000] {rows[0]}
[ 120.020000] {rows[1]}
[ 120.020010] fki: xnu: FKI runs {nr:#018x}
[ 120.020011] fki: xnu: FKI owned {owned:#018x}
[ 120.020012] fki: xnu: FKI span {span:#018x}
[ 162.000000] fki: darwin console: F8_RAM_BYTES {owned}
[ 162.200000] fki: darwin console: F8_CPU 8
"""


class ReadExtents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs = []
        out = FIX['ROOT']/'out'
        out.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as d:
            work = Path(d)/'candidate'
            FIX['PROJ']['project'](work)
            (work/'guest.inc').write_text(FIX['GUEST']['guest_contract']())
            body = FIX['BODY'].replace('mode = atoi(argv[1]);',
                    'mode = atoi(argv[1]); remain = (mode == 11 ? 7616 : 7424)*M;')
            body = body.replace('remain = 12000*M;', 'remain;').replace('12000*M', '((mode == 11 ? 7616 : 7424)*M)')
            body = body.replace('    check_layout();',
                                '    printf("%llu ", (unsigned long long)ram.span);')
            sp.run(['cc','-std=c11','-O1','-x','c','-','-o','emit'],input=FIX['PRE']+FIX['PEER']+body,
                   cwd=work, text=True, check=True)
            for i in range(12):
                p = sp.run([work/'emit',str(i)],capture_output=True,text=True,check=True)
                span,nr,_,owned,_ = map(int,p.stdout.split())
                a = boot(7616,6080) if i == 11 else boot(7424,6016)
                cls.pairs.append((a,kernel(p.stderr.splitlines(),nr,owned<<20,span)))

    def test_round_trip(self):
        gains = (2048,2048,64,128,64,64,64,64,0,0,0,2048)
        for i, (a,k) in enumerate(self.pairs):
            with self.subTest(case=i):
                old = self.pairs[0][1].replace(TAG,TAG+'8')
                result = READ['analyze'](a,old+k,PROFILE,TAG)
                self.assertEqual(result['status'],'paired')
                self.assertEqual(result['guest_mib'],4096+gains[i])
                self.assertEqual(result['extents']['added_mib'],gains[i])
                self.assertNotIn(TAG,json.dumps(result))
                self.assertIsNone(result['verified_gain_mib'])
        a,k = self.pairs[0]
        self.assertEqual(READ['analyze'](a,k.split('[ 162.')[0],PROFILE,TAG)['status'],'guest_unconfirmed')

    def test_reject_invalid(self):
        for i,old,new in [(0,'calls=1028','calls=1027'), (0,'n2=1024','n2=1023'),
                          (0,'n2=1024','n2=1024 extra=1'),(0,'gaps=0','gaps=1'),
                          (0,'nr=1032','nr=1033'),(0,'low=0','low=5'),(0,'stop=goal','stop=oom2'),
                          (0,'120.020000','120.000000'),(0,'F8_CPU 8','F7_CPU 8'),
                          (0,'RAM_BYTES 6442450944','RAM_BYTES 4294967296'),
                          (1,'gaps=32','gaps=0'),(2,'gaps=32','gaps=31'),
                          (3,'gaps=63','gaps=64'),(4,'stop=oom2','stop=error'),
                          (5,'partial=9','partial=8'),(6,'low=0','low=1'),
                          (7,'stop=invalid','stop=holes'),(9,'stop=low','stop=layout'),
                          (10,'stop=invalid','stop=limit'),(11,'stop=limit','stop=slots')]:
            with self.subTest(case=i,field=old):
                a,k = self.pairs[i]
                self.assertIn(old,k)
                with self.assertRaises(ValueError):
                    READ['analyze'](a,k.replace(old,new),PROFILE,TAG)

    def test_no_fallback(self):
        a,k = self.pairs[0]
        main = ('YUDI_FKI_END1 stop=goal rc=0 goal_mib=6144 held_mib=6144 nr=12 '
                'min_free_kib=1310720 guard_kib=1048576 reject_kib=0 gap_kib=0 proposed_kib=0 '
                's512=12/12/0 s256=0/0/0 s128=0/0/0 s64=0/0/0')
        log = kernel((main,''),12,6144<<20,6144<<20)
        log = log.replace('[ 120.020000] '+chr(10),'')
        self.assertIsNone(READ['analyze'](a,log,PROFILE,TAG)['extents'])
        with self.assertRaises(ValueError):
            READ['analyze'](a,log+k.splitlines()[2],PROFILE,TAG)
        failed = main.replace('stop=goal rc=0','stop=allocator rc=-5').replace(
            'held_mib=6144 nr=12','held_mib=4096 nr=8').replace('s512=12/12/0','s512=9/8/0')
        fail_log = BASE['MARK']+'[ 120.010000] '+failed
        failure = READ['analyze'](a,fail_log,PROFILE,TAG)
        self.assertEqual(failure['status'],'allocation_failed')
        self.assertFalse(failure['release_confirmed'])

    def test_cross_session_and_tail(self):
        a,k = self.pairs[0]
        row = k.splitlines()[2]
        for x,y in [(a,k.replace(row,'')),(a,k+row),(a,k+row.replace('EXTENTS1','TAIL1')),
                    (a,k.replace(TAG,TAG+'0')),(a+self.pairs[2][1].splitlines()[2],k),
                    (a,k.replace('YUDI_FKI_EXTENTS1','YUDI_FKI_TAIL1'))]:
            with self.assertRaises(ValueError):
                READ['analyze'](x,y,PROFILE,TAG)
        # One group combining all five monotone bins is possible. A drop
        # to 2 MiB after only three ENOMEMs is not.
        mixed = ('YUDI_FKI_EXTENTS1 stop=guard base_mib=4096 base_nr=8 final_mib=4160 nr=14 '
                 'calls=10 oom=4 low=0 partial=0 n32=1 n16=1 n8=1 n4=1 n2=2 gaps=0')
        log = kernel((k.splitlines()[1].split('] ')[1],mixed),14,4160<<20,4160<<20)
        self.assertEqual(READ['analyze'](a,log,PROFILE,TAG)['guest_mib'],4160)
        with self.assertRaises(ValueError):
            READ['analyze'](a,log.replace('calls=10 oom=4','calls=9 oom=3'),PROFILE,TAG)


if __name__ == '__main__':
    unittest.main()
