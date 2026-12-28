# SPDX-License-Identifier: MIT
"""Compare the bounded layout planner against exhaustive ownership-safe subsets."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'tools/boot-menu/memory/layout'
EXT = runpy.run_path(str(SRC.parent/'extents/project.py'))
OUT = ROOT/'out/rec-layout-1228'

C = r'''
#include <stdio.h>
#include <stdint.h>
#include <assert.h>
#include <errno.h>
#include <string.h>
#include "fki.h"
#define pr_info(...) fprintf(stderr, __VA_ARGS__)
static uint64_t yudi_host_free_bytes(void) { return 0; }
int fki_contig_alloc(unsigned long n, struct fki_region *p) {(void)n;(void)p;abort();}
void fki_contig_free(struct fki_region *p) {(void)p;abort();}
#include "fki_extents.h"
#include "choose.h"

#define M YUDI_MIB
#define BOOT (96*M)
static struct yudi_ram owner, saved, trial, brute;
static struct fki_region pages[40];
static int refs[200], best;
static unsigned solutions;
static struct fki_region page(unsigned id, uint64_t start, uint64_t length)
{
    assert(id<200);
    return (struct fki_region){&refs[id],start*M,length*M,(void *)(uintptr_t)(id*8)};
}

static void setup(unsigned holes)
{
    memset(&owner,0,sizeof(owner));
    assert(!yudi_ram_insert(&owner,page(1,1024,512)));
    for(unsigned i=0;i<holes;i++)
        assert(!yudi_ram_insert(&owner,page(i+2,1600+128*i,64)));
    assert(!yudi_ram_finish(&owner,BOOT));
    assert(owner.gaps==holes);
    saved=owner;
}

static uint64_t pick(unsigned n)
{
    uint64_t mask = yudi_pick_group(&owner,&trial,pages,n,BOOT);
    assert(!memcmp(&owner,&saved,sizeof(saved)));
    if(mask){
        assert(trial.owned == owner.owned+64*M && trial.gaps<=63);
        for(unsigned i=0;i<n;i++){
            void *va=yudi_ram_va(&trial,pages[i].pa,pages[i].size);
            if(mask&(1ULL<<i)) assert(va==pages[i].va);
            else assert(!va);
        }
    }
    return mask;
}

static int cost(uint64_t mask,unsigned n)
{
    brute=owner;
    brute.span=0; brute.gaps=0;
    int distance=0;
    for(unsigned i=0;i<n;i++) if(mask&(1ULL<<i)){
        const struct fki_region *p=&pages[i];
        if(p->pa < owner.runs[0].pa || yudi_ram_insert(&brute,*p))return INT_MAX;
        uint64_t near=YUDI_MAX_SPAN;
        for(unsigned j=0;j<owner.nr;j++){
            const struct fki_region *q=&owner.runs[j];
            uint64_t d=(p->pa >= q->pa) ? p->pa-q->pa-q->size : q->pa-p->pa-p->size;
            if(d<near) near=d;
        }
        distance+=(int)((near/(2*M))*(p->size/(2*M)));
    }
    if(brute.owned!=owner.owned+64*M || yudi_ram_finish(&brute,BOOT))return INT_MAX;
    return ((int)brute.gaps-(int)owner.gaps)*YUDI_PICK_HOLE+distance;
}

static void enumerate(unsigned n,unsigned i,int skip,uint64_t bits)
{
    if(skip<0 || (int)(n-i)*4 < skip)return;
    if(i==n){
        int v=cost(bits,n);
        if(v<best)best=v;
        solutions++;
        return;
    }
    enumerate(n,i+1,skip-pages[i].size/M,bits);
    enumerate(n,i+1,skip,bits|(1ULL<<i));
}
int main(void)
{
    setup(63);
    /* A PA-sorted first-fit 64 MiB group here would exceed the hole limit.
     * Four distant candidates precede sixteen that close the first gap. */
    for(unsigned i=0;i<20;i++)
        pages[i]=page(100+i,i<4?11000+8*i:1536+4*(19-i),4);
    assert(cost(0xffff,20)==INT_MAX);
    assert(pick(20)==0xffff0 && trial.gaps==62 && trial.span==owner.span);
    for(unsigned i=0;i<20;i++)pages[i]=page(100+i,11000+8*i,4);
    assert(!pick(20));
    setup(0);
    for(unsigned i=0;i<40;i++)pages[i]=page(100+i,1536+2*(39-i),2);
    assert(pick(40)==0xffffffff00ULL && trial.gaps==0);
    assert(!pick(31));
    pages[39].handle=owner.runs[0].handle;
    assert(!pick(40));
    pages[39]=pages[38];
    assert(!pick(40));
    for(unsigned i=0;i<16;i++)pages[i]=page(100+i,128+4*i,4);
    assert(!pick(16));
    for(unsigned i=0;i<16;i++)pages[i]=page(100+i,18000+4*i,4);
    assert(!pick(16));
    for(unsigned i=0;i<16;i++)pages[i]=page(100+i,1536+4*i,4);
    pages[8].pa-=M;
    assert(!pick(16));
    /* Exhaustive comparison includes permutations, mixed sizes and holes.
     * No addresses, page owner IDs or device data are consumed. */
    srand(832);
    for(unsigned iter=0;iter<60;iter++){
        setup(1+(iter%3));
        int sum=0, start=1536;
        for(unsigned i=0;i<20;i++){
            if(i==9)start=2048;
            int size=(i%5==0)?2:4;
            start+=2*(rand()%3);
            pages[i]=page(100+i,start,size);
            start+=size;
            sum+=size;
        }
        for(unsigned i=19;i;i--){
            unsigned j=(unsigned)rand()%(i+1);
            struct fki_region swap=pages[i];pages[i]=pages[j];pages[j]=swap;
        }
        best=INT_MAX;
        enumerate(20,0,sum-64,0);
        uint64_t result=pick(20);
        assert((result&&cost(result,20)==best)||(!result&&best==INT_MAX));
    }
    printf("layout_ok cases=60 subsets=%u holes_before=63 holes_selected=62\n",solutions);
}
'''


class Layout(unittest.TestCase):
    def test_choose(self):
        OUT.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as d:
            work = Path(d)/'src'
            meta = EXT['project'](work)
            self.assertTrue(meta['candidate'].startswith('74782dd2'))
            sp.run([os.getenv('CC','cc'),'-std=c11','-O1','-Wextra','-Wall','-Werror','-no-pie',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-I',SRC,
                    '-I',ROOT/'source/xnulinux/fki-ko','-include','limits.h','-include','stdlib.h',
                    '-x','c','-','-o','pick'],cwd=work,input=C,text=True,check=True)
            sp.run([work/'pick'],check=True)


if __name__ == '__main__':
    unittest.main()
