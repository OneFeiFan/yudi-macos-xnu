// SPDX-License-Identifier: GPL-2.0-or-later
// Real libxnu_m2v_remote.so client in a different process from the decoder.
#include "xnu_m2v.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef YUDI_RING_CHECK
extern void ring_sync(void *, bool);
#define SOURCE "B13 KGSL"
#else
#define ring_sync(addr, begin) ((void)0)
#define SOURCE "B13 software model"
#endif

extern Xm2vTexture *xr_new_shared_plane(Xm2vDevice *, uint64_t, const Xm2vTextureDesc *,
                                        uint64_t, Xm2vBuffer **);

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *fp = fopen(argv[1], "rb");
    assert(fp && !fseek(fp, 0, SEEK_END));
    long len = ftell(fp);
    assert(len > 0 && len <= (16 << 20));
    rewind(fp);
    void *bytes = malloc(len);
    assert(bytes && fread(bytes, 1, len, fp) == (size_t)len && !fclose(fp));
    Xm2vDevice *d = xm2v_device_open("-", "-", "-");
    assert(d);
#ifdef YUDI_RING_CHECK
    char name[128]={0};
    assert(xm2v_device_name(d,name,sizeof name) && !strcmp(name,"direct B13 Turnip KGSL test"));
#endif
    Xm2vQueue *q = xm2v_queue_new(d);
    Xm2vLibrary *lib = xm2v_library_new_with_data(d, bytes, len);
    free(bytes);
    assert(q && lib && xm2v_library_function_count(lib) >= 2);
    Xm2vFunction *v = xm2v_library_new_function(lib, "cfb_dn_full");
    Xm2vFunction *f = xm2v_library_new_function(lib, "cfb_dn_red_early");
    assert(v && f);
    xm2v_library_release(lib);
    Xm2vRenderPipelineDesc p = {.vertex_function = v, .fragment_function = f,
        .color_attachment_count = 1, .sample_count = 1,
        .color_attachments = {{.pixel_format = 80, .write_mask = 15}}};
    Xm2vRenderPipeline *pso = xm2v_render_pipeline_new(d, &p);
    assert(pso);
    xm2v_function_release(v);
    xm2v_function_release(f);
    // First cancel an encoded pass, then render two different extents.
    for (unsigned i = 0; i < 3; ++i) {
        unsigned w = i==2 ? 73 : 67, h = i==2 ? 47 : 41, pitch = i==2 ? 384 : 320, span = pitch * h;
        Xm2vTextureDesc s = {.texture_type=2, .pixel_format=80, .width=w, .height=h, .depth=1,
            .mipmap_level_count=1, .sample_count=1, .array_length=1, .usage=5};
        Xm2vBuffer *b = NULL;
        Xm2vTexture *t = xr_new_shared_plane(d, span, &s, pitch, &b);
        assert(t && b && xm2v_buffer_length(b) == span);
        unsigned char *base = xm2v_buffer_contents(b);
        assert(base);
        ring_sync(base,true);
        memset(base, 0xa5, span);
        ring_sync(base,false);
        xm2v_buffer_did_modify_range(b, 0, span);
        Xm2vCommandBuffer *c = xm2v_command_buffer_new(q);
        assert(c);
        Xm2vRenderPassDesc pass = {.color_attachment_count = 1, .color_attachments = {{
            .texture=t, .load_action=2, .store_action=1, .clear_g=1, .clear_a=1}}};
        Xm2vRenderEncoder *e = xm2v_render_encoder_new(c, &pass);
        assert(e && xm2v_render_encoder_set_pipeline(e, pso));
        // Three disjoint regions and one index grant. A non-indexed fallback
        // would paint the green strip red. The final 32-bit range ends exactly
        // at the grant limit. Release the client reference before submit.
        Xm2vBuffer *index = xm2v_buffer_new(d, 32, 0, NULL);
        assert(index && xm2v_buffer_length(index) == 32);
        unsigned char *mem = xm2v_buffer_contents(index);
        assert(mem);
        ring_sync(mem,true);
        const uint16_t triangle[3] = {0,1,2};
        const uint32_t reverse[3] = {3,2,1};
        memset(mem,0,32);
        memcpy(mem+2,triangle,sizeof(triangle));
        memcpy(mem+20,reverse,sizeof(reverse));
        ring_sync(mem,false);
        xm2v_buffer_did_modify_range(index,0,32);
        assert(xm2v_render_encoder_set_scissor(e,0,0,19,h));
        assert(xm2v_render_encoder_draw_indexed_primitives(e,3,3,0,index,2,1,0,0));
        assert(xm2v_render_encoder_set_scissor(e,19,0,11,h));
        assert(xm2v_render_encoder_draw_indexed_primitives(e,3,3,0,index,8,1,0,0));
        assert(xm2v_render_encoder_set_scissor(e,30,0,w-30,h));
        assert(xm2v_render_encoder_draw_indexed_primitives(e,3,3,1,index,20,1,-1,2));
        xm2v_buffer_release(index);
        assert(xm2v_render_encoder_end(e));
        xm2v_texture_release(t);
        if (i == 2) xm2v_render_pipeline_release(pso);
        assert(xm2v_command_buffer_status(c) == 0);
        ring_sync(base,true);
        for (unsigned j=0; j<span; ++j) assert(base[j] == 0xa5);
        if (!i) {
            xm2v_command_buffer_release(c);
            // The query flushes deferred release before reading the plane.
            assert(xm2v_last_error());
            for (unsigned j=0; j<span; ++j) assert(base[j] == 0xa5);
            ring_sync(base,false);
            xm2v_buffer_release(b);
            puts(SOURCE " cancelled=1 unchanged=1");
            continue;
        }
        ring_sync(base,false);
        assert(xm2v_command_buffer_commit(c));
        assert(xm2v_command_buffer_wait_until_scheduled(c));
        assert(xm2v_command_buffer_wait_until_completed(c, 5000));
        assert(xm2v_command_buffer_status(c) == 4);
        ring_sync(base,true);
        for (unsigned y=0; y<h; ++y) {
            const unsigned char *row = base + pitch*y;
            for (unsigned x=0; x<w; ++x) {
                const char *want = x>=19 && x<30 ? "\0\377\0\377" : "\0\0\377\377";
                assert(!memcmp(row+4*x,want,4));
            }
            for (unsigned k=4*w; k<pitch; ++k) assert(row[k] == 0xa5);
        }
        ring_sync(base,false);
        printf(SOURCE " frame=%u pixels=%u pitch=%u padding=ok status=4 indexed=16+32 base=-1 degenerate=green\n", i, w*h, pitch);
        xm2v_command_buffer_release(c);
        xm2v_buffer_release(b);
    }
    xm2v_queue_release(q);
    xm2v_device_release(d);
}
