# SPDX-License-Identifier: MIT
"""Compile the projected session allocator and feed it the paired k27 parser."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROJ = runpy.run_path(str(ROOT/'tools/boot-menu/memory/extents/project.py'))
GUEST = runpy.run_path(str(ROOT/'tests/test_fki_extents.py'))
SRC = (ROOT/'tests/fki_extents.c').read_text()
PRE = SRC[:SRC.index('static uint64_t initial,')]
PRE = PRE.replace('#include "fki_extents.h"', '#define pr_info(...) fprintf(stderr, __VA_ARGS__)\n#include "fki_extents.h"')
PEER = SRC[SRC.index('typedef uint64_t pmap_paddr_t;'):SRC.index('/* Accept the launcher')]
BODY = r'''
#include <stdlib.h>
static uint64_t remain = 12000*M;
static unsigned int issued, released, mode;
static struct fki_region live[1100];
static char *area;
static uint64_t yudi_host_free_bytes(void)
{
    if (mode == 5 && issued == 8+32+9) return GUARD-M;
    return remain;
}
static int fki_contig_alloc(uint64_t size, struct fki_region *p)
{
    uint64_t pa, va;
    unsigned step = mode == 1 ? 4 : 2;
    if (issued < 8) {
        assert(size == 512*M);
        pa = (1024 + 512*issued)*M;
        va = 512*issued*M;
    } else {
        if (size > step*M) return -ENOMEM;
        assert(size == step*M);
        unsigned j = issued - 8;
        if (mode == 4 && j == 32+17) return -ENOMEM;
        if (mode == 6 && j == 32+3) return -EIO;
        pa = (5120 + (j ^ 1U)*step)*M;
        if (mode == 1) pa += (j/16+1)*4*M;
        if (mode == 2) pa = (5120 + 4*j+2)*M;
        if (mode == 3) pa = (5120 + 4*j+(j<63 ? 2 : 0))*M;
        if (mode == 7 && j == 32+5) pa = 2050*M;
        if (mode == 8) pa += 16384*M;
        if (mode == 9) pa = (128+j*2)*M;
        if (mode == 10 && j == 31) pa++;
        va = (4096 + j*step)*M;
    }
    remain -= size;
    assert(++issued < 1100);
    *p = (struct fki_region){area+va,pa,size,(void *)(uintptr_t)(issued*8)};
    live[issued] = *p;
    return 0;
}
static void fki_contig_free(struct fki_region *p)
{
    unsigned i = (uintptr_t)p->handle/8;
    assert(i && i<=issued && live[i].va==p->va && live[i].pa==p->pa && live[i].size==p->size);
    live[i].va = NULL;
    ++released;
    remain += p->size;
}
int main(int argc, char **argv)
{
    assert(argc == 2);
    mode = atoi(argv[1]);
    area = mmap(NULL, 8192*M, PROT_NONE, MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE, -1, 0);
    assert(area != MAP_FAILED);
    assert(!yudi_ram_alloc(&ram,BOOT,3072*M,(mode == 11 ? 6080 : 6016)*M,GUARD));
    assert(ram.runs[0].pa==1024*M && ram.runs[0].size==512*M);
    assert(issued-released==ram.nr && remain+ram.owned==12000*M);
    for (unsigned i=0; i<ram.nr; ++i) {
        const struct fki_region *p = &ram.runs[i];
        unsigned id = (uintptr_t)p->handle/8;
        assert(live[id].va && yudi_ram_va(&ram,p->pa,p->size)==live[id].va);
        assert(!yudi_ram_va(&ram,p->pa+p->size-16384,32768));
    }
    check_layout();
    printf("%u %u %llu %u\n",ram.nr,ram.gaps,(unsigned long long)(ram.owned/M),released);
    yudi_ram_release(&ram);
    assert(issued==released && remain==12000*M && !ram.nr && !ram.gaps && !ram.span && !ram.owned);
    assert(!munmap(area,8192*M));
    return 0;
}
'''


class Extents(unittest.TestCase):
    @unittest.skipUnless(shutil.which('aarch64-linux-gnu-gcc'), 'needs aarch64-linux-gnu-gcc')
    def test_arm64_stack(self):
        out = ROOT/'out'
        out.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as d:
            work = Path(d)/'candidate'
            PROJ['project'](work)
            src = r"""
#include <stddef.h>
#include <errno.h>
#include "fki.h"
extern uint64_t yudi_host_free_bytes(void);
extern void pr_info(const char *, ...);
#include "fki_extents.h"
static struct yudi_ram guest;
int simulate(uint64_t boot, uint64_t min_ram, uint64_t target, uint64_t guard)
{
    return yudi_ram_alloc(&guest, boot, min_ram, target, guard);
}
"""
            sp.run(['aarch64-linux-gnu-gcc', '-I', ROOT/'source/xnulinux/fki-ko',
                    '-std=gnu11', '-O2', '-Wframe-larger-than=2048', '-Werror', '-ffreestanding',
                    '-fstack-usage', '-c', '-x', 'c', '-', '-o', 'arm.o'], cwd=work,
                   input=src, text=True, check=True)
            rows = (work/'arm.su').read_text()
            print(rows)
            self.assertIn('simulate', rows)
            print(sp.check_output(['aarch64-linux-gnu-size','arm.o'],cwd=work,text=True))

    def test_groups(self):
        out = ROOT/'out'
        out.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as d:
            work = Path(d)/'candidate'
            print(PROJ['project'](work))
            (work/'guest.inc').write_text(GUEST['guest_contract']())
            sp.run([os.getenv('CC', 'cc'), '-O1', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie',
                    '-x', 'c', '-', '-o', 'extent'], cwd=work, check=True, text=True, input=PRE+PEER+BODY)
            expected = [(1032,0,6144,0,'goal'), (520,32,6144,0,'goal'),
                        (40,32,4160,32,'holes'), (72,63,4224,32,'holes'),
                        (40,0,4160,17,'oom2'), (40,0,4160,9,'post_guard'),
                        (40,0,4160,3,'error'), (40,0,4160,6,'invalid'),
                        (8,0,4096,32,'layout'), (8,0,4096,5,'low'),
                        (8,0,4096,32,'invalid'), (1032,0,6144,0,'limit')]
            for i, (*values, stop) in enumerate(expected):
                with self.subTest(case=i):
                    proc = sp.run([work/'extent',str(i)], text=True, capture_output=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(list(map(int,proc.stdout.split())), values)
                    self.assertIn('YUDI_FKI_EXTENTS1 stop='+stop+' ',proc.stderr)
                    print(i,proc.stderr.splitlines()[-1])


if __name__ == '__main__':
    unittest.main()
