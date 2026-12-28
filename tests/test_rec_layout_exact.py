# SPDX-License-Identifier: MIT
"""Offline owner/provider integration. The only Linux pages used here are synthetic."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = runpy.run_path(str(ROOT/'tests/test_rec_extents.py'))
PROJ = runpy.run_path(str(ROOT/'tools/boot-menu/memory/layout/project.py'))
PRE = BASE['PRE'].replace('#include "fki_extents.h"', r'''
#include <stdlib.h>
#define pr_err(...) abort()
typedef unsigned int gfp_t;
#define PAGE_SHIFT 12
#define MAX_ORDER 11
#define __GFP_ZERO 1U
#define __GFP_ZEROTAGS 2U
#define __GFP_NOWARN 4U
#define __GFP_NOMEMALLOC 8U
static void *alloc_pages_exact(uint64_t, gfp_t);
static void free_pages_exact(void *, uint64_t);
static uint64_t virt_to_phys(void *);
#include "fki_extents.h"
''')

BODY = r'''
#define INITIAL (7200*M)
static char *area;
static unsigned base, done, calls, got, dropped, mode, had_oom2, checks;
static uint64_t remain, len[40];

static uint64_t yudi_host_free_bytes(void)
{
    if (mode==4 && got==3) return GUARD-M;
    if (mode==9 && had_oom2) return GUARD+32*M;
    if (mode==11 && got==20 && ++checks==2) return GUARD-M;
    return remain;
}
static int fki_contig_alloc(uint64_t size, struct fki_region *p)
{
    if (base==8) {
        if (size==2*M) ++had_oom2;
        return -ENOMEM;
    }
    assert(size==512*M);
    *p = (struct fki_region){area+base*size,1024*M+base*size,size,(void *)(uintptr_t)((base+1)*8)};
    ++base;
    remain -= size;
    return 0;
}
static void fki_contig_free(struct fki_region *p)
{
    assert(done<base && p->size==512*M && p->va==area+(base-done-1)*p->size);
    assert((uintptr_t)p->handle==(base-done)*8);
    remain += p->size;
    ++done;
}
static void *alloc_pages_exact(uint64_t bytes,gfp_t flags)
{
    assert(++calls<=42 && had_oom2==1 && base==8 && !done);
    assert(flags==15U && (bytes==4*M || bytes==2*M));
    assert(remain>=GUARD+bytes);
    if (mode==3 && got==8) return NULL;
    if (bytes==4*M && (mode==1 || (mode==2 && got==7))) return NULL;
    assert(got<40 && !len[got]);
    remain -= bytes;
    len[got] = bytes;
    return area+(4096+4*got++)*M;
}
static unsigned slot(void *va)
{
    unsigned id=((char *)va-area-4096*M)/(4*M);
    assert(id<got && va==area+(4096+4*id)*M && len[id]);
    return id;
}
static uint64_t virt_to_phys(void *va)
{
    unsigned i=slot(va);
    switch (mode) {
    case 1: return i<8 ? (6200+i*8)*M : (5120+2*(i-8))*M;
    case 2: return (5128+(i<7?4*i:28+2*(i-7)))*M;
    case 5: return (128+i*4)*M;
    case 6: return (20000+i*4)*M;
    case 7: return (5120+4*i)*M+(i==10);
    case 8: return (5120+4*(i==5?0:i))*M;
    default: return i<4 ? (6200+i*8)*M : (5120+4*(i-4))*M;
    }
}
static void free_pages_exact(void *va,uint64_t bytes)
{
    unsigned i=slot(va);
    assert(len[i]==bytes);
    len[i]=0;
    remain += bytes;
    ++dropped;
}
int main(void)
{
    area=mmap(NULL,8192*M,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE,-1,0);
    assert(area!=MAP_FAILED);
    for (mode=0; mode<=11; ++mode) {
        unsigned accepted=mode<=2, n4=0, n2=0;
        base=done=calls=got=dropped=had_oom2=checks=0;
        remain=INITIAL;
        assert(!yudi_ram_alloc(&ram,BOOT,3072*M,(mode==10?3968:4032)*M,GUARD));
        assert(base==8 && !done && had_oom2==(mode!=10));
        assert(ram.owned==(4096+64*accepted)*M && ram.gaps==(mode==2));
        assert(remain+ram.owned==INITIAL && ram.nr==8+got-dropped);
        for (unsigned i=8; i<ram.nr; ++i) {
            struct fki_region *p=&ram.runs[i];
            unsigned j=slot(p->va);
            assert(p->handle==&yudi_exact_pool[j] && len[j]==p->size && p->pa==virt_to_phys(p->va));
            assert(yudi_ram_va(&ram,p->pa,p->size)==p->va);
            if (p->size==4*M) ++n4; else ++n2;
        }
        if (mode==0) assert(n4==16 && !n2 && got==20 && calls==20);
        if (mode==1) assert(!n4 && n2==32 && got==40 && calls==41);
        if (mode==2) assert(n4==7 && n2==18 && got==33 && calls==34);
        if (mode==3) assert(calls==10 && got==8);
        if (mode==4) assert(calls==3);
        if (mode==9 || mode==10) assert(!calls);
        if (mode==11) assert(checks==2);
        if (accepted) check_layout();
        printf("%u %u %u %u %u\n", mode, calls, got, n4, n2);
        yudi_ram_release(&ram);
        yudi_ram_release(&ram);
        assert(done==8 && dropped==got && remain==INITIAL);
        assert(!ram.nr && !ram.owned && !ram.span && !ram.gaps);
        for (unsigned j=0;j<40;++j) assert(!len[j] && !yudi_exact_pool[j].va);
    }
    assert(!munmap(area,8192*M));
    return 0;
}
'''



HOLES = r'''
static char *area;
static unsigned base, done, released, calls, found, returning, cleaned;
static uint64_t initial=7200*M, remain=7200*M;
static struct fki_region old[72];
static uint64_t yudi_host_free_bytes(void) { return remain; }
static int fki_contig_alloc(uint64_t size, struct fki_region *p)
{
    if (base>=8 && size>2*M) return -ENOMEM;
    assert(base<72);
    if (base<8) assert(size==512*M);
    else assert(size==2*M);
    uint64_t pa=base<8 ? (1024+512*base)*M : (5122+4*(base-8))*M;
    *p=(struct fki_region){area+(pa-1024*M),pa,size,(void *)(uintptr_t)((base+1)*8)};
    old[base++]=*p;
    remain -= size;
    return 0;
}
static void fki_contig_free(struct fki_region *p)
{
    unsigned id=(uintptr_t)p->handle/8 - 1;
    assert(id<base && old[id].va && old[id].va==p->va && old[id].pa==p->pa && old[id].size==p->size);
    if (id>=40) {
        assert(!calls && !returning);
        ++released;
    } else {
        assert(returning);
        ++done;
    }
    old[id].va=NULL;
    remain+=p->size;
}
static int alive[40];
static void *alloc_pages_exact(uint64_t bytes,gfp_t flags)
{
    assert(flags==15U && base==72 && released==32 && !done);
    assert(++calls<=41);
    if (calls==1) { assert(bytes==4*M);return NULL; }
    assert(found<40 && bytes==2*M && !alive[found]);
    alive[found]=1;
    remain-=bytes;
    return area+(4608+2*found++)*M;
}
static unsigned idx(void *va)
{
    unsigned i=((char *)va-area-4608*M)/(2*M);
    assert(i<found && va==area+(4608+2*i)*M && alive[i]);
    return i;
}
static uint64_t virt_to_phys(void *va)
{
    unsigned i=idx(va);
    return i<8 ? (6400+4*i)*M : (5120+4*(i-8))*M;
}
static void free_pages_exact(void *va,uint64_t bytes)
{
    unsigned i=idx(va);
    assert(bytes==2*M && (i<8)==!returning);
    alive[i]=0;
    remain+=bytes;
    ++cleaned;
}
int main(void)
{
    area=mmap(NULL,8192*M,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE,-1,0);
    assert(area!=MAP_FAILED);
    assert(!yudi_ram_alloc(&ram,BOOT,3072*M,4096*M,GUARD));
    assert(released==32 && cleaned==8 && calls==41 && found==40 && !done);
    assert(ram.owned==4224*M && !ram.gaps && ram.nr==72 && remain+ram.owned==initial);
    check_layout();
    returning=1;
    yudi_ram_release(&ram);
    assert(done==40 && cleaned==40 && remain==initial && !ram.nr && !ram.owned);
    assert(!munmap(area,8192*M));
    return 0;
}
'''


class LayoutExact(unittest.TestCase):
    def replay(self, body):
        out = ROOT/'out/rec-layout-1228'
        out.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as td:
            work=Path(td)/'projection'
            print(PROJ['project'](work), flush=True)
            (work/'guest.inc').write_text(BASE['GUEST']['guest_contract']())
            sp.run([os.getenv('CC','cc'),'-O1','-std=c11','-Wall','-Wextra','-Werror',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-x','c','-','-o','test'],cwd=work,check=True,text=True,input=PRE+BASE['PEER']+body)
            p=sp.run([work/'test'],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            return p

    def test_holes(self):
        p=self.replay(HOLES)
        self.assertIn('YUDI_FKI_EXTENTS1 stop=holes ',p.stderr)
        self.assertIn('YUDI_FKI_LAYOUT1 stop=accepted ',p.stderr)
        self.assertIn('base_nr=40 nr=72 base_gaps=32 gaps=0',p.stderr)
        print(p.stderr.strip())

    def test_provider(self):
        p=self.replay(BODY)
        messages=[line for line in p.stderr.splitlines() if line.startswith('YUDI_FKI_LAYOUT1 ')]
        expected=['accepted']*3+['short','post_guard']+['no_fit']*4+['guard','post_guard']
        self.assertEqual([line.split()[1] for line in messages],['stop='+s for s in expected])
        self.assertEqual(len(p.stdout.splitlines()),12)
        print('\n'.join(messages))
        print('layout_exact_ok cases=12 original_handles_returned=96 live_pages=0 synthetic=1')


if __name__=='__main__':
    unittest.main()
