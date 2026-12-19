// SPDX-License-Identifier: GPL-2.0-or-later
#include "client.c"
#include <assert.h>
static struct xr_ring r;
static uint8_t staging[XR_OUT];
size_t encode(uint8_t *out, const uint64_t *a, size_t off, size_t room, int variant) {
    xr_ring_init(&r, 17);
    command_view.base = &r;
    xr_out = staging;
    assert(!xr_batch.staged && !xr_outn);
    atomic_store(&r.lane[0].consumer, off + room - XR_CHANNEL);
    atomic_store(&r.lane[0].producer, off);
    atomic_store(&r.render_schema, XR_RENDER8_SCHEMA ^ (variant==1));
    atomic_store(&r.capabilities, XR_CAP_TAG | XR_CAP_RENDER8);
    struct xh cb={.kind=K_Xm2vCommandBuffer,.id=5};
    struct xh enc={.kind=K_Xm2vRenderEncoder,.id=1,.parent=&cb};
    struct xh other={.kind=K_Xm2vRenderEncoder,.id=6,.parent=&cb};
    struct xh b={.kind=K_Xm2vBuffer,.id=2,.mem=staging};
    assert(xm2v_render_encoder_set_vertex_buffer((void*)&enc,variant==2?NULL:(void*)&b,a[0],a[1]));
    assert(atomic_load(&r.lane[0].producer)==off);
    if (variant==3) xr_flush();
    if (variant==4) assert(xm2v_render_encoder_set_cull_mode((void*)&enc,0));
    assert(xm2v_render_encoder_draw_primitives((void*)(variant==5?&other:&enc),a[2],a[3],a[4],a[5],a[6]));
    if(variant!=3) assert(atomic_load(&r.lane[0].producer)==off);
    assert(cb.nref==(variant==2?0:1));
    if(cb.nref) assert(cb.ref[0]==&b && !cb.refw[0]);
    free(cb.ref); free(cb.refw);
    atomic_store(&r.lane[0].consumer, off);
    xr_flush();
    size_t len=atomic_load(&r.lane[0].producer)-off;
    assert(len && len<=224 && xr_ring_read(&r,false,out,len));
    return len;
}
