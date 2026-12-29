// SPDX-License-Identifier: GPL-2.0-or-later
// A730 smoke test. Link the server's actual renderer object without the
// hostcall endpoint. No XNU connection, display ownership or CPU rasterizer.
#include "xnu_m2v.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/dma-buf.h>
#include <linux/dma-heap.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

enum { W=67, H=41, SIZE=16384, PAD=0x5d };
extern Xm2vBuffer *yudi_host_buffer_dma16(Xm2vDevice *, void *, uint64_t, int,
                                          uint64_t, Xm2vDeallocatorFn, void *);
extern bool yudi_probe_placement(const Xm2vDevice *, bool);
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"kgsl-check line %d: %s\n",__LINE__,#x); \
    exit(1); } } while (0)

struct plane {
    unsigned pitch, drops;
    int fd;
    unsigned char *bytes;
    Xm2vTexture *tex;
};
static void dropped(void *va, uint64_t len, void *ctx) {
    struct plane *p=ctx;
    CHECK(p->bytes==va && len==H*p->pitch && !p->drops);
    ++p->drops;
}
static void sync_cpu(struct plane *p, uint64_t flags) {
    struct dma_buf_sync s={.flags=flags};
    int r;
    do r=ioctl(p->fd,DMA_BUF_IOCTL_SYNC,&s); while (r<0 && (errno==EINTR || errno==EAGAIN));
    if (r) perror("DMA_BUF_IOCTL_SYNC");
    CHECK(!r);
}
static void init_plane(struct plane *p, Xm2vDevice *dev, int heap, unsigned pitch) {
    struct dma_heap_allocation_data req={.len=SIZE,.fd_flags=O_RDWR|O_CLOEXEC};
    CHECK(pitch>=4*W && pitch*H<=SIZE && !ioctl(heap,DMA_HEAP_IOCTL_ALLOC,&req));
    p->pitch=pitch;
    p->fd=req.fd;
    p->bytes=mmap(NULL,SIZE,PROT_READ|PROT_WRITE,MAP_SHARED,p->fd,0);
    CHECK(p->bytes!=MAP_FAILED);
    sync_cpu(p,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);
    memset(p->bytes,PAD,SIZE);
    sync_cpu(p,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);
    Xm2vBuffer *grant=yudi_host_buffer_dma16(dev,p->bytes,pitch*H,p->fd,SIZE,dropped,p);
    CHECK(grant);
    Xm2vTextureDesc desc={.texture_type=2,.pixel_format=80,.width=W,.height=H,.depth=1,
        .mipmap_level_count=1,.sample_count=1,.array_length=1,.usage=5};
    p->tex=xm2v_buffer_new_iosurface_plane(grant,&desc,0,pitch,false);
    CHECK(p->tex);
    xm2v_buffer_release(grant);
}
static void verify(struct plane *p, unsigned x0) {
    sync_cpu(p,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);
    unsigned errors=0;
    for (unsigned i=0;i<SIZE;++i) {
        unsigned y=i/p->pitch, x=(i%p->pitch)/4, c=i%4;
        int red=x>=x0 && x<x0+39 && y>=2 && y<17;
        unsigned want=(x>=W || y>=H) ? PAD : (c==3 || c==(red?2u:1u)) ? 255 : 0;
        if (p->bytes[i]!=want && !errors++)
            fprintf(stderr,"pitch=%u xy=%u,%u channel=%u got=%u expected=%u\n",
                    p->pitch,x,y,c,p->bytes[i],want);
    }
    sync_cpu(p,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);
    CHECK(!errors);
}
static Xm2vRenderPipeline *pipeline(Xm2vDevice *dev, const char *file, bool sample) {
    FILE *fp=fopen(file,"rb");
    CHECK(fp && !fseek(fp,0,SEEK_END));
    long len=ftell(fp);
    CHECK(len>0 && len<=(16<<20));
    rewind(fp);
    void *data=malloc(len);
    CHECK(data && fread(data,1,len,fp)==(size_t)len && !fclose(fp));
    Xm2vLibrary *lib=xm2v_library_new_with_data(dev,data,len);
    free(data);
    CHECK(lib);
    Xm2vRenderPipelineDesc s={.color_attachment_count=8,.sample_count=1,
        .color_attachments={{.pixel_format=80,.write_mask=15}}};
    s.vertex_function=xm2v_library_new_function(lib,sample?"alv_rect":"cfb_dn_full");
    s.fragment_function=xm2v_library_new_function(lib,sample?"alv_implicit":"cfb_dn_red_early");
    xm2v_library_release(lib);
    CHECK(s.vertex_function && s.fragment_function);
    s.color_attachments[7]=s.color_attachments[0];
    CHECK(!xm2v_render_pipeline_new(dev,&s));
    s.color_attachments[7]=(Xm2vColorAttachmentDesc){0};
    Xm2vRenderPipeline *p=xm2v_render_pipeline_new(dev,&s);
    CHECK(p);
    xm2v_function_release(s.vertex_function);
    xm2v_function_release(s.fragment_function);
    return p;
}
static void submit(Xm2vCommandBuffer *cb) {
    CHECK(xm2v_command_buffer_commit(cb) && xm2v_command_buffer_wait_until_completed(cb,5000)
          && xm2v_command_buffer_status(cb)==4);
    xm2v_command_buffer_release(cb);
}
int main(int argc, char **argv) {
    if (argc!=3) { fputs("usage: kgsl-check red.air alv.air\n",stderr); return 2; }
    setbuf(stdout,NULL);
    int heap=open("/dev/dma_heap/system",O_RDONLY|O_CLOEXEC);
    CHECK(heap>=0);
    Xm2vDevice *dev=xm2v_device_open("-","-","-");
    CHECK(dev);
    Xm2vQueue *q=xm2v_queue_new(dev);
    Xm2vRenderPipeline *solid=pipeline(dev,argv[1],false), *sample=pipeline(dev,argv[2],true);
    Xm2vSamplerDesc sd={.max_anisotropy=1,.normalized_coordinates=true};
    Xm2vSampler *sampler=xm2v_sampler_new(dev,&sd);
    CHECK(q && sampler);
    struct plane a={0},b={0};
    init_plane(&a,dev,heap,320);
    init_plane(&b,dev,heap,384);
    CHECK(!close(heap));
    for (unsigned frame=0;frame<2;++frame) {
        unsigned x0=frame?19:7;
        Xm2vRenderPassDesc pass={.color_attachment_count=8,.color_attachments={{
            .texture=a.tex,.load_action=2,.store_action=1,.clear_g=1,.clear_a=1}}};
        Xm2vCommandBuffer *c=xm2v_command_buffer_new(q);
        CHECK(c);
        pass.color_attachments[7].texture=b.tex;
        CHECK(!xm2v_render_encoder_new(c,&pass));
        pass.color_attachments[7].texture=NULL;
        Xm2vRenderEncoder *e=xm2v_render_encoder_new_with_target(c,&pass,W,H,1,1);
        CHECK(e && xm2v_render_encoder_set_pipeline(e,solid));
        CHECK(xm2v_render_encoder_set_scissor(e,x0,2,39,15));
        CHECK(xm2v_render_encoder_draw_primitives(e,3,0,3,1,0) && xm2v_render_encoder_end(e));
        submit(c);
        // Keep the source on the GPU between passes. Only inspect after the
        // sampling pass retires, so CPU cache maintenance cannot hide a hazard.
        c=xm2v_command_buffer_new(q);
        CHECK(c);
        pass.color_attachments[0].texture=b.tex;
        pass.color_attachments[0].clear_g=0;
        pass.color_attachments[0].clear_b=1;
        for (unsigned i=0;i<2;++i) {
            pass.color_attachments[0].load_action=i?1:2;
            e=xm2v_render_encoder_new_with_target(c,&pass,W,H,1,1);
            CHECK(e && xm2v_render_encoder_set_pipeline(e,sample));
            CHECK(xm2v_render_encoder_set_fragment_texture(e,a.tex,0));
            CHECK(xm2v_render_encoder_set_fragment_sampler(e,sampler,0));
            CHECK(xm2v_render_encoder_set_scissor(e,i?24:0,0,i?W-24:24,H));
            CHECK(xm2v_render_encoder_draw_primitives(e,3,0,6,1,0) && xm2v_render_encoder_end(e));
        }
        if (frame) {
            xm2v_texture_release(a.tex);
            xm2v_texture_release(b.tex);
            xm2v_sampler_release(sampler);
            xm2v_render_pipeline_release(solid);
            xm2v_render_pipeline_release(sample);
            CHECK(!a.drops && !b.drops);
        }
        submit(c);
        verify(&a,x0);
        verify(&b,x0);
        printf("KGSL frame=%u source=%u sampled=%u pitch=320->384 padding=ok\n",frame+1,W*H,W*H);
    }
    CHECK(a.drops==1 && b.drops==1 && yudi_probe_placement(dev,false));
    CHECK(!munmap(a.bytes,SIZE) && !munmap(b.bytes,SIZE) && !close(a.fd) && !close(b.fd));
    xm2v_queue_release(q);
    xm2v_device_release(dev);
    puts("KGSL check: 2 AIR programs, 4 completed commits, 6 draws, 2 grants retired");
    return 0;
}
