"""Compile the actual shared acquire ioctl with three fake slots, no device."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PRE = r"""
#include <stdint.h>
#include <string.h>
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include "shared_scanout.h"
typedef uint32_t u32;
typedef int32_t s32;
typedef uint64_t u64_t;
#define __user
#define READ_ONCE(x) (x)
#define smp_store_release(p,v) (*(p)=(v))
#define smp_load_acquire(p) read_state(p)
#define FB_SIZE 4096
#define logkv(k,v) ((void)(v))
static unsigned inject, fault;
static struct {u32 enabled,publication_generation;struct yudi_scanout_slot slots[3];} control;
#define fb_control (&control)
#define S control.slots
static void *fb_shared[3];
static void ready(unsigned i, u32 seq){
    assert(S[i].state==YUDI_SLOT_FREE);
    S[i].generation=1;S[i].serial=seq;S[i].state=YUDI_SLOT_READY;
}
static u32 read_state(u32 *p){
    if(inject && p==&S[1].state){inject=0;ready(0,1892);ready(1,1893);}
    return *p;
}
static int copy_to_user(void *arg, void *src, size_t n){
    if(fault)return 1;
    memcpy(arg,src,n);return 0;
}
static int yudi_scanout_publish(void *slot, int n, u32 fp){ return 0; }
static void xnufb_request_refresh(void){}
struct xnufb_ctx{int shared_acquired;u32 acquired_serial;bool reported_backlog;};
"""
CASES = r"""
static struct xnufb_ctx c;
static struct yudi_scanout_frame f;
static void init(void){
    memset(&control,0,sizeof control);
    control.enabled=control.publication_generation=1;
    c=(struct xnufb_ctx){.shared_acquired=-1};
}
static void get(u32 seq){
    assert(!xnufb_acquire_frame(&c,&f));
    assert(f.serial==seq && S[f.index].state==YUDI_SLOT_READING);
}
int main(void){
    for(int i=0;i<3;i++)for(int j=0;j<3;j++)if(i!=j){
        init();ready(3-i-j,1891);get(1891);
        ready(i,1892);ready(j,1893);get(1892);
        assert(S[j].state==YUDI_SLOT_READY);
        get(1893);assert(xnufb_acquire_frame(&c,&f)==-EAGAIN);
    }
    init();ready(2,1891);get(1891);inject=1;get(1892);get(1893);
    init();ready(1,1);ready(0,2);ready(2,UINT32_MAX);
    get(UINT32_MAX);get(1);get(2);
    init();ready(2,5);get(5);ready(0,6);ready(1,7);fault=1;
    assert(xnufb_acquire_frame(&c,&f)==-EFAULT);
    assert(S[2].state==YUDI_SLOT_READING && S[0].state==YUDI_SLOT_READY);
    fault=0; get(6);get(7);
    init();ready(0,123);S[0].generation=2;S[1].state=YUDI_SLOT_WRITING;
    ready(2,124);get(124);
    assert(S[0].state==YUDI_SLOT_FREE && S[1].state==YUDI_SLOT_WRITING);
}
"""


class ScanoutOrder(unittest.TestCase):
    def test_three_slots(self):
        src = ROOT / 'source/xnulinux'
        code = (src/'xnu-ko/xnu_main.c').read_text()
        fn = code[code.index('static int xnufb_acquire_frame('):code.index('static int xnufb_release_frame(')]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'order'
            subprocess.run(['cc', '-std=gnu11', '-I', src, '-x', 'c', '-', '-o', exe],
                           input=PRE + fn + CASES, text=True, check=True)
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
