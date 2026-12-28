# SPDX-License-Identifier: MIT
"""Replay the shape of the low stop. All addresses and allocator outcomes are synthetic."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'tools/boot-menu/memory/anchor'
PROJ=runpy.run_path(str(SRC/'project.py'))
READ=runpy.run_path(str(SRC/'read.py'))
TEST=runpy.run_path(str(ROOT/'tests/test_rec_extents_read.py'))
FIX=TEST['FIX']
M=1<<20
PROFILE=(94846976,8)
BOOT=f"""BOOT_START mode=desktop boot_id={TEST['BASE']['BOOT']}
FKI_BUDGET total_kb=15881200 free_kb=13268276 host_guard_mb=1984 ram_min_mb=3072 ram_mb=10432
FKI_REC boot_bytes=94846976 margin_mb=256 ram_mb=10432
FKI_REC_CPU cpus=8 cpu_first=0
BOOT_INSMOD disk=/fixture ram_mb=10432 shared_copy_only=1
"""
PRE=FIX['PRE'].replace('#include "fki_extents.h"',r'''
#include <stdlib.h>
static struct { uint64_t vmlow; } img;
#include "fki_extents.h"
''').replace('BOOT (128 * M)','BOOT 94846976ULL').replace('GUARD (1024 * M)','GUARD (1984 * M)')

C=r'''
#define INITIAL (13268276ULL*1024)
static uint64_t remain=INITIAL;
static unsigned calls, issued, released, mode, checks;
static struct fki_region live[25];
static char *area;
static uint64_t yudi_host_free_bytes(void)
{
    if (mode==4 && issued==24 && ++checks==2) return GUARD-M;
    return remain;
}
static int fki_contig_alloc(uint64_t size,struct fki_region *p)
{
    uint64_t pa, mib;
    assert(++calls<=32);
    if (issued<17) {
        if (issued<14) { mib=512; pa=2048+512*issued; }
        else if (issued==14) { mib=256; pa=9472; }
        else if (issued==15) { mib=128; pa=9344; }
        else { mib=64; pa=9216; }
    } else {
        unsigned i=issued-17;
        if (mode==8) return -ENOMEM;
        mib=2;
        if (mode==1 && i<2) { mib=32>>i; pa=9280+32*i; }
        else if (mode==7 && i<4) { mib=32; pa=2048-32*(i+1); }
        else if (mode==7 && i==6) pa=2048-130;
        else if (mode==7) pa=9280+2*(i-4);
        else if (i<2 && mode!=5)
            pa=(mode==2 ? 18432 : mode==3 ? 10240 : 9280)+2*i;
        else if (mode==6) pa=2048-2*(i-1);
        else pa=512+4*i;
    }
    assert(size>=mib*M && issued<24);
    if (size>mib*M) return -ENOMEM;
    *p=(struct fki_region){ area+(INITIAL-remain),pa*M,size,(void *)(uintptr_t)(8*(issued+1)) };
    live[++issued]=*p;
    remain-=size;
    return 0;
}
static void fki_contig_free(struct fki_region *p)
{
    unsigned id=(uintptr_t)p->handle/8;
    assert(id && id<=issued && live[id].va && live[id].va==p->va);
    assert(p->pa==live[id].pa && p->size==live[id].size);
    live[id].va=NULL;
    remain+=p->size;
    ++released;
}
int main(int argc,char **argv)
{
    assert(argc==2);
    mode=atoi(argv[1]);
    img.vmlow=0xffffffe000000000ULL | ((mode==3?406ULL:8ULL)<<21);
    area=mmap(NULL,8192*M,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE,-1,0);
    assert(area!=MAP_FAILED);
    assert(!yudi_ram_alloc(&ram,BOOT,3072*M,10432*M,GUARD));
    unsigned added=mode==1 ? 48 : (mode==0 || mode==6 || mode==7) ? 4 : 0;
    assert(ram.runs[0].pa==2048*M && ram.runs[0].size==512*M);
    assert(ram.owned==(7616+added)*M && ram.nr==(added?19:17) && ram.span==7680*M);
    assert(ram.gaps==1 && ram.holes[0].size==(64-added)*M);
    assert(ram.nr==issued-released && remain+ram.owned==INITIAL);
    assert(calls==(mode==8?26:mode==5?30:32));
    check_layout();
    printf("%u %llu %llu\n",ram.nr,(unsigned long long)ram.owned,(unsigned long long)ram.span);
    yudi_ram_release(&ram);
    yudi_ram_release(&ram);
    assert(issued==released && remain==INITIAL);
    assert(!munmap(area,8192*M));
}
'''


def parse(kernel):
    return READ['analyze'](BOOT,kernel,PROFILE,TEST['TAG'])


class Anchor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out=ROOT/'out/rec-anchor-1228'
        out.mkdir(parents=True,exist_ok=True)
        cls.replays=[]
        with tempfile.TemporaryDirectory(dir=out) as td:
            tmp=Path(td)/'src'
            print(PROJ['project'](tmp),flush=True)
            (tmp/'guest.inc').write_text(FIX['GUEST']['guest_contract']())
            sp.run([os.getenv('CC','cc'),'-std=c11','-O1','-Wall','-Wextra','-Werror','-no-pie',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-x','c','-','-o','test'],
                   cwd=tmp,input=PRE+FIX['PEER']+C,check=True,text=True)
            for i in range(9):
                p=sp.run([tmp/'test',str(i)],capture_output=True,text=True)
                if p.returncode:
                    raise RuntimeError(p.stderr)
                rows=p.stderr.splitlines()
                nr,owned,span=map(int,p.stdout.split())
                k=TEST['kernel'](rows,nr,owned,span)
                if i!=8:
                    k=k.replace('[ 120.020010]',f'[ 120.020001] {rows[2]}\n[ 120.020010]')
                cls.replays.append(k)
                print('synthetic',i,rows[-1],flush=True)

    def test_outcomes(self):
        reasons=['accepted','accepted','layout','window','guard','empty','accepted','accepted']
        for i,k in enumerate(self.replays):
            with self.subTest(case=i):
                result=parse(k)
                self.assertEqual(result['status'],'paired')
                self.assertIsNone(result['verified_gain_mib'])
                a=result['anchor']
                if i==8:
                    self.assertIsNone(a)
                    continue
                self.assertEqual(a['stop'],reasons[i])
                self.assertEqual(result['guest_mib'],7616+(48 if i==1 else 4 if i in (0,6,7) else 0))
                self.assertEqual(a['touch_mib'],10 if i==6 else 130 if i==7 else 0)
                if i in (0,1,6,7):
                    with self.assertRaises(ValueError):
                        READ['EXT']['analyze'](BOOT,k,PROFILE,TEST['TAG'])

    def test_rejections(self):
        k=self.replays[0]
        line=k.splitlines()[3]
        for key,new in [(line,''),(line,line+'\n'+line),('kept=2','kept=1'),('low_mib=10','low_mib=8'),
                        ('largest_mib=2','largest_mib=3'),('touch_mib=0','touch_mib=4'),
                        ('first_mib=512','first_mib=128'),('ready_mib=4','ready_mib=8'),
                        ('span_mib=7680','span_mib=7812'),('stop=accepted','stop=guard'),
                        ('120.020001','120.030001'),('F8_CPU 8','F8_CPU 4'),
                        ('F8_RAM_BYTES '+str(7620*M),'F8_RAM_BYTES '+str(7616*M)),
                        ('n2=2','n2=1'),('YUDI_FKI_ANCHOR1','YUDI_FKI_LAYOUT1')]:
            with self.subTest(key=key):
                self.assertIn(key,k)
                with self.assertRaises(ValueError):
                    parse(k.replace(key,new))
        self.assertEqual(parse(k.split('[ 162.')[0])['status'],'guest_unconfirmed')


if __name__=='__main__':
    unittest.main()
