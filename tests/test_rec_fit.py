# SPDX-License-Identifier: MIT
"""FKI range scanner, EXTENTS1, xnu.ko feedback and real K27 hole reader."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
FIT=ROOT/'tools/boot-menu/memory/fit'
GEN=runpy.run_path(str(FIT/'project.py'))
BASE=runpy.run_path(str(ROOT/'tests/test_rec_extents.py'))


class Fill(unittest.TestCase):
    def test_ranges(self):
        root=ROOT/'out'
        root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            work=Path(tmp)/'project'
            print(GEN['project'](work))
            (work/'linux').mkdir()
            (work/'linux/sched').mkdir()
            for name in ['memory_hotplug.h','sched/signal.h','vmstat.h']:
                (work/'linux'/name).touch()
            (work/'guest.inc').write_text(BASE['GUEST']['guest_contract']())
            pre,marker,post=BASE['PRE'].partition('#include "fki_extents.h"')
            (work/'pre.inc').write_text(pre)
            (work/'guest-check.inc').write_text(marker+post+BASE['PEER'])
            sp.run([os.getenv('CC','cc'),'-std=c11','-Wall','-Wextra','-Werror',
                    '-O1','-fsanitize=address,undefined','-fno-sanitize-recover=all',
                    '-no-pie','-I',work,'-I',FIT,ROOT/'tests/rec_fit.c','-o',work/'check'],check=True)
            for sku,case in [(8,0),(12,0)]+[(16,n) for n in range(20)]:
                with self.subTest(sku=sku,case=case):
                    p=sp.run([work/'check',str(case),str(sku)],capture_output=True,text=True)
                    self.assertEqual(p.returncode,0,p.stderr[-1400:])
                    if case!=16:
                        self.assertIn('YUDI_FKI_EXTENTS1 stop=low',p.stderr)
                        self.assertIn('calls=11 oom=4 low=4 partial=3',p.stderr)
                        self.assertEqual(p.stderr.count('YUDI_FKI_FILL1'),1)
                    else:
                        self.assertNotIn('YUDI_FKI_FILL1',p.stderr)
                    print(case,p.stdout.strip())


if __name__=='__main__':
    unittest.main()
