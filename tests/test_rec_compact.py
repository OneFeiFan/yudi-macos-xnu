#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Test only the 12 GiB overlay, the edge of the reference envelope and small tails."""
from pathlib import Path
import os
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'out/rec-compact-1228'
MENU = ROOT/'tools/boot-menu'
PLAN = runpy.run_path(str(MENU/'rec-compact/plan.py'))
FIT = runpy.run_path(str(MENU/'memory/fit/project.py'))
F = runpy.run_path(str(ROOT/'tests/test_rec_extents.py'))
K = 1024
G = K*K


class Compact(unittest.TestCase):
    def setUp(self):
        OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = TemporaryDirectory(dir=OUT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_in_memory_projection(self):
        root = self.root
        p = root/'proc'
        p.mkdir()
        (p/'cmdline').write_text('console=tty0\n')
        (p/'stat').write_text(''.join(f'cpu{n} 0\n' for n in range(8)))
        for key in ('carve_mb','reserve_mb','mapped_carve_size'):
            (root/key).write_text('0\n')
        budget, guard, _ = PLAN['PROFILE']['inputs']()
        def replay(code):
            script = ('set -eu\nfail(){ exit 1; }\n'+budget+'\nset -- desktop\n'
                      'yudi_fki_budget "$1" proc .\n'+code.replace('/proc/', 'proc/')+
                      '\necho "$host_guard $rec_goal $ram"\n')
            result = subprocess.run(['sh'], cwd=root, input=script, text=True,
                                    capture_output=True, timeout=3)
            self.assertIn(result.returncode, (0,1))
            if result.returncode:
                self.assertIn('FKI_BUDGET ', result.stdout)
                return None
            h, g, r = map(int, result.stdout.splitlines()[-1].split())
            self.assertEqual(r+64, g)
            self.assertGreaterEqual(h, 4096)
            self.assertGreaterEqual(h, (cma+1023)//1024+3072)
            self.assertLessEqual((h+256+g)*K, free)
            return g
        first = PLAN['BASE'] + 3328*K
        cma_edge = PLAN['CMA']
        cases = [(11520*K, first, cma_edge, 3328, 3328),
                 (11520*K, first, cma_edge+1, 3328, None),
                 (11520*K, first-1, 0, 3328, None),
                 (11520*K, first, 0, 3328, 3328),
                 (11520*K, 9000*K, 0, 4608, 4352),
                 (11520*K, 9000*K, 1536*K, 4096, 3328),
                 (11520*K, 7680*K, 0, 3328, None),
                 (11686892, 8899352, 677152, 4096, 4096),
                 (15881196, 13093656, 677152, 8192, 8192),
                 (8*G, 8100*K, 0, None, None)]
        for total, free, cma, old, new in cases:
            with self.subTest(total=total, free=free, cma=cma):
                (p/'meminfo').write_text(f'MemTotal: {total} kB\nMemFree: {free} kB\nCmaFree: {cma} kB\n')
                if total > 8*G:
                    self.assertEqual(replay(guard), old)
                self.assertEqual(replay(PLAN['project']()), new)
                comparison = PLAN['compare'](total, free, cma)
                for key, expected in (('profile',old), ('compact',new)):
                    self.assertEqual((comparison[key] or {}).get('goal_mib'), expected)
                if new and total <= 12*G:
                    self.assertGreaterEqual(comparison['compact']['retained_kib'], PLAN['BASE'])
                    self.assertGreaterEqual(comparison['compact']['retained_excluding_cma_kib'],
                                            PLAN['ORDINARY'])
                print('total/free/CMA KiB, old/new MiB', total, free, cma, old, new)

    def test_tails_and_failure_release(self):
        work = self.root/'projection'
        print(FIT['project'](work))
        (work/'guest.inc').write_text(F['GUEST']['guest_contract']())
        # Use the paired loader, K27 parser and the existing nonresident FKI mock.
        src = F['SRC'].split('/* Accept the launcher')[0]
        src = src.replace('#include "fki_extents.h"', '''
#define pr_info(...) fprintf(stderr,__VA_ARGS__)
static int fki_contig_fill(fki_u64 first,fki_u64 last,fki_u64 reserve,struct fki_region *p)
{
    (void)first; (void)last; (void)reserve; (void)p;
    abort(); /* No case here is allowed to rely on an extra fill pass. */
}
#include "fki_extents.h"''').replace('#define BOOT (128 * M)', '#define BOOT 94846976ULL')
        src = src.replace('#define GUARD (1024 * M)', '#define GUARD (4096 * M)')
        src = src.replace('#include <assert.h>', '#include <assert.h>\n#include <stdlib.h>')
        src += (ROOT/'tests/test_rec_compact_cases.c').read_text()
        (work/'test.c').write_text(src)
        subprocess.run([os.getenv('CC','cc'), '-std=c11','-Wall','-Wextra','-Werror','-O1',
                        '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                        'test.c','-o','test'], cwd=work, check=True)
        subprocess.run(['./test'], cwd=work, timeout=15, check=True)


if __name__ == '__main__':
    unittest.main()
