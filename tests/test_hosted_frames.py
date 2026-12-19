"""Exercise the actual alias table, pmap writers, host checks and XnuDrm slots.
Only kernel services and the transport are mocked. No tablet is needed.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / 'source/graphics/host'
XNU = ROOT / 'source/xnulinux'
PATCHES = XNU / 'xnu-patches'


def section(s, start, end):
    i = s.index(start)
    return s[i:s.index(end, i)]


def compile_run(language, code):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'check'
        subprocess.run(['cc' if language == 'c' else 'c++', '-x', language,
                        '-std=c11' if language == 'c' else '-std=c++20',
                        '-I', str(HOST), '-I', str(XNU / 'gpu/xnu-m2v-remote'),
                        '-', '-o', str(exe)],
                       input=code, text=True, check=True)
        subprocess.run([str(exe)], timeout=15, check=True)


class HostedEntry(unittest.TestCase):
    def test_final_sp_includes_optional_dyld_header(self):
        patch = next(PATCHES.glob('0028-*.patch')).read_text()
        block = patch[patch.index('+\tif (linux64_hook && ptr_size == 8)'):]
        align = '\n'.join(line[1:] for line in block.splitlines() if line.startswith('+\t'))
        compile_run('c', r'''
#include <stdint.h>
#include <assert.h>
typedef uint64_t user_addr_t;
int main(void) {
    for (int ptr_size = 4; ptr_size <= 8; ptr_size += 4)
    for (int linux64_hook = 0; linux64_hook <= 1; ++linux64_hook)
    for (int push_header = 0; push_header <= 1; ++push_header)
    for (int strings = 0; strings < 128; strings += ptr_size)
    for (int count = 3; count <= 32; ++count) {
        user_addr_t stack = 0x10000 - strings, string_area = 0;
        int ptr_area_size = count * ptr_size;
''' + align + r'''
        assert(string_area == stack);
        user_addr_t padding = 0x10000 - strings - stack;
        if (linux64_hook && ptr_size == 8) {
            assert(padding == 0 || padding == 8);
            stack -= ptr_area_size + ptr_size + push_header * ptr_size;
            assert((stack & 15) == 0);
        } else assert(padding == 0);
    }
}''')

    def test_guest_stop_wakes_only_other_online_cpus(self):
        src = (XNU / 'xnu-ko/xnu_main.c').read_text()
        dispatch = src.split('acct_add(call, fki_counter() - t0);', 1)[1].split('\n}', 1)[0]
        compile_run('c', r'''
#include <assert.h>
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,y) ((x) = (y))
static int cpus = 4, cpu_running[] = {0, 1, 0, 1};
static int linux_cpu_of_slot[] = {3, 0, 1, 2};
static int stop_run, in_xnu, mask;
static int lcpu(int c) { return c + 2; }
static void fki_kick_cpu(int cpu) { mask |= 1 << cpu; }
static long finish(int in_s, long r) {
''' + dispatch + r'''
}
int main(void) {
    assert(finish(0, 1) == 1 && stop_run && mask == ((1<<2) | (1<<3)));
    assert(finish(1, 0) == 1 && !in_xnu);
    mask = stop_run = 0;
    assert(finish(1, 0) == 0 && in_xnu && !mask);
}''')


class HostedFrames(unittest.TestCase):
    def test_alias_lifetime_and_write_protection(self):
        patch = next(PATCHES.glob('0023-*.patch')).read_text()
        additions = '\n'.join(l[1:] for l in patch.splitlines()
                              if l.startswith('+') and not l.startswith('+++'))
        aliases = section(additions, '#define L64_ALIAS_CHUNK_SHIFT', '#include <linux64/linux64.h>')
        ptes = additions[additions.index('} else if (__improbable((pte & ARM_PTE_PAGE_MASK)'):]
        const = section((PATCHES / 'include/linux64.h').read_text(),
                        '#define LINUX64_ALIAS_BASE', 'const __UINT64_TYPE__ *linux64_alias_frames')
        compile_run('c', r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#define LCK_GRP_DECLARE(a,b) int a
#define LCK_MTX_DECLARE(a,b) int a
#define LCK_MTX_ASSERT(a,b) assert(*(a) == 1)
#define lck_mtx_lock(a) assert(++*(a) == 1)
#define lck_mtx_unlock(a) assert(--*(a) == 0)
#define os_atomic_load(a,order) __atomic_load_n((a),__ATOMIC_ACQUIRE)
#define os_atomic_store(a,b,order) __atomic_store_n((a),(b),__ATOMIC_RELEASE)
#define kalloc_type(t,f) calloc(1,sizeof(t))
#define kfree_type(t,v) free(v)
#define kalloc_data(n,f) (fail_chunk ? NULL : calloc(1,n))
#define atop_64(a) ((a) >> 14)
#define __improbable(x) (x)
#define panic(...) abort()
#define ARM_PTE_PAGE_MASK 0x0000fffffffff000ULL
typedef uint32_t ppnum_t;
typedef int boolean_t;
typedef uint64_t pt_entry_t;
static bool fail_chunk = true;
static unsigned long linux64_hook = 1;
boolean_t pmap_valid_page(ppnum_t pn) { return pn == 1; }
''' + const + aliases + '''
static void write_alias(pt_entry_t *ptep, pt_entry_t pte) {
    if (false) {
''' + ptes + '''
    } else abort();
}
int main(void) {
    uint64_t f[]={0x30000,0x11000,0x88000,0x27000,0x50000,0x41000,0x98000,0x37000};
    uint64_t p[4]={0};
    assert(!linux64_alias_map(f,1)); /* failed chunk allocation */
    fail_chunk=false;
    uint64_t a=linux64_alias_map(f,1), b=linux64_alias_map(f+4,1);
    assert(a == LINUX64_ALIAS_BASE && b == a + 16384);
    write_alias(p, a | 3);
    write_alias(p, p[0] | 0x80);
    for (int i=0;i<4;i++) assert(p[i] == (f[i] | LINUX64_PTE_ALIAS | 0x83));
    linux64_alias_unmap(b,1);
    linux64_alias_unmap(a,1);
    assert(!linux64_alias_frames(a));
    assert(linux64_alias_map(f,2)==a);
    assert(!memcmp(linux64_alias_frames(b), f+4, 4*sizeof(*f)));
    linux64_alias_unmap(a,2);
    for (int i=0;i<4;i++) {
        f[0]=((uint64_t[]){0,0x4000,0x10001,LINUX64_ALIAS_BASE})[i];
        assert(!linux64_alias_map(f,1));
    }
    assert(!linux64_alias_map(f,0));
}
''')

    def test_single_frame_dispatch(self):
        host = (HOST / 'vgpu_daemon.c').read_text()
        compile_run('c', r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include "xnudrm_proto.h"
enum { MAX_CLIENTS=4, MAX_FENCES=4, YUDI_SURFACE_PROBE_OP=32,
       DRM_COMMAND_BASE=64, DRM_VIRTGPU_RESOURCE_CREATE_BLOB=1 };
static struct { int used, alias_pages, completion_lost; } clients[MAX_CLIENTS];
static struct fence { int used, terminal; uint32_t client; uint64_t vid; } fences[MAX_FENCES];
static pthread_mutex_t fence_lk = PTHREAD_MUTEX_INITIALIZER;
static int verbose, socket_mode, verify_fki_pages, virgl_renderer_yudi_enable_alias_pages;
static uint8_t *expected;
static int rc;
#define probe_surface(h,pl) (-ENOTTY)
#define verify_surface_close(c) ((void)0)
#define drop_client(c) (0)
#define do_unmap(c,h) (0)
#define allocation_pressure_hint() (7)
static int faulted, create_error, immediate;
static uint64_t last_id, next_fence_generation = UINT64_C(1) << 32;
#define virgl_renderer_yudi_context_faulted(c) faulted
#define VIRTGPU_EXECBUF_FENCE_FD_IN 1
#define VIRTGPU_EXECBUF_FENCE_FD_OUT 2
struct drm_virtgpu_execbuffer {
    uint32_t flags, size, command, ring_idx, num_in_syncobjs, num_out_syncobjs;
    int fence_fd;
};
#define virgl_renderer_submit_cmd(p, client, size) (0)
''' + section(host, 'static void cb_context_fence(', 'static uint8_t *payload_of(') + r'''
static int virgl_renderer_context_create_fence(int c, int flags, uint32_t ring, uint64_t id) {
    last_id = id;
    if (immediate) cb_context_fence(NULL, c, ring, id);
    return create_error;
}
''' + section(host, 'static int do_execbuffer(', 'static int do_context_init(') + r'''
static int do_ioctl(unsigned c, unsigned cmd, uint8_t *pl, unsigned len) {
    assert(c == 1 && cmd == 65 && pl == expected && len == 4 && pl[3] == 42);
    pl[0] = 33;
    return rc;
}
static int do_map(uint64_t seq, unsigned c, struct xnudrm_hdr *h, uint8_t *pl,
                  uint32_t *len, int *fd) {
    assert(c == 1 && seq == 789 && pl == expected);
    h->arg0 = 5;
    *len = 16;
    memset(pl, 77, 16);
    if (socket_mode) *fd = 9;
    return rc;
}
''' + next(line for line in host.splitlines() if line.startswith('static uint8_t *payload_of(')) + '\n' +
                    section(host, 'static size_t serve(', '/* ---- socket transport') + r'''
int main(void) {
    uint64_t buf[16] = {789};
    uint8_t *frame = (void *)buf;
    struct xnudrm_hdr *h = (void *)(frame + 8);
    const size_t n = 8 + sizeof(*h);
    int fd;
    expected = frame + n;
    *h = (struct xnudrm_hdr){.magic=XNUDRM_MAGIC, .op=XNUDRM_OPEN, .arg0=XNUDRM_VERSION};
    assert(serve(frame, n, &fd) == n && h->client == 1 && !h->status);
    h->op = XNUDRM_IOCTL;
    h->arg0 = 65;
    h->payload_len = 4;
    expected[3] = 42;
    for (int i = 0; i < 3; ++i) {
        rc = ((int[]){0, -ENOMEM, -EAGAIN})[i];
        assert(serve(frame, n+4, &fd) == n+4 && h->status == rc && fd == -1);
        assert(h->pad == 7 && expected[0] == 33 && buf[0] == 789);
    }
    h->op = XNUDRM_MAP;
    h->payload_len = 0;
    rc = 0;
    assert(serve(frame, n, &fd) == n+16 && !h->pad && expected[15] == 77);
    assert(fd == -1 && h->arg0 == 5 && buf[0] == 789);
    socket_mode = 1;
    h->payload_len = 0;
    assert(serve(frame, n, &fd) == n && fd == 9);
    h->payload_len = 4;
    assert(serve(frame, n+3, &fd) == n && fd == -1 && h->status == -EINVAL);
    assert(buf[0] == 789 && !h->payload_len && !h->arg0);
    struct drm_virtgpu_execbuffer req = {.flags=2, .size=4, .command=4, .ring_idx=1};
    assert(!do_execbuffer(1, (void *)&req, sizeof(req)));
    const uint64_t stale = last_id;
    *h = (struct xnudrm_hdr){.magic=XNUDRM_MAGIC, .client=1, .op=XNUDRM_FENCE_CLOSE,
                             .arg0=req.fence_fd};
    assert(serve(frame, n, &fd) == n && !h->status);
    assert(!do_execbuffer(1, (void *)&req, sizeof(req)));
    assert(req.fence_fd == h->arg0 && stale != last_id && last_id > UINT32_MAX);
    h->op = XNUDRM_FENCE_WAIT;
    cb_context_fence(NULL, 1, 1, stale);
    cb_context_fence(NULL, 2, 1, last_id);
    assert(serve(frame, n, &fd) == n && h->status == -XNUDRM_ETIME);
    cb_context_fence(NULL, 1, 1, last_id);
    assert(serve(frame, n, &fd) == n && !h->status);
    faulted = 1;
    assert(serve(frame, n, &fd) == n && h->status == -EIO);
    faulted = 0;
    immediate = 1;
    assert(!do_execbuffer(1, (void *)&req, sizeof(req)) && req.fence_fd != h->arg0);
    h->arg0 = req.fence_fd;
    assert(serve(frame, n, &fd) == n && !h->status);
    immediate = 0;
    create_error = -ENOMEM;
    assert(do_execbuffer(1, (void *)&req, sizeof(req)) == -EIO);
    assert(serve(frame, n, &fd) == n && h->status == -EIO);
    assert(serve(frame, 3, &fd) == n && !buf[0] && h->status == -EINVAL);
}
''')

    def test_map_unmap_and_rollback(self):
        host = (HOST / 'vgpu_daemon.c').read_text()
        guest = (XNU / 'kexts/XnuDrm/XnuDrm.cpp').read_text()
        methods = section(guest, 'static void slotDrop(', 'IOReturn AGXDeviceUserClient::externalMethod(')
        slot = section(guest, 'struct Slot {', 'IOLock *fLock')
        compile_run('c++', r'''
#include <cassert>
#include <cstring>
#include <cstdlib>
#include "xnudrm_proto.h"
#include "xr-window-abi.h"
enum { HOST_PAGE_SIZE=4096, GUEST_PAGE_SIZE=16384, PAGE_SIZE=16384 };
''' + section(host, 'static bool append_mapping_range(', 'static int translate_mapping(') + r'''
using IOOptionBits=unsigned;
using IOReturn=int;
enum { kIOReturnSuccess=0, kIOReturnBadArgument=1, kIOReturnNoMemory=2, kIOReturnNotFound=3,
       kIODirectionInOut=1, kIOMemoryTypePhysical64=2, kIOMemoryMapperNone=4,
       kIOMapAnywhere=8, kIOMapCopybackInnerCache=16 };
#define IOLog(...) ((void)0)
using IOLock=int;
int lock, *gCallLock=&lock, fail, refs, alias, releases, holds;
void IOLockLock(int *p){assert(++*p==1);}
void IOLockUnlock(int *p){assert(--*p==0);}
void *IOMallocData(size_t n){return fail==1?nullptr:malloc(n);}
void *IOMallocZeroData(size_t n){return fail==5?nullptr:calloc(1,n);}
void IOFreeData(void *p,size_t){free(p);}
struct IOAddressRange{uint64_t pa,len;};
struct IOExternalMethodArguments{uint64_t scalarInput[2],scalarOutput[2];};
alignas(8) unsigned char gIn[512],gOut[512];
auto *rep=(xnudrm_hdr*)gOut;
uint64_t pages[]={0x10000,0x52000,0x26000,0x90000};
long hostcall(size_t){
    assert(lock && !holds);
    const auto *req=(const xnudrm_hdr*)gIn;
    if (req->arg0==XR_SURFACE_MAP) {
        assert(req->op==XNUDRM_MAP && req->arg1==16384);
        *rep=*req;
        rep->arg0=0;
        return sizeof(*rep);
    }
    holds=1;
    return sizeof(*rep)+rep->payload_len;
}
uint64_t linux64_alias_map(const uint64_t *f,uint64_t count){
    assert(!lock && !alias && count==1 && !memcmp(f,pages,sizeof pages));
    if(fail==2) return 0;
    alias=1; return 1ull<<44;
}
void linux64_alias_unmap(uint64_t a,uint64_t n){
    assert(a==(1ull<<44) && n==1 && alias && !refs && holds);
    alias=0;
}
struct IOMemoryMap{
    uint64_t getAddress(){return 42;}
    void release(){assert(refs==2);refs--;delete this;}
};
struct IOMemoryDescriptor{
    static IOMemoryDescriptor* withAddressRanges(IOAddressRange *r,uint32_t n,unsigned) = delete;
    static IOMemoryDescriptor* withAddressRanges(IOAddressRange *r,uint32_t n,unsigned,void*){
        assert(n==1 && r->len==16384 && r->pa==(alias?1ull<<44:0x10000));
        if(fail==3)return nullptr;
        refs++;return new IOMemoryDescriptor;
    }
    IOMemoryMap* createMappingInTask(int,int,unsigned opts){
        assert(opts==(kIOMapAnywhere|kIOMapCopybackInnerCache));
        if(fail==4)return nullptr;
        refs++;return new IOMemoryMap;
    }
    void release(){assert(refs==1);refs--;delete this;}
};
struct AGXDeviceUserClient{
    ''' + slot + r'''
    int own=0,*fLock=&own,fTask=0;
    unsigned fClient=1,fNSlots=0;
    Slot *fSlots=nullptr;
    ~AGXDeviceUserClient(){free(fSlots);}
    long simple(int op,uint64_t id,uint64_t,xnudrm_hdr *r){
        assert(!own && !lock && holds && !refs && !alias);
        assert(op==XNUDRM_UNMAP && id==91);holds=0;releases++;r->status=0;return sizeof(*r);
    }
    int doMap(IOExternalMethodArguments*);
    int doUnmap(IOExternalMethodArguments*);
};
''' + methods + r'''
int main(){
    AGXDeviceUserClient c;
    IOExternalMethodArguments a={{XR_SURFACE_MAP,16384},{}};
    // An empty lookup acquires no backing and must not consume a slot.
    assert(c.doMap(&a)==kIOReturnNotFound);
    assert(!lock && !holds && !refs && !alias && !releases && !c.fNSlots);
    assert(!a.scalarOutput[0] && !a.scalarOutput[1]);
    a.scalarInput[0]=7;
    auto *rg=(xnudrm_range*)(rep+1);
    uint32_t nr=0;
    for(int i=0;i<4;i++){
        assert(frame_valid(pages,i,true));
        assert(frame_valid(pages,i,false)==(i==0));
        assert(append_mapping_range(rg,&nr,4,pages[i],4096));
    }
    assert(nr==4 && !append_mapping_range(rg,&nr,4,0xa0000,4096));
    uint64_t bad[]={0,3,1ull<<44};
    for(int i=0;i<3;i++)assert(!frame_valid(bad,i,true));
    rep->payload_len=nr*sizeof(*rg);rep->arg0=91;
    for(fail=1;fail<=5;fail++){
        assert(c.doMap(&a)==kIOReturnNoMemory);
        assert(!holds && !refs && !alias && releases==fail);
    }
    fail=0;rg[2].len=0;
    assert(c.doMap(&a)==kIOReturnBadArgument && releases==6);
    rg[2].len=4096;
    assert(c.doMap(&a)==0 && alias && holds && refs==2 && a.scalarOutput[0]==42);
    a.scalarInput[0]=91;
    assert(!c.doUnmap(&a) && !alias && !holds && releases==7);
    assert(c.doUnmap(&a)==kIOReturnBadArgument && releases==7);
    a.scalarInput[0]=7; rep->payload_len=sizeof(*rg);rg[0].len=16384;
    assert(!c.doMap(&a) && !alias && holds);
    a.scalarInput[0]=91;
    assert(!c.doUnmap(&a) && releases==8);
}
''')


if __name__ == '__main__':
    unittest.main()
