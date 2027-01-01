// SPDX-License-Identifier: GPL-3.0-or-later
// gcc -I/usr/include/libdrm tests/test_panel_kms.c -o out/test-panel-kms
// Exercise the native KMS transaction builder without a DRM device.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdint.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <unistd.h>
static int fake_ioctl(int fd, unsigned long op, void *arg);
#define ioctl fake_ioctl
#include "../tools/boot-native/panel-kms.h"
#undef ioctl

static int events[2], source, imported, tests, displayed, removed, overlays;
static uint32_t front, next_fb=250, expected_cached;
static enum { OK, REJECT_ADD, REJECT_TEST, FAIL_REAL, WRONG_TAG, STUCK_RIGHT } fault;

static void atomic_request(struct drm_mode_atomic *a)
{
    const uint32_t *ids=(void *)a->objs_ptr, *n=(void *)a->count_props_ptr;
    const uint64_t *v=(void *)a->prop_values_ptr;
    assert(!!(a->flags&DRM_MODE_ATOMIC_NONBLOCK)==!!(front && a->user_data));
    assert(a->flags&DRM_MODE_ATOMIC_ALLOW_MODESET);
    if (ids[0]==110) {
        assert(a->count_objs==4 && ids[1]==6 && ids[2]==78 && ids[3]==107);
        assert(n[0]==1 && v[0]==66 && v[1]==156 && v[2]==front && v[3]==front);
        assert(!a->user_data && !(a->flags&DRM_MODE_PAGE_FLIP_EVENT));
        ++overlays;
        return;
    }
    assert(a->count_objs==4 && ids[0]==6 && ids[1]==156 && ids[2]==78 && ids[3]==107);
    assert(n[0]==1);
    if (!v[0]) {
        assert(!a->user_data && !(a->flags&DRM_MODE_PAGE_FLIP_EVENT));
        assert(n[1]==2 && n[2]==2 && n[3]==2);
        for (unsigned i=1;i<7;i++) assert(!v[i]);
        front=0;
        return;
    }
    assert(v[0]==156);
    if (!front) {
        assert(n[1]==2 && v[1]==77 && v[2]==1 && n[2]==11 && n[3]==11);
        for (unsigned i=0;i<2;i++) {
            const uint64_t *r=v+3+11*i;
            assert(r[0]==(expected_cached ? expected_cached : next_fb) && r[1]==156);
            assert(r[2]==((640*i)<<16) && !r[3] && r[4]==(640<<16) && r[5]==(800<<16));
            assert(r[6]==1440*i && !r[7] && r[8]==1440 && r[9]==1800 && !r[10]);
        }
    } else {
        if (n[2]==2) {
            assert(n[1]==1 && v[1]==1 && n[3]==2);
            assert(v[2]==a->user_data && v[4]==a->user_data && v[2]!=front);
            assert(v[3]==29 && v[5]==29);
        } else {
        assert(n[1]==1 && v[1]==1 && n[2]==1 && n[3]==1);
        assert(v[2]==a->user_data && v[3]==a->user_data && v[2]!=front);
        }
    }
    if (a->flags&DRM_MODE_ATOMIC_TEST_ONLY) {
        assert(!front && !(a->flags&DRM_MODE_PAGE_FLIP_EVENT));
        ++tests;
        return;
    }
    assert((a->flags&DRM_MODE_PAGE_FLIP_EVENT) && a->user_data);
    front=a->user_data;
    ++displayed;
    if (fault==FAIL_REAL) return;
    struct drm_event_vblank ev={.base={DRM_EVENT_FLIP_COMPLETE,sizeof(ev)},
        .crtc_id=156,.user_data=a->user_data+(fault==WRONG_TAG)};
    assert(write(events[1],&ev,sizeof(ev))==sizeof(ev));
}

static int fake_ioctl(int fd, unsigned long op, void *arg)
{
    assert(fd==events[0]);
    if (op==DRM_IOCTL_PRIME_FD_TO_HANDLE) {
        struct drm_prime_handle *h=arg;
        assert(h->fd==source && !imported);
        h->handle=imported=81;
    } else if (op==DRM_IOCTL_MODE_ADDFB2) {
        struct drm_mode_fb_cmd2 *b=arg;
        assert(imported && b->handles[0]==81 && b->width==1280 && b->height==800);
        assert(b->pitches[0]==5120 && b->pixel_format==DRM_FORMAT_XRGB8888);
        assert(!b->flags && !b->modifier[0] && !b->offsets[0] && !b->handles[1]);
        if (fault==REJECT_ADD) {errno=EINVAL;return -1;}
        b->fb_id=++next_fb;
    } else if (op==DRM_IOCTL_GEM_CLOSE) {
        assert(imported && ((struct drm_gem_close *)arg)->handle==81);
        imported=0;
    } else if (op==DRM_IOCTL_MODE_ATOMIC) {
        struct drm_mode_atomic *a=arg;
        assert(!imported);
        atomic_request(a);
        if ((fault==REJECT_TEST && (a->flags&DRM_MODE_ATOMIC_TEST_ONLY)) ||
            (fault==FAIL_REAL && (a->flags&DRM_MODE_PAGE_FLIP_EVENT))) {
            errno=EINVAL;
            return -1;
        }
    } else if (op==DRM_IOCTL_MODE_GETPLANE) {
        struct drm_mode_get_plane *p=arg;
        assert(p->plane_id==78 || p->plane_id==107);
        p->fb_id=(fault==STUCK_RIGHT && p->plane_id==107) ? next_fb : front;
        p->crtc_id=p->fb_id ? 156 : 0;
    } else if (op==DRM_IOCTL_MODE_RMFB) {
        assert(*(uint32_t *)arg!=front);
        char c;
        assert(recv(fd,&c,1,MSG_DONTWAIT|MSG_PEEK)<0 && errno==EAGAIN);
        ++removed;
    } else assert(op==DRM_IOCTL_MODE_DESTROYPROPBLOB);
    return 0;
}

static int panel_kms_present(struct panel *p,int fd)
{
    int first=!p->scanning, rc=panel_kms_queue(p,fd,0);
    return rc ? rc : panel_kms_complete(p,first);
}
int main(void)
{
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,events));
    source=memfd_create("src",MFD_CLOEXEC);
    assert(source>=0);
    struct panel p={.fd=events[0],.dma={-1,-1},.direct=1,.count=2,.conn=6,
        .crtc=156,.blob=77,.route=1,.mode=2,.active=3,.hz=120,
        .planes={{.id=78},{.id=107}}};
    for (unsigned i=0;i<2;i++)
        for (unsigned j=0;j<COUNT(p.planes[i].prop);j++) p.planes[i].prop[j]=10+j;
    assert(panel_kms_present(&p,source)==-1 && !front && !imported);
    assert(!ftruncate(source,1280*800*4));
    fault=REJECT_ADD;
    assert(panel_kms_present(&p,source)==-1 && !front && !imported);
    fault=REJECT_TEST;
    assert(panel_kms_present(&p,source)==-1 && !p.scanning && !front && removed==1);
    fault=OK;
    assert(!panel_kms_present(&p,source) && front && p.fb[0]==front && p.scanning);
    assert(tests==2 && displayed==1 && removed==1);
    // Simulate a cursor-only update on the still-owned desktop.
    struct transaction t={0};
    assert(!put(&t,110,4,66) && !commit_planes(&p,0,0,t));
    assert(overlays==1 && front==p.fb[0] && removed==1);
    fault=REJECT_ADD;
    assert(panel_kms_present(&p,source)==-1 && p.fb[0]==front && !p.fb[1]);
    fault=OK;
    uint32_t reused=p.fb[0];
    assert(!panel_kms_queue(&p,source,0) && p.fb[0]==reused && p.fb[1]!=reused);
    assert(!panel_kms_complete(&p,0) && front==p.fb[0] && !p.fb[1]);
    assert(tests==2 && displayed==2 && removed==1);
    uint32_t second=front, last_import=next_fb;
    p.in_fence[0]=p.in_fence[1]=18;
    assert(!panel_kms_queue_sync(&p,-1,reused,29) && p.fb[0]==second && p.fb[1]==reused);
    assert(panel_kms_suspend(&p)==-1 && p.fb[1]==reused);
    assert(!panel_kms_complete(&p,0) && front==reused && next_fb==last_import);
    assert(!fake_ioctl(events[0],DRM_IOCTL_MODE_RMFB,&second) && removed==2);
    // Leave the FB registered across display-off. No uncertain
    // disable can release ownership, even if the first mixer is off.
    assert(!panel_kms_suspend(&p) && !p.scanning && !front && !p.fb[0] && removed==2);
    expected_cached=reused;
    fault=REJECT_TEST;
    assert(panel_kms_queue(&p,-1,reused)==-1 && !p.fb[1] && removed==2);
    fault=OK;
    assert(!panel_kms_queue(&p,-1,reused) && !panel_kms_complete(&p,1));
    assert(p.scanning && front==reused && next_fb==last_import && removed==2);
    expected_cached=0;
    uint32_t old=front;
    fault=WRONG_TAG;
    assert(panel_kms_present(&p,source)==-2 && p.fb[0]==old && p.fb[1]==front && removed==2);
    assert(panel_kms_present(&p,source)==-2 && removed==2);
    fault=STUCK_RIGHT;
    assert(panel_kms_blank(&p)==-1 && removed==2);
    fault=OK;
    assert(!panel_kms_blank(&p) && !front && !p.scanning && removed==4);
    assert(!panel_kms_present(&p,source));
    fault=STUCK_RIGHT;
    assert(panel_kms_suspend(&p)==-1 && p.fb[0]==next_fb && removed==4);
    fault=OK;
    assert(!panel_kms_blank(&p) && removed==5);
    // Also cover an ioctl error with uncertain ownership on the first modeset.
    fault=FAIL_REAL;
    assert(panel_kms_present(&p,source)==-2 && front && !p.scanning && p.fb[1]==front);
    assert(!panel_kms_blank(&p) && !front && removed==6);
    assert(!panel_close(&p));
    assert(!close(source) && !close(events[1]));
    puts("panel-kms: XR24 split scale, cursor, flip identity, failed commit, disable OK");
}
