// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "kms.h"
#include <poll.h>
#include <sys/stat.h>

enum { PANEL_SRC_PITCH = PANEL_SRC_WIDTH * 4 };
_Static_assert(PANEL_SRC_WIDTH % YUDI_MIXERS == 0 && WIDTH % YUDI_MIXERS == 0 &&
               PANEL_SRC_WIDTH * HEIGHT == PANEL_SRC_HEIGHT * WIDTH,
               "both DSI mixers must have the same scale");

static inline int panel_kms_setup(struct panel *p, const char *path) {
    return setup_pipeline(p, path, 1);
}

static int panel_kms_error(const char *where, int status) {
    int saved=errno;
    fprintf(stderr,"YUDI_PANEL_KMS_ERROR stage=%s errno=%d status=%d\n",where,saved,status);
    errno=saved;
    return status;
}

// The DRM fd is private to this thread. Cursor flips never request an event.
// Only the one pending desktop commit can produce a completion for this FB.
static int panel_kms_wait(struct panel *p, uint32_t fb) {
    struct pollfd q={.fd=p->fd,.events=POLLIN};
    struct drm_event_vblank e;
    int n;
    do n=poll(&q,1,1000); while (n<0 && errno==EINTR);
    if (n<0) return -1;
    if (!n || q.revents!=POLLIN) {errno=n ? EIO : ETIMEDOUT;return -1;}
    ssize_t bytes;
    do bytes=read(p->fd,&e,sizeof(e)); while (bytes<0 && errno==EINTR);
    if (bytes<0) return -1;
    if (bytes!=sizeof(e) || e.base.length!=sizeof(e) ||
        e.base.type!=DRM_EVENT_FLIP_COMPLETE || e.user_data!=fb || e.crtc_id!=p->crtc) {
        errno=EPROTO;
        return -1;
    }
    return 0;
}

static int panel_kms_check(struct panel *p, uint32_t fb) {
    for (unsigned i=0; i<YUDI_MIXERS; ++i) {
        struct drm_mode_get_plane pl={.plane_id=p->planes[i].id};
        if (ioctl(p->fd,DRM_IOCTL_MODE_GETPLANE,&pl)) return -1;
        if (pl.fb_id!=fb || pl.crtc_id!=(fb ? p->crtc : 0)) {errno=EIO;return -1;}
    }
    return 0;
}

static int panel_kms_drop(struct panel *p, unsigned slot) {
    if (p->fb[slot] && ioctl(p->fd,DRM_IOCTL_MODE_RMFB,&p->fb[slot])) return -1;
    p->fb[slot]=0;
    return 0;
}

// The caller owns both xnufb leases and DMA-BUF fds. fb[0] remains the
// confirmed front for yc_flip(...,0,false). fb[1] is never a write target.
//  0  the old front can be retired
// -1  no real commit attempted, only the incoming frame can be retired
// -2  retain both frames until a confirmed blank
static int panel_kms_present(struct panel *p, int dmabuf_fd) {
    if (!p->direct || p->fb[1] || p->gem[1]) {
        errno=EBUSY;
        return panel_kms_error("pending",-2);
    }
    struct stat st;
    if (fstat(dmabuf_fd,&st)) return panel_kms_error("stat",-1);
    if (st.st_size!=PANEL_SRC_PITCH*PANEL_SRC_HEIGHT) {
        errno=EINVAL;
        return panel_kms_error("size",-1);
    }
    struct drm_prime_handle h={.fd=dmabuf_fd};
    if (ioctl(p->fd,DRM_IOCTL_PRIME_FD_TO_HANDLE,&h)) return panel_kms_error("prime",-1);
    // BGRA bytes in memory. The DPU ignores the desktop alpha and composites
    // the separate AR24 cursor. Both mixers use this same XR24 framebuffer.
    struct drm_mode_fb_cmd2 fb={.width=PANEL_SRC_WIDTH,.height=PANEL_SRC_HEIGHT,
        .pixel_format=DRM_FORMAT_XRGB8888,.handles={h.handle},.pitches={PANEL_SRC_PITCH}};
    int add=ioctl(p->fd,DRM_IOCTL_MODE_ADDFB2,&fb);
    int saved=errno;
    if (!add) p->fb[1]=fb.fb_id;
    // The FB holds its own object reference. Never leave a PRIME handle in
    // the file's cache to alias the same pages when an IOSurface is reused.
    struct drm_gem_close close_gem={.handle=h.handle};
    if (ioctl(p->fd,DRM_IOCTL_GEM_CLOSE,&close_gem)) {
        p->gem[1]=h.handle;
        return panel_kms_error("gem-close",-2);
    }
    if (add) {errno=saved;return panel_kms_error("addfb2",-1);}

    int first=!p->scanning;
    if (first && commit(p,1,1)) {
        saved=errno;
        if (panel_kms_drop(p,1)) return panel_kms_error("test-rmfb",-2);
        errno=saved;
        return panel_kms_error("test",-1);
    }
    if (commit_planes(p,1,0,(struct transaction){.flip=fb.fb_id}))
        return panel_kms_error("atomic",-2);
    if (panel_kms_wait(p,fb.fb_id)) return panel_kms_error("complete",-2);
    if (first) {
        if (panel_kms_check(p,fb.fb_id)) return panel_kms_error("readback",-2);
        printf("YUDI_PANEL_KMS_ACTIVE crtc=%u left=%u right=%u fb=%u format=XR24 "
               "src=%dx%d stride=%d dst=%dx%d hz=%u\n",
               p->crtc,p->planes[0].id,p->planes[1].id,fb.fb_id,
               PANEL_SRC_WIDTH,PANEL_SRC_HEIGHT,PANEL_SRC_PITCH,WIDTH,HEIGHT,p->hz);
    }
    if (panel_kms_drop(p,0)) return panel_kms_error("retire",-2);
    p->fb[0]=p->fb[1];
    p->fb[1]=0;
    return 0;
}

// Disable the cursor first. Even when completion is uncertain, a successful
// blocking disable plus both plane readbacks allows all leases to be returned.
static int panel_kms_blank(struct panel *p) {
    if (!p->scanning && !p->fb[0] && !p->fb[1]) return 0;
    if (commit(p,-1,0) || panel_kms_check(p,0)) return panel_kms_error("disable",-1);
    if (panel_kms_drop(p,0) || panel_kms_drop(p,1)) return panel_kms_error("rmfb",-1);
    return 0;
}
