// SPDX-License-Identifier: GPL-2.0-or-later
// CPU-only selection test. No device, driver, or GL context.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
#include "request.h"

extern bool xr_fdgl_try(struct xr_ring *);
int fdgl_draw(const struct fdgl_ink *ink, const struct fdgl_mesh *mesh, struct fdgl_pixels *pixels) {
    (void)ink; (void)mesh; (void)pixels;
    abort(); // Neither the ordinary OPEN nor malformed inputs may draw.
}

int main(void) {
    struct xr_ring *ring=mmap(NULL,sizeof *ring,PROT_READ|PROT_WRITE,
                              MAP_ANONYMOUS|MAP_SHARED,-1,0);
    assert(ring!=MAP_FAILED);
    xr_ring_init(ring,1);
    assert(!xr_ring_supports(ring,FDGL_FEATURE));
    struct xr_hdr open={OP_xm2v_device_open,0,16,9}, received;
    const uint64_t payload[2]={1,XR_VERSION};
    uint64_t readback[2];
    assert(xr_ring_write(ring,false,&open,sizeof open));
    assert(xr_ring_write(ring,false,payload,sizeof payload));
    assert(!xr_fdgl_try(ring));
    assert(!atomic_load(&ring->lane[0].consumer) && !atomic_load(&ring->lane[1].producer));
    assert(xr_ring_read(ring,false,&received,sizeof received));
    assert(xr_ring_read(ring,false,readback,sizeof readback));
    assert(!memcmp(&received,&open,sizeof open) && !memcmp(payload,readback,sizeof payload));
    for (int i=0;i<9;i++) {
        xr_ring_init(ring,2+i);
        struct fdgl_request q={.header={FDGL_DRAW2,XR_VERSION,8,17},
                                .ink={{{1,2,3,255},{2,3,4,255}}}};
        if (i==0) q.header.pad++;
        if (i==1) q.header.len=UINT64_MAX;
        if (i==2) q.header.req=XR_CALLBACK;
        if (i==3) q.ink.rgba[0][3]=0;
        if (i<4) {
            assert(xr_ring_write(ring,false,&q,sizeof q));
        } else {
            struct fdgl_batch b={.q=q,.mesh={.vertex="#version 150\nA",.fragment="#version 150\nB"}};
            b.q.header.op=FDGL_DRAW_MESH;
            b.q.header.len+=sizeof b.mesh;
            if (i==4) b.q.header.len--;
            if (i==5) b.mesh.xy[0][1]=__builtin_nanf("");
            if (i==6) memset(b.mesh.vertex,'a',sizeof b.mesh.vertex);
            if (i==7) b.mesh.fragment[0]='!';
            assert(xr_ring_write(ring,false,&b,sizeof b-(i==8)));
        }
        pid_t child=fork();
        assert(child>=0);
        if (!child) _exit(xr_fdgl_try(ring) ? 99 : 98);
        int status;
        assert(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==2);
        assert(atomic_load(&ring->stopped) && !atomic_load(&ring->lane[1].producer));
    }
    munmap(ring,sizeof *ring);
    puts("M2V OPEN unchanged, nine invalid requests rejected before GL");
}
