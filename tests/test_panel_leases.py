"""Exercise the exclusive host's actual panel ioctls without DMA or a tablet."""
from pathlib import Path
import subprocess
import tempfile
import unittest

XNU = Path(__file__).resolve().parents[1] / 'source/xnulinux'

PROGRAM = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include "shared_scanout.h"
#include "iosurface_import.h"

typedef uint32_t u32;
typedef uint64_t u64;
#define __user
#define CAP_SYS_RAWIO 1
#define BUILD_BUG_ON(e) _Static_assert(!(e), #e)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,v) ((x) = (v))
#define smp_store_release(p,v) (*(p) = (v))
#define smp_load_acquire(p) (observe(p), *(p))
#define cmpxchg(p,a,b) __sync_val_compare_and_swap(p,a,b)

static union {struct yudi_scanout_control control; unsigned char page[16384];} metadata;
static struct yudi_scanout_control *fb_control = &metadata.control;
static void *fb_shared[3];
struct xnufb_ctx {int id;};
static struct xnufb_ctx owner, other;
static int privileged, stop_run, mode, fault, inject, result;
static unsigned fb_width = 1280, fb_height = 800;
static u64 fb_off = 128ULL << 20;
static unsigned refresh, exports;
#define S metadata.control.slots

/* The measured 13,184 MiB pool. Reverse the groups of each surface to
 * catch accidental contiguous reads. Include the very last owned page. */
#define BASE 0x840000000ULL
#define END (BASE + 0x338000000ULL)
#define START (END - 3 * YUDI_SURFACE_BYTES)
static struct { struct {u64 pa; void *va;} region; } img = {{BASE, &metadata}};
static int guest_ram;
static u32 pixels[3][YUDI_SURFACE_BYTES / 4], stale;
static void *yudi_ram_va(int *ram, u64 pa, u64 len) {
    if (ram != &guest_ram || pa < START || pa >= END || len > END - pa)
        return NULL;
    if (stale && len == sizeof(u32)) {
        static u32 transient;
        transient=stale;
        stale=0;
        return &transient;
    }
    unsigned long off = pa - START;
    unsigned i = off / YUDI_SURFACE_BYTES;
    unsigned j = YUDI_SURFACE_GROUPS - 1 - (off % YUDI_SURFACE_BYTES) / YUDI_SURFACE_PAGE;
    return (unsigned char *)pixels[i] + j * YUDI_SURFACE_PAGE + off % YUDI_SURFACE_PAGE;
}
static int capable(int cap) { return privileged && cap == CAP_SYS_RAWIO; }
static int copy_to_user(void *dst, const void *src, size_t n) {
    if (fault) return 1;
    memcpy(dst, src, n);
    return 0;
}
#define copy_from_user copy_to_user
static void xnufb_request_refresh(void) { ++refresh; }
static int import_owned_groups(const u64 *groups, unsigned int n) {
    assert(n == YUDI_SURFACE_GROUPS);
    for (unsigned i = 0; i < n; ++i) {
        assert(yudi_ram_va(&guest_ram, groups[i], YUDI_SURFACE_PAGE));
        for (unsigned j = 0; j < i; ++j)
            if (groups[i] == groups[j]) return -EINVAL;
    }
    ++exports;
    return result;
}
static void ready(unsigned i, u32 seq) {
    assert(S[i].state == YUDI_SLOT_FREE);
    S[i].serial = seq;
    yudi_panel(fb_control)->frames[i] = (struct yudi_panel_meta){100+i,seq+2};
    for (unsigned j = 0; j < YUDI_SURFACE_GROUPS; ++j)
        S[i].groups[j] = START + (i+1) * YUDI_SURFACE_BYTES - (j+1) * YUDI_SURFACE_PAGE;
    for (unsigned j = 0; j < YUDI_SURFACE_BYTES/4; ++j)
        pixels[i][j] = j * 7u + seq;
    S[i].fingerprint = yudi_scanout_fingerprint(pixels[i], sizeof(pixels[i]));
    S[i].state = YUDI_SLOT_READY;
}
static void observe(const void *p) {
    if (inject && p == &S[1].state) {
        inject=0;
        ready(0,UINT32_MAX);
        ready(1,1);
    }
}
#include "xnu-ko/panel.h"

#define START_PANEL() xnufb_panel_ioctl(&owner, YUDI_PANEL_START, NULL)
#define NEXT(f) xnufb_panel_ioctl(&owner, YUDI_PANEL_NEXT, &(f))
#define RETIRE(f) xnufb_panel_ioctl(&owner, YUDI_PANEL_RETIRE, &(f))
int main(void) {
    struct yudi_panel_frame a, b, d;
    assert(START_PANEL()==-EPERM);
    privileged = 1;
    assert(START_PANEL()==-ENODEV);
    mode = 3;
    fb_shared[0] = &owner;
    assert(START_PANEL()==-EBUSY);
    fb_shared[0] = NULL;
    fb_control->borrowed.enabled = 1;
    assert(START_PANEL()==-EBUSY);
    fb_control->borrowed.enabled = 0;
    assert(START_PANEL()==0 && refresh==1 && START_PANEL()==-EBUSY);
    assert(yudi_panel(fb_control)->enabled==YUDI_PANEL_ABI && !fb_control->enabled);
    assert(fb_control->group_count==250 && NEXT(a)==-EAGAIN);
    assert(xnufb_panel_ioctl(&other,YUDI_PANEL_NEXT,&a)==-EPERM);

    /* A publication during the host scan cannot reorder swaps, including
     * across wrap. fd 0 is valid. The next frame never retires the first. */
    inject=1;
    assert(NEXT(a)==0 && a.index==0 && a.serial==UINT32_MAX && exports==1);
    assert(S[0].state==YUDI_SLOT_READING && S[1].state==YUDI_SLOT_READY);
    u64 saved = S[1].groups[1], original = S[0].groups[53];
    S[0].groups[53] = 0;
    S[1].groups[1] = original;
    assert(NEXT(b)==-EADDRINUSE && exports==1);
    S[0].groups[53] = original;
    S[1].groups[1] = END;
    assert(NEXT(b)==-ERANGE);
    S[1].groups[1] = saved+1;
    assert(NEXT(b)==-ERANGE);
    S[1].groups[1] = S[1].groups[2];
    assert(NEXT(b)==-EINVAL);
    S[1].groups[1] = saved;
    S[1].fingerprint++;
    assert(NEXT(b)==-EBADMSG && exports==1);
    S[1].fingerprint--;
    fault=1;
    assert(NEXT(b)==-EFAULT && exports==1);
    fault=0;
    result=-ENOMEM;
    assert(NEXT(b)==-ENOMEM && S[1].state==YUDI_SLOT_READY);
    assert(S[0].state==YUDI_SLOT_READING);
    result=31;
    assert(NEXT(b)==31 && b.index==1 && b.serial==1);
    ready(2,2);
    assert(NEXT(d)==-EBUSY && S[2].state==YUDI_SLOT_READY);
    assert(S[0].state==YUDI_SLOT_READING && S[1].state==YUDI_SLOT_READING);
    d=a;
    d.seed++;
    assert(RETIRE(d)==-ESTALE);
    assert(xnufb_panel_ioctl(&other,YUDI_PANEL_RETIRE,&a)==-EPERM);
    /* Rejected candidate. The previous confirmed front stays on scanout. */
    assert(RETIRE(b)==0 && RETIRE(b)==-ESTALE && S[0].state==YUDI_SLOT_READING);
    assert(NEXT(d)==31 && d.index==2);
    assert(RETIRE(a)==0 && S[2].state==YUDI_SLOT_READING);
    // No shortcut from power notification to FREE. A renewed
    // swap racing sleep may supersede the request by flipping normally.
    yudi_panel(fb_control)->sleep_after=d.serial;
    assert(NEXT(b)==-ENODATA && NEXT(b)==-ENODATA);
    assert(S[2].state==YUDI_SLOT_READING);
    ready(0,3);
    unsigned prior=exports;
    S[0].fingerprint++;
    assert(NEXT(b)==-EBADMSG && exports==prior);
    S[0].fingerprint--;
    assert(NEXT(b)==0 && b.hit && b.bank==a.bank && exports==prior);
    assert(RETIRE(a)==-ESTALE && S[0].state==YUDI_SLOT_READING);
    assert(RETIRE(b)==0);
    // Same ID but a new ordered PFN list invalidates the old registration.
    ready(1,4);
    yudi_panel(fb_control)->frames[1].surface_id=a.surface_id;
    assert(NEXT(b)==31 && !b.hit && b.invalidate && exports==prior+1);
    assert(RETIRE(b)==0);
    assert(RETIRE(d)==0 && !yudi_panel(fb_control)->sleep_after);
    ready(2,5);
    yudi_panel(fb_control)->sleep_after=5;
    assert(NEXT(d)==0 && d.serial==5 && d.hit);
    assert(NEXT(a)==-ENODATA && S[2].state==YUDI_SLOT_READING);
    assert(RETIRE(d)==0 && NEXT(a)==-EAGAIN);
    ready(2,6);
    assert(NEXT(d)==0 && d.hit);
    // wf0101a: 15653 (sid 5) stayed on both mixers after an early
    // fingerprint of 15654 (sid 6). Keep the old writer blocked, but also
    // keep the only candidate that can release it.
    ready(0,7);
    prior=exports;
    pixels[0][0]++;
    assert(NEXT(b)==-EBADMSG && exports==prior); // old publisher cannot answer
    S[0].generation=YUDI_PANEL_CAN_SAMPLE;
    assert(NEXT(b)==-EAGAIN && exports==prior && fb_panel.last==6);
    assert(S[0].state==YUDI_SLOT_READING && S[0].generation==YUDI_PANEL_SAMPLE_REQUEST);
    assert(S[2].state==YUDI_SLOT_READING && fb_panel.reviewing==1);
    assert(!memcmp(&d,&fb_panel.leases[2].frame,sizeof d));
    assert(RETIRE(d)==-EBUSY && RETIRE(fb_panel.leases[0].frame)==-EBUSY);
    ready(1,8); // a later READY cannot bypass the review
    assert(NEXT(b)==-EAGAIN && S[1].state==YUDI_SLOT_READY);
    S[0].generation=YUDI_PANEL_SAMPLE_FAILED;
    assert(NEXT(b)==-EBADMSG && exports==prior);
    S[0].generation=YUDI_PANEL_SAMPLE_DONE;
    assert(NEXT(b)==-EBADMSG); // guest still disagrees
    S[0].fingerprint=yudi_scanout_fingerprint(pixels[0],sizeof pixels[0]);
    pixels[0][0]++;
    assert(NEXT(b)==-EBADMSG); // pixel changed after both observations
    pixels[0][0]--;
    S[0].groups[1]++;
    assert(NEXT(b)==-EBADMSG);
    S[0].groups[1]--;
    yudi_panel(fb_control)->frames[0].seed++;
    assert(NEXT(b)==-EBADMSG);
    yudi_panel(fb_control)->frames[0].seed--;
    fault=1;
    assert(NEXT(b)==-EFAULT && fb_panel.reviewing && S[2].state==YUDI_SLOT_READING);
    fault=0;
    assert(NEXT(b)==0 && b.hit && b.bank==a.bank && b.serial==7 && !fb_panel.reviewing);
    assert(b.fingerprint==S[0].fingerprint && exports==prior);
    assert(RETIRE(d)==0 && RETIRE(d)==-ESTALE);
    assert(NEXT(d)==31 && d.serial==8 && !d.hit);
    assert(RETIRE(b)==0);
    // Power-off between request and reply must detach only after the flip.
    ready(0,9);
    S[0].generation=YUDI_PANEL_CAN_SAMPLE;
    pixels[0][0]++;
    assert(NEXT(b)==-EAGAIN && fb_panel.reviewing);
    yudi_panel(fb_control)->sleep_after=9;
    assert(NEXT(b)==-EAGAIN);
    S[0].fingerprint=yudi_scanout_fingerprint(pixels[0],sizeof pixels[0]);
    S[0].generation=YUDI_PANEL_SAMPLE_DONE;
    assert(NEXT(b)==0 && b.serial==9 && RETIRE(d)==0);
    assert(NEXT(d)==-ENODATA && S[0].state==YUDI_SLOT_READING);
    assert(RETIRE(b)==0 && !yudi_panel(fb_control)->sleep_after);
    ready(2,10);
    assert(NEXT(d)==0 && d.hit && !fb_panel.reviewing);
    ready(0,11);
    // A transient observation may recover only to the original fingerprint.
    unsigned n=fb_panel.mismatches;
    stale=0x11223344;
    assert(NEXT(b)==0 && b.hit && b.bank==a.bank);
    assert(!stale && fb_panel.mismatches==n+1 && b.fingerprint==S[0].fingerprint);
    stop_run=1;
    assert(NEXT(a)==-ESHUTDOWN && RETIRE(d)==0);
    xnufb_panel_close(&owner);
    stop_run=0;
    assert(RETIRE(b)==-EPERM && START_PANEL()==-EBUSY);
    assert(S[0].state==YUDI_SLOT_READING);
}
"""


class PanelLeases(unittest.TestCase):
    def test_host_leases(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'leases'
            subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                            '-O2', '-I', XNU, '-x', 'c', '-', '-o', exe],
                           input=PROGRAM, text=True, check=True)
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
