// SPDX-License-Identifier: GPL-3.0-or-later
// yudi recovery only. No framebuffer CPU mapping, no intermediate compositor.
#pragma once
#include <errno.h>
#include <fcntl.h>
#include <linux/dma-heap.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <drm.h>
#include <drm_fourcc.h>

#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
#define PTR(p) ((uintptr_t)(p))
enum { WIDTH = 2880, HEIGHT = 1800, PITCH = WIDTH * 4, SLOTS = 2, YUDI_MIXERS = 2 };
enum { PANEL_SRC_WIDTH = 1280, PANEL_SRC_HEIGHT = 800 };
struct plane {
    uint32_t id, prop[11];
};
struct panel {
    int fd, dma[SLOTS];
    uint32_t fb[SLOTS], gem[SLOTS], conn, crtc, blob, route, mode, active, hz;
    struct plane planes[YUDI_MIXERS];
    unsigned count;
    int scanning, direct;
    uint32_t in_fence[YUDI_MIXERS];
};

struct transaction {
    uint32_t ids[3 + YUDI_MIXERS], counts[3 + YUDI_MIXERS], keys[64];
    uint64_t values[64];
    uint32_t n, total;
    uint64_t flip;
    unsigned nonblock;
    unsigned acquire_plus_one; // zero-initialized cursor and modeset transactions never inherit an fd
};

static int put(struct transaction *t, uint32_t obj, uint32_t key, uint64_t value) {
    if (!key || !obj || t->total >= COUNT(t->keys)) return -1;
    if (!t->n || t->ids[t->n-1] != obj) {
        if (t->n >= COUNT(t->ids)) return -1;
        t->ids[t->n++] = obj;
    }
    t->counts[t->n-1]++;
    t->keys[t->total] = key;
    t->values[t->total++] = value;
    return 0;
}

// Adjacent source rectangles describe one DMA-BUF on the split DSI panel.
// Keep the previous scanout until KMS completes the matching flip.
// t may already contain one overlay. A cursor-only flip reuses the two
// still-scanning desktop halves, never the consumer's next write target.
static int commit_planes(struct panel *p, int slot, int test, struct transaction t) {
    int enable = slot >= 0, initial = !p->scanning || !enable;
    if (slot >= SLOTS || p->count != YUDI_MIXERS) return -1;
    // Include the route on every flip, like minuitwrp update_plane_fb().
    // Both SDE mixers must switch to the same buffer in one transaction.
    if (put(&t, p->conn, p->route, enable ? p->crtc : 0)) return -1;
    if (initial && (put(&t, p->crtc, p->mode, enable ? p->blob : 0) ||
                    put(&t, p->crtc, p->active, enable))) return -1;
    // Explicitly include the CRTC whose completion will retire the old lease.
    if (!initial && t.flip && put(&t, p->crtc, p->active, 1)) return -1;
    for (unsigned i=0; i<p->count; ++i) {
        const struct plane *plane = &p->planes[i];
        const uint32_t *key = plane->prop;
        const unsigned w = WIDTH / p->count, x = i * w;
        if (put(&t, plane->id, key[0], enable ? p->fb[slot] : 0)) return -1;
        if (t.acquire_plus_one &&
            put(&t,plane->id,p->in_fence[i],t.acquire_plus_one-1)) return -1;
        if (!initial) continue;
        if (put(&t, plane->id, key[1], enable ? p->crtc : 0)) return -1;
        if (!enable) continue;
        const unsigned sw = p->direct ? PANEL_SRC_WIDTH / p->count : w;
        const unsigned sh = p->direct ? PANEL_SRC_HEIGHT : HEIGHT;
        uint64_t rect[] = {(i*sw)<<16, 0, sw<<16, sh<<16, x, 0, w, HEIGHT};
        for (unsigned j=0; j<COUNT(rect); ++j)
            if (put(&t, plane->id, key[2+j], rect[j])) return -1;
        if (key[10] && put(&t, plane->id, key[10], i/2)) return -1;
    }
    struct drm_mode_atomic a = {
        .flags=DRM_MODE_ATOMIC_ALLOW_MODESET | (t.nonblock ? DRM_MODE_ATOMIC_NONBLOCK : 0) |
               (test ? DRM_MODE_ATOMIC_TEST_ONLY :
                                                t.flip ? DRM_MODE_PAGE_FLIP_EVENT : 0),
        .user_data=t.flip,
        .count_objs=t.n, .objs_ptr=PTR(t.ids), .count_props_ptr=PTR(t.counts),
        .props_ptr=PTR(t.keys), .prop_values_ptr=PTR(t.values)
    };
    if (ioctl(p->fd, DRM_IOCTL_MODE_ATOMIC, &a)) return -1;
    if (!test) p->scanning = enable;
    return 0;
}

static int commit(struct panel *p, int slot, int test) {
    return commit_planes(p, slot, test, (struct transaction){0});
}

static int discover_props(int fd, uint32_t obj, uint32_t type,
                          const char *const *names, uint32_t *keys, unsigned n) {
    uint32_t ids[256];
    uint64_t vals[256];
    struct drm_mode_obj_get_properties request = {
        .obj_id=obj, .obj_type=type, .count_props=COUNT(ids),
        .props_ptr=PTR(ids), .prop_values_ptr=PTR(vals)
    };
    if (ioctl(fd, DRM_IOCTL_MODE_OBJ_GETPROPERTIES, &request) ||
        request.count_props > COUNT(ids)) return -1;
    for (unsigned i=0; i<request.count_props; ++i) {
        struct drm_mode_get_property prop = {.prop_id=ids[i]};
        if (ioctl(fd, DRM_IOCTL_MODE_GETPROPERTY, &prop)) return -1;
        for (unsigned j=0; j<n; ++j) {
            if (!strncmp(prop.name, names[j], sizeof(prop.name)) &&
                !(prop.flags & DRM_MODE_PROP_IMMUTABLE)) keys[j]=ids[i];
        }
    }
    // zpos may be absent or immutable.
    for (unsigned j=0; j<n; ++j) if (!keys[j] && strcmp(names[j], "zpos")) return -1;
    return 0;
}

static int target(struct panel *p, unsigned i, int heap) {
    struct dma_heap_allocation_data a = {
        .len=((uint64_t)PITCH * ((HEIGHT+63)&~63) + 65535) & ~65535ULL,
        .fd_flags=O_RDWR|O_CLOEXEC
    };
    if (ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &a)) return -1;
    p->dma[i]=(int)a.fd;
    struct drm_prime_handle h = {.fd=p->dma[i]};
    if (ioctl(p->fd, DRM_IOCTL_PRIME_FD_TO_HANDLE, &h)) return -1;
    p->gem[i]=h.handle;
    struct drm_mode_fb_cmd2 fb = {.width=WIDTH, .height=HEIGHT,
        .pixel_format=DRM_FORMAT_XBGR8888, .handles={h.handle}, .pitches={PITCH}};
    if (ioctl(p->fd, DRM_IOCTL_MODE_ADDFB2, &fb)) return -1;
    p->fb[i]=fb.fb_id;
    return 0;
}

static int panel_close(struct panel *p) {
    int rc=0;
    if (p->fd < 0) return 0;
    if (p->scanning && commit(p,-1,0)) rc=-1;
    for (int i=0; i<SLOTS; ++i) {
        if (p->fb[i]) ioctl(p->fd, DRM_IOCTL_MODE_RMFB, &p->fb[i]);
        if (p->gem[i]) {
            struct drm_gem_close h = {.handle=p->gem[i]};
            ioctl(p->fd, DRM_IOCTL_GEM_CLOSE, &h);
        }
        if (p->dma[i]>=0) close(p->dma[i]);
    }
    if (p->blob) {
        struct drm_mode_destroy_blob b={.blob_id=p->blob};
        ioctl(p->fd, DRM_IOCTL_MODE_DESTROYPROPBLOB, &b);
    }
    close(p->fd);
    p->fd=-1;
    return rc;
}

// Follow OrangeFox's first preferred mode (otherwise the first mode).
// Choosing by refresh can change the porch / vtotal even at identical size.
static const struct drm_mode_modeinfo *panel_mode(
        const struct drm_mode_modeinfo *modes, unsigned count) {
    if (!count) return NULL;
    unsigned i=0;
    while (i<count && !(modes[i].type & DRM_MODE_TYPE_PREFERRED)) ++i;
    const struct drm_mode_modeinfo *m=&modes[i<count ? i : 0];
    return m->hdisplay==WIDTH && m->vdisplay==HEIGHT && m->vrefresh ? m : NULL;
}

static int setup_pipeline(struct panel *p, const char *path, int direct) {
    *p=(struct panel){.fd=-1,.dma={-1,-1},.direct=direct};
    int fd=p->fd=open(path,O_RDWR|O_CLOEXEC);
    if (fd<0) return -1;
    struct drm_set_client_cap cap={.capability=DRM_CLIENT_CAP_ATOMIC,.value=1};
    if (ioctl(fd,DRM_IOCTL_SET_MASTER,0) || ioctl(fd,DRM_IOCTL_SET_CLIENT_CAP,&cap)) return -1;
    uint32_t crtcs[32], connectors[32], plane_ids[64];
    struct drm_mode_card_res r={.crtc_id_ptr=PTR(crtcs),.count_crtcs=COUNT(crtcs),
        .connector_id_ptr=PTR(connectors),.count_connectors=COUNT(connectors)};
    if (ioctl(fd, DRM_IOCTL_MODE_GETRESOURCES,&r) ||
        r.count_crtcs>COUNT(crtcs) || r.count_connectors>COUNT(connectors)) return -1;
    unsigned crtc_bit=0;
    for (unsigned i=0; i<r.count_connectors && !crtc_bit; ++i) {
        struct drm_mode_modeinfo modes[256];
        uint32_t encoders[32];
        struct drm_mode_get_connector c={.connector_id=connectors[i],
            .modes_ptr=PTR(modes),.count_modes=COUNT(modes),.encoders_ptr=PTR(encoders),
            .count_encoders=COUNT(encoders)};
        if (ioctl(fd,DRM_IOCTL_MODE_GETCONNECTOR,&c) || c.connection!=1 ||
            c.connector_type!=DRM_MODE_CONNECTOR_DSI || c.count_modes>COUNT(modes) ||
            c.count_encoders>COUNT(encoders)) continue;
        const struct drm_mode_modeinfo *m=panel_mode(modes,c.count_modes);
        if (!m) continue;
        for (unsigned j=0; j<c.count_encoders && !crtc_bit; ++j) {
            struct drm_mode_get_encoder enc={.encoder_id=encoders[j]};
            if (ioctl(fd,DRM_IOCTL_MODE_GETENCODER,&enc)) continue;
            for (unsigned k=0;k<r.count_crtcs;++k) {
                if (!(enc.possible_crtcs & (1u<<k))) continue;
                crtc_bit=1u<<k; p->crtc=crtcs[k]; break;
            }
        }
        if (!crtc_bit) continue;
        p->conn=c.connector_id;
        p->hz=m->vrefresh;
        printf("YUDI_NATIVE_MODE name=%.32s clock=%u htotal=%u vtotal=%u preferred=%d\n",
               m->name,m->clock,m->htotal,m->vtotal,!!(m->type & DRM_MODE_TYPE_PREFERRED));
        struct drm_mode_create_blob b={.length=sizeof(*m),.data=PTR(m)};
        if (ioctl(fd, DRM_IOCTL_MODE_CREATEPROPBLOB,&b)) return -1;
        p->blob=b.blob_id;
    }
    if (!crtc_bit) return -1;
    const char *route[]={"CRTC_ID"}, *mode[]={"MODE_ID","ACTIVE"};
    uint32_t mode_ids[2]={0};
    if (discover_props(fd,p->conn,DRM_MODE_OBJECT_CONNECTOR,route,&p->route,1) ||
        discover_props(fd,p->crtc,DRM_MODE_OBJECT_CRTC,mode,mode_ids,2)) return -1;
    p->mode=mode_ids[0]; p->active=mode_ids[1];
    const char *plane_props[]={"FB_ID","CRTC_ID","SRC_X","SRC_Y","SRC_W","SRC_H",
                               "CRTC_X","CRTC_Y","CRTC_W","CRTC_H","zpos"};
    struct drm_mode_get_plane_res pr={.plane_id_ptr=PTR(plane_ids),.count_planes=COUNT(plane_ids)};
    if (ioctl(fd,DRM_IOCTL_MODE_GETPLANERESOURCES,&pr) || pr.count_planes>COUNT(plane_ids)) return -1;
    unsigned usable=0;
    for (unsigned i=0; i<pr.count_planes && usable<YUDI_MIXERS; ++i) {
        uint32_t formats[256];
        struct drm_mode_get_plane pl={.plane_id=plane_ids[i], .format_type_ptr=PTR(formats),
                                      .count_format_types=COUNT(formats)};
        if (ioctl(fd,DRM_IOCTL_MODE_GETPLANE,&pl) || !(pl.possible_crtcs & crtc_bit) ||
            pl.count_format_types>COUNT(formats) || pl.crtc_id) continue;
        unsigned j=0;
        const uint32_t format=direct ? DRM_FORMAT_XRGB8888 : DRM_FORMAT_XBGR8888;
        while (j<pl.count_format_types && formats[j]!=format) ++j;
        if (j==pl.count_format_types) continue;
        struct plane candidate={.id=pl.plane_id};
        if (!discover_props(fd,pl.plane_id,DRM_MODE_OBJECT_PLANE,plane_props,candidate.prop,11))
            p->planes[usable++]=candidate;
    }
    // On yudi each 1440-wide mixer needs its own half of the same linear
    // image. A single 2880-wide plane passes TEST_ONLY but underruns on DSI.
    if (usable!=YUDI_MIXERS) {errno=ENODEV;return -1;}
    p->count=usable;
    // The direct path tests the actual imported first frame. No target heap.
    if (direct) return 0;
    int heap=open("/dev/dma_heap/system",O_RDONLY|O_CLOEXEC);
    if (heap<0) return -1;
    int rc=target(p,0,heap) || target(p,1,heap);
    close(heap);
    if (rc) return -1;
    return commit(p,0,1) || commit(p,1,1) ? -1 : 0;
}

static inline int setup(struct panel *p, const char *path) {
    return setup_pipeline(p, path, 0);
}
