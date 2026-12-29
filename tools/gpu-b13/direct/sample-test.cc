// SPDX-License-Identifier: GPL-2.0-or-later
// Test the real sampler and draw paths with a standalone SPIR-V fixture.
#include "check-lvp.cc"
#include <cassert>
#include <dlfcn.h>

static unsigned drops;
static void drop(void *, uint64_t, void *) { ++drops; }

struct Plane {
    int fd;
    uint8_t *ptr;
    Xm2vTexture *texture;
    Plane(Xm2vDevice *dev, unsigned w, unsigned h, unsigned pitch, unsigned usage) {
        fd=memfd_create("sample",MFD_CLOEXEC);
        assert(fd>=0 && !ftruncate(fd,16384));
        ptr=static_cast<uint8_t *>(mmap(nullptr,16384,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0));
        assert(ptr!=MAP_FAILED);
        memset(ptr,0x5d,16384);
        auto *grant=yudi_model_grant(dev,ptr,pitch*h,fd,16384,drop,nullptr);
        assert(grant);
        Xm2vTextureDesc desc{2,80,w,h,1,1,1,1,0,usage};
        texture=xm2v_buffer_new_iosurface_plane(grant,&desc,0,pitch,false);
        assert(texture);
        xm2v_buffer_release(grant);
    }
    void release() { xm2v_texture_release(texture); texture=nullptr; }
    ~Plane() { assert(!texture && !munmap(ptr,16384) && !close(fd)); }
};

int main(int argc, char **argv) {
    auto *dev=xm2v_device_open("-","-","-");
    assert(dev && argc==2);
    void *icd=dlopen(argv[1],RTLD_NOLOAD|RTLD_LOCAL|RTLD_LAZY|RTLD_NODELETE);
    assert(icd && !dlclose(icd));
    auto *queue=xm2v_queue_new(dev);
    const air_module v{vert,sizeof(vert)/4,"main",0,0,0};
    // Metal texture and sampler slots are deliberately not Vulkan binding 0.
    const air_module f{frag,sizeof(frag)/4,"main",1,3,5};
    auto *p=take_pipeline(dev,dev->make_pipeline(&v,&f));
    assert(p && p->sampled && p->texture_slot==3 && p->sampler_slot==5);
    Xm2vSamplerDesc sd{};
    sd.max_anisotropy=1;
    assert(!xm2v_sampler_new(dev,&sd));
    sd.normalized_coordinates=true;
    auto *nearest=xm2v_sampler_new(dev,&sd);
    sd.min_filter=sd.mag_filter=1;
    auto *linear=xm2v_sampler_new(dev,&sd);
    assert(nearest && linear);
    Plane a(dev,4,2,32,1), b(dev,4,2,32,1), out(dev,8,4,48,4);
    Xm2vRenderPassDesc pass{};
    pass.color_attachment_count=1;
    pass.color_attachments[0]={out.texture,0,0,2,1,1,0,1,1};
    // The plugin transmits eight slots even when only the first is active.
    // Reject real MRT and preserve the original transaction on a rejected
    // continuation, without dropping grants or leaking encoder state.
    {
        auto *cb=xm2v_command_buffer_new(queue);
        auto test=pass;
        test.color_attachment_count=0;
        assert(!xm2v_render_encoder_new(cb,&test));
        test.color_attachment_count=9;
        assert(!xm2v_render_encoder_new(cb,&test));
        test.color_attachment_count=8;
        test.color_attachments[7]=test.color_attachments[0];
        assert(!xm2v_render_encoder_new(cb,&test));
        test.color_attachments[0]={};
        assert(!xm2v_render_encoder_new(cb,&test));
        test=pass;
        test.color_attachments[0].load_action=1;
        assert(!xm2v_render_encoder_new(cb,&test));
        auto *e=xm2v_render_encoder_new(cb,&pass);
        assert(e && !xm2v_render_encoder_new(cb,&test));
        assert(xm2v_render_encoder_set_pipeline(e,p));
        assert(xm2v_render_encoder_set_fragment_texture(e,a.texture,3));
        assert(xm2v_render_encoder_set_fragment_sampler(e,nearest,5));
        assert(xm2v_render_encoder_set_scissor(e,1,1,2,2));
        assert(xm2v_render_encoder_set_blend_color(e,1,1,1,1));
        assert(xm2v_render_encoder_draw_primitives(e,3,3,3,1,7));
        assert(xm2v_render_encoder_end(e) && !cb->bound && !cb->textures[3] && !cb->samplers[5]);
        assert(!xm2v_render_encoder_new(cb,&pass)); // another Clear is not a continuation
        Xm2vTextureDesc desc_alias{2,80,8,4,1,1,1,1,0,4};
        auto *other=xm2v_buffer_new_iosurface_plane(out.texture->buf,
            &desc_alias,0,48,false);
        assert(other);
        test.color_attachments[0].texture=other;
        assert(!xm2v_render_encoder_new(cb,&test));
        xm2v_texture_release(other);
        test.color_attachments[0].texture=out.texture;
        e=xm2v_render_encoder_new(cb,&test);
        assert(e && cb->count==1 && cb->blend[3]==0 && cb->scissor.extent.width==8);
        assert(xm2v_render_encoder_end(e));
        xm2v_command_buffer_release(cb);
        assert(!dev->uploads && out.texture->refs==1 && p->refs==1 && nearest->refs==1);
    }
    for (unsigned n=0;n<3;++n) {
        for (unsigned y=0;y<2;++y) for (unsigned x=0;x<4;++x) {
            auto *src=a.ptr+32*y+4*x;
            src[0]=16*x;
            src[1]=32*y;
            src[2]=n*60;
            src[3]=255;
            src=b.ptr+32*y+4*x;
            src[0]=40*x;
            src[1]=80*y;
            src[2]=200;
            src[3]=255;
        }
        memset(out.ptr,0x5d,16384);
        auto *cb=xm2v_command_buffer_new(queue);
        auto *e=xm2v_render_encoder_new(cb,&pass);
        assert(e && xm2v_render_encoder_set_pipeline(e,p));
        auto draw=[&](Plane &image,Xm2vSampler *sampler,unsigned x,unsigned w) {
            assert(xm2v_render_encoder_set_fragment_texture(e,image.texture,3));
            assert(xm2v_render_encoder_set_fragment_sampler(e,sampler,5));
            assert(xm2v_render_encoder_set_scissor(e,x,0,w,4));
            assert(xm2v_render_encoder_draw_primitives(e,3,3,3,1,7));
        };
        draw(a,nearest,0,1);
        draw(a,nearest,1,1);
        draw(b,linear,2,4);
        draw(a,nearest,6,2);
        assert(xm2v_render_encoder_set_fragment_texture(e,nullptr,3));
        assert(xm2v_render_encoder_set_fragment_sampler(e,nullptr,5));
        assert(xm2v_render_encoder_end(e));
        for (unsigned j=0;j<16384;++j) assert(out.ptr[j]==0x5d);
        if (!n) {
            xm2v_command_buffer_release(cb);
            assert(!dev->uploads && nearest->refs==1 && linear->refs==1);
            assert(a.texture->refs==1 && b.texture->refs==1);
            continue;
        }
        if (n==2) {
            a.release(); b.release(); out.release();
            xm2v_sampler_release(nearest);
            xm2v_sampler_release(linear);
            xm2v_render_pipeline_release(p);
            assert(!drops);
        }
        assert(xm2v_command_buffer_commit(cb) && xm2v_command_buffer_status(cb)==4);
        assert(dev->uploads==2*n && !dev->sample_pool);
        xm2v_command_buffer_release(cb);
        for (unsigned y=0;y<4;++y) for (unsigned x=0;x<8;++x) {
            auto *pixel=out.ptr+y*48+4*x;
            bool mid=x>=2 && x<6;
            // 2x magnification. Linear taps are at x/2-1/4, y/2-1/4, clamped.
            int blue=mid ? int(20*x)-10 : 16*int(x/2);
            int green=mid ? (y==0?0:y==3?80:int(40*y)-20) : 32*int(y/2);
            assert(abs(int(pixel[0])-blue)<=1 && abs(int(pixel[1])-green)<=1);
            assert(pixel[2]==(mid?200:n*60) && pixel[3]==255);
        }
        for (unsigned i=0;i<16384;++i) {
            if (i>=4*48 || i%48>=32) assert(out.ptr[i]==0x5d);
            if (i>=2*32 || i%32>=16) assert(a.ptr[i]==0x5d && b.ptr[i]==0x5d);
        }
    }
    assert(drops==3 && !dev->live);
    xm2v_queue_release(queue);
    xm2v_device_release(dev);
    puts("LVP sampled BGRA: slots=3/5 cancelled=1 commits=2 draws=8 uploads=4 nearest+linear=ok changed_input=ok pixels=64 padding=ok drops=3 retained=0");
}
