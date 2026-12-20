// SPDX-License-Identifier: GPL-2.0-or-later
// A dedicated test build of hostcall.c uses the same worker entry point,
// ring, ownership and close path. No Vulkan device and no second listener.
#include <stdio.h>
#include <unistd.h>
#include "request.h"
#include <math.h>

static bool valid_shader(const char *src,size_t capacity) {
    return memchr(src,0,capacity) && !strncmp(src,"#version 150\n",13);
}

static bool valid_mesh(const struct fdgl_mesh *m) {
    for (unsigned v=0;v<6;v++)
        for (unsigned k=0;k<2;k++)
            if (!isfinite(m->xy[v][k]) || fabsf(m->xy[v][k])>1.f) return false;
    return valid_shader(m->vertex,sizeof m->vertex) &&
           valid_shader(m->fragment,sizeof m->fragment);
}

bool xr_fdgl_try(struct xr_ring *ring) {
    struct fdgl_request q;
    struct fdgl_response a = {0};
    atomic_store_explicit(&ring->capabilities, XR_CAP_TAG | FDGL_FEATURE | FDGL_MESH_FEATURE, memory_order_release);
    // Published v4 command headers always start at byte zero on OPEN.
    // Peek only. A different opcode goes to the normal decoder unchanged.
    uint32_t op;
    size_t n=xr_ring_available(ring,&ring->lane[0],0,false,true);
    if (!n) return true;
    if (n<sizeof op) return false;
    memcpy(&op,ring->bytes[0],sizeof op);
    bool mesh=op==FDGL_DRAW_MESH;
    if (!mesh && op!=FDGL_DRAW2) return false;
    struct fdgl_mesh vertices;
    // One producer release publishes the entire batch, just as in the v4 client.
    size_t expected=sizeof q+(mesh ? sizeof vertices : 0);
    if (n!=expected) { xr_ring_stop(ring); _exit(2); }
    if (!xr_ring_read(ring,false,&q,sizeof q)) return true;
    if (q.header.op!=op || q.header.pad!=XR_VERSION || !q.header.req ||
        q.header.req==XR_CALLBACK || q.header.len!=expected-sizeof q.header ||
        q.ink.rgba[0][3]!=255 || q.ink.rgba[1][3]!=255 ||
        !memcmp(q.ink.rgba[0], q.ink.rgba[1], 4)) {
        fprintf(stderr,"fdgl invalid draw\n");
        xr_ring_stop(ring);
        _exit(2);
    }
    if (mesh && (!xr_ring_read(ring,false,&vertices,sizeof vertices) || !valid_mesh(&vertices))) {
        xr_ring_stop(ring);
        _exit(2);
    }
    a.header.req=q.header.req;
    int rc=fdgl_draw(&q.ink,mesh ? &vertices : NULL,&a.pixels);
    a.header.len=rc ? 0 : sizeof a.pixels;
    fprintf(stderr,"fdgl worker=%ld req=%llu rc=%d\n",(long)getpid(),
            (unsigned long long)q.header.req,rc);
    if (!xr_ring_write(ring,true,&a,sizeof a.header+a.header.len)) return true;
    // Let the client consume the reply before the host reclaims its ring.
    unsigned char extra;
    if (xr_ring_read(ring,false,&extra,1)) _exit(2);
    return true;
}
