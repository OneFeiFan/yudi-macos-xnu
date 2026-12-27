// SPDX-License-Identifier: GPL-2.0-or-later
// Only the input SPIR-V and CPU ICD are test-specific. All object retention,
// Metal enum mapping, rendering, imported memory, copy and fence paths are shared.
#include "check-lvp.cc"
#include <cassert>
#include <dlfcn.h>

static int dropped;
static void gone(void *, uint64_t, void *) { ++dropped; }

static Xm2vRenderPipeline *layer(Xm2vDevice *dev, Xm2vColorAttachmentDesc color) {
    const air_module v{vert,sizeof(vert)/4,"main"}, f{frag,sizeof(frag)/4,"main"};
    VkPipelineColorBlendAttachmentState state{};
    assert(map_color(color,state));
    auto *p=take_pipeline(dev,dev->make_pipeline(&v,&f,&state));
    assert(p);
    return p;
}

int main(int argc, char **argv) {
    constexpr unsigned width=12,height=6,stride=64,span=height*stride;
    Xm2vColorAttachmentDesc alpha{};
    alpha.pixel_format=80;
    alpha.blending_enabled=true;
    alpha.src_rgb_blend=alpha.src_alpha_blend=1;
    alpha.dst_rgb_blend=alpha.dst_alpha_blend=5;
    alpha.write_mask=15;
    auto mask=alpha;
    mask.blending_enabled=false;
    mask.write_mask=8; // Metal red only
    auto constant=alpha;
    constant.src_rgb_blend=13; // constant alpha
    constant.dst_rgb_blend=0;
    constant.src_alpha_blend=0;
    constant.dst_alpha_blend=1;
    auto bad=alpha;
    VkPipelineColorBlendAttachmentState vk{};
    bad.src_rgb_blend=15;
    assert(!map_color(bad,vk));
    bad=alpha; bad.write_mask=16;
    assert(!map_color(bad,vk));
    bad=alpha; bad.alpha_blend_op=5;
    assert(!map_color(bad,vk));
    for (unsigned bit=0;bit<4;++bit) {
        bad=alpha; bad.write_mask=1u<<bit;
        assert(map_color(bad,vk) && vk.colorWriteMask==(8u>>bit));
    }
    auto *dev=xm2v_device_open("-","-","-");
    assert(dev && argc==2);
    // Keep the already loaded CPU ICD mapped through the LSan exit check.
    // Preserve driver global roots when Vulkan would otherwise unload
    // the DSO at vkDestroyInstance. No allocation stack is suppressed.
    void *icd = dlopen(argv[1],RTLD_NOLOAD|RTLD_LOCAL|RTLD_LAZY|RTLD_NODELETE);
    assert(icd && !dlclose(icd));
    auto *queue=xm2v_queue_new(dev);
    auto *p=layer(dev,alpha), *red=layer(dev,mask), *k=layer(dev,constant);
    int fd=memfd_create("layers",MFD_CLOEXEC);
    assert(fd>=0 && !ftruncate(fd,16384));
    auto *base=static_cast<uint8_t *>(mmap(nullptr,16384,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0));
    assert(base!=MAP_FAILED);
    memset(base,0x5d,16384);
    auto *buf=yudi_model_grant(dev,base,span,fd,16384,gone,nullptr);
    Xm2vTextureDesc desc{2,80,width,height,1,1,1,1,0,5};
    auto *tex=xm2v_buffer_new_iosurface_plane(buf,&desc,0,stride,false);
    assert(tex);
    Xm2vRenderPassDesc pass{};
    pass.color_attachment_count=1;
    pass.color_attachments[0]={tex,0,0,2,1,0,1,0,1};
    for (int commit=0;commit<2;++commit) {
        auto *cb=xm2v_command_buffer_new(queue);
        auto *e=xm2v_render_encoder_new(cb,&pass);
        assert(e);
        auto draw = [&](unsigned x,unsigned w) {
            assert(xm2v_render_encoder_set_scissor(e,x,0,w,height));
            assert(xm2v_render_encoder_draw_primitives(e,3,3,3,1,7));
        };
        assert(xm2v_render_encoder_set_pipeline(e,p));
        draw(0,8);
        draw(4,8);
        assert(xm2v_render_encoder_set_pipeline(e,red));
        draw(4,1);
        assert(xm2v_render_encoder_set_pipeline(e,k));
        assert(xm2v_render_encoder_set_blend_color(e,1,0,0,0));
        draw(1,1);
        assert(xm2v_render_encoder_set_blend_color(e,0,0,0,0.5f));
        draw(2,1);
        assert(xm2v_render_encoder_set_viewport(e,0,1,width,height-2,0,1));
        draw(3,1);
        assert(xm2v_render_encoder_end(e) && cb->count==6);
        for (unsigned i=0;i<16384;++i) assert(base[i]==0x5d);
        if (!commit) {
            xm2v_command_buffer_release(cb);
            assert(p->refs==1 && red->refs==1 && k->refs==1 && tex->refs==1);
            continue;
        }
        xm2v_render_pipeline_release(p);
        xm2v_render_pipeline_release(red);
        xm2v_render_pipeline_release(k);
        xm2v_texture_release(tex);
        xm2v_buffer_release(buf);
        assert(!dropped);
        assert(xm2v_command_buffer_commit(cb));
        assert(xm2v_command_buffer_status(cb)==4 && dropped==1 && dev->live==0);
        xm2v_command_buffer_release(cb);
    }
    bool correct = true;
    for (unsigned y=0;y<height;++y) for (unsigned x=0;x<width;++x) {
        bool overlap=x>=4 && x<8;
        int r=overlap ? 191 : 128;
        int g=overlap ? 64 : 127;
        if (x==4) r=128;
        // The constant pipeline uses dst_rgb=zero (green is overwritten)
        // but keeps destination alpha. The red-only pass preserves green.
        if (x==1) r=g=0;
        if (x==2 || (x==3 && y>0 && y<height-1)) { r=64; g=0; }
        auto *pixel=base+y*stride+x*4;
        if (pixel[0] || abs(int(pixel[1])-g)>1 || abs(int(pixel[2])-r)>1 || pixel[3]!=255) {
            fprintf(stderr,"pixel %u,%u BGRA=%u %u %u %u expected 0 %d %d 255\n",
                    x,y,pixel[0],pixel[1],pixel[2],pixel[3],g,r);
            correct = false;
        }
    }
    for (unsigned i=0;i<16384;++i)
        if (i>=span || i%stride>=4*width) assert(base[i]==0x5d);
    xm2v_queue_release(queue);
    xm2v_device_release(dev);
    assert(!munmap(base,16384) && !close(fd));
    if (!correct) return 1;
    printf("LVP layers: one cancelled pass, one commit, 6 draws, 3 pipelines, 72 pixels, "
           "mask/scissor/viewport/constants/alpha/offsets=ok padding=ok releases=1 retained=0\n");
}
