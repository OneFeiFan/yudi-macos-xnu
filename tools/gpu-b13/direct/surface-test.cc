// SPDX-License-Identifier: GPL-2.0-or-later
// Linux-only process test. Substitute surface storage, OS locks and CF values.
// Compile the actual paired plugin's ownership and seed checks unmodified.
#include "xnu_m2v.h"
#include "iosurface-freshness.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <pthread.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/random.h>
#include <unistd.h>

constexpr uint32_t W=67, H=41, ROW=W*4, PITCH=320, SPAN=PITCH*H, SLOT=16384;
constexpr uint32_t MTLPixelFormatBGRA8Unorm=80, MTLPixelFormatBGRA8Unorm_sRGB=81;
constexpr int kIOSurfaceLockReadOnly=1, kIOReturnSuccess=0, kCFAllocatorDefault=0;
using CFStringRef = const char *;
#define CFSTR(x) (x)
struct Value { uint8_t bytes[48]; };
using CFDataRef = Value *;
using CFTypeRef = Value *;
struct Surface {
    pthread_mutex_t lock;
    uint32_t seed;
    bool valid;
    Value record;
    uint8_t pixels[SPAN];
};
using IOSurfaceRef = Surface *;
static uint64_t generation;
static uint64_t xcmIOSurfaceRecoveryGeneration() { return generation; }
static uint32_t IOSurfaceGetID(Surface *) { return 71; }
static uint32_t IOSurfaceGetSeed(Surface *s) { return __atomic_load_n(&s->seed, __ATOMIC_ACQUIRE); }
static uint32_t IOSurfaceGetWidth(Surface *) { return W; }
static uint32_t IOSurfaceGetHeight(Surface *) { return H; }
static uint32_t IOSurfaceGetPixelFormat(Surface *) { return 0x42475241; }
static uint32_t IOSurfaceGetPlaneCount(Surface *) { return 0; }
static uint32_t IOSurfaceGetBytesPerElement(Surface *) { return 4; }
static uint32_t IOSurfaceGetBytesPerRow(Surface *) { return PITCH; }
static uint32_t IOSurfaceGetAllocSize(Surface *) { return SPAN; }
static void *IOSurfaceGetBaseAddress(Surface *s) { return s->pixels; }
static int IOSurfaceLock(Surface *s, int, uint32_t *seed) {
    assert(!pthread_mutex_lock(&s->lock));
    *seed = IOSurfaceGetSeed(s);
    return 0;
}
static int IOSurfaceUnlock(Surface *s, int flags, uint32_t *seed) {
    *seed = flags == kIOSurfaceLockReadOnly ? IOSurfaceGetSeed(s) :
        __atomic_add_fetch(&s->seed, 1, __ATOMIC_RELEASE);
    assert(!pthread_mutex_unlock(&s->lock));
    return 0;
}
static void CFRetain(Surface *) {}
static void CFRelease(Surface *) {}
static void CFRelease(Value *v) { delete v; }
static int CFGetTypeID(Value *) { return 1; }
static int CFDataGetTypeID() { return 1; }
static uint32_t CFDataGetLength(Value *) { return sizeof(Value); }
static uint8_t *CFDataGetBytePtr(Value *v) { return v->bytes; }
static Value *CFDataCreate(int, const uint8_t *p, size_t n) {
    assert(n == sizeof(Value));
    auto *v = new Value{};
    memcpy(v->bytes, p, n);
    return v;
}
static void IOSurfaceSetValue(Surface *s, CFStringRef, Value *v) {
    assert(!pthread_mutex_lock(&s->lock));
    s->record = *v;
    s->valid = true;
    assert(!pthread_mutex_unlock(&s->lock));
}
static Value *IOSurfaceCopyValue(Surface *s, CFStringRef) {
    assert(!pthread_mutex_lock(&s->lock));
    Value *v = s->valid ? new Value(s->record) : nullptr;
    assert(!pthread_mutex_unlock(&s->lock));
    return v;
}
static const char *getprogname() { return "Linux model"; }
#if !__GLIBC_PREREQ(2, 36)
static void arc4random_buf(void *p, size_t n) { assert(getrandom(p,n,0) == ssize_t(n)); }
#endif
#include "xr-window-handoff.h"

extern "C" Xm2vTexture *xr_new_shared_plane(Xm2vDevice *,uint64_t,const Xm2vTextureDesc *,
                                             uint64_t,Xm2vBuffer **);
#define YUDI_CLAIM_MODEL
constexpr uint64_t MTLTextureUsageShaderRead=1, MTLTextureUsageRenderTarget=4;
#include "guest-reader.mm"

static void signal_peer(int fd, uint32_t n) { assert(send(fd, &n, 4, 0) == 4); }
static void expect_peer(int fd, uint32_t n) {
    uint32_t got = 0;
    assert(recv(fd, &got, 4, 0) == 4 && got == n);
}
static void complete(Xm2vCommandBuffer *c) {
    assert(xm2v_command_buffer_commit(c));
    assert(xm2v_command_buffer_wait_until_completed(c, 5000));
    assert(xm2v_command_buffer_status(c) == 4 && xm2v_command_buffer_error_code(c) == 0);
    xm2v_command_buffer_release(c);
}
// Off-centre source rectangles catch vertical inversion and stride mixups.
static bool sampling;
static void check_pixel(const uint8_t *p, unsigned frame, unsigned x, unsigned y) {
    bool red = frame == 1 || (frame == 2 && x >= 5 && x < W-5 && y >= 3 && y < H-3) ||
               (sampling && frame == 4 && x >= 7 && x < 46 && y >= 2 && y < 17);
    assert(!memcmp(p, red ? "\0\0\377\377" : "\0\377\0\377", 4));
}
static Xm2vRenderPipeline *compile(Xm2vDevice *d, const char *file, bool textured = false) {
    FILE *fp = fopen(file, "rb");
    assert(fp && !fseek(fp, 0, SEEK_END));
    long n = ftell(fp);
    assert(n > 0 && n <= (16 << 20));
    rewind(fp);
    auto *data = new uint8_t[n];
    assert(fread(data, 1, n, fp) == size_t(n) && !fclose(fp));
    auto *lib = xm2v_library_new_with_data(d, data, n);
    delete[] data;
    assert(lib);
    Xm2vRenderPipelineDesc p{};
    p.vertex_function = xm2v_library_new_function(lib, textured ? "alv_rect" : "cfb_dn_full");
    p.fragment_function = xm2v_library_new_function(lib, textured ? "alv_implicit" : "cfb_dn_red_early");
    xm2v_library_release(lib);
    assert(p.vertex_function && p.fragment_function);
    // XnuCpuMetalPlugin.mm transmits all eight MTL slots, including holes.
    p.color_attachment_count = 8;
    p.sample_count = 1;
    p.color_attachments[0].pixel_format = 80;
    p.color_attachments[0].write_mask = 15;
    auto *pipeline = xm2v_render_pipeline_new(d, &p);
    xm2v_function_release(p.vertex_function);
    xm2v_function_release(p.fragment_function);
    assert(pipeline);
    return pipeline;
}
static const Xm2vTextureDesc desc{2,80,W,H,1,1,1,1,0,5};
static void writer(Xm2vDevice *d, Xm2vQueue *q, Surface *s, int sync, const char *file) {
    pthread_mutexattr_t attr;
    assert(!pthread_mutexattr_init(&attr));
    assert(!pthread_mutexattr_setpshared(&attr, PTHREAD_PROCESS_SHARED));
    assert(!pthread_mutex_init(&s->lock, &attr));
    assert(!pthread_mutexattr_destroy(&attr));
    auto *p = compile(d, file);
    expect_peer(sync, 0);
    for (unsigned frame=1; frame<=5; ++frame) {
        Xm2vBuffer *b{};
        auto *t = xr_new_shared_plane(d, SPAN, &desc, PITCH, &b);
        assert(t && b);
        auto *base = static_cast<uint8_t *>(xm2v_buffer_contents(b));
        memset(base, 0xa5, SPAN);
        xm2v_buffer_did_modify_range(b, 0, SPAN);
        Xm2vRenderPassDesc pass{};
        pass.color_attachment_count = 8;
        pass.color_attachments[0] = {t,0,0,2,1,0,1,0,1};
        auto *c = xm2v_command_buffer_new(q);
        auto *e = xm2v_render_encoder_new_with_target(c, &pass, W, H, 1, 1);
        assert(e);
        if (frame <= 2 || (sampling && frame == 4)) {
            assert(xm2v_render_encoder_set_pipeline(e, p));
            if (frame == 2) {
                assert(xm2v_render_encoder_set_viewport(e, 2,1,W-4,H-2,0,1));
                assert(xm2v_render_encoder_set_scissor(e, 5,3,W-10,H-6));
            }
            if (frame == 4) assert(xm2v_render_encoder_set_scissor(e,7,2,39,15));
            assert(xm2v_render_encoder_draw_primitives(e,3,0,3,1,0));
        }
        assert(xm2v_render_encoder_end(e));
        xm2v_texture_release(t);
        complete(c);
        uint32_t seed = 0;
        assert(!IOSurfaceLock(s,0,&seed) && seed == frame-1);
        for (unsigned y=0; y<H; ++y) {
            for (unsigned x=0; x<W; ++x) check_pixel(base+y*PITCH+4*x,frame,x,y);
            for (unsigned j=ROW;j<PITCH;++j) assert(base[y*PITCH+j] == 0xa5);
            memcpy(s->pixels+y*PITCH,base+y*PITCH,ROW);
        }
        if (frame == 5) s->pixels[0] ^= 1; // same version metadata, different actual pixels
        assert(!IOSurfaceUnlock(s,0,&seed) && seed == frame);
        // Demand before final release must reject the previous seed/property.
        signal_peer(sync, frame);
        expect_peer(sync, frame);
        XcmWindowPublication publication(s,seed,generation,80,W,H,PITCH);
        assert(publication.offer(b));
        xm2v_buffer_release(b);
        publication.announce();
        assert(IOSurfaceGetSeed(s) == seed);
        signal_peer(sync, seed);
        expect_peer(sync, seed);
    }
    xm2v_render_pipeline_release(p);
    assert(!pthread_mutex_destroy(&s->lock));
}

static void sample_draw(Xm2vCommandBuffer *cb, Xm2vRenderPipeline *p, Xm2vSampler *sampler,
                        Xm2vTexture *src, Xm2vTexture *target) {
    Xm2vRenderPassDesc pass{};
    pass.color_attachment_count=8;
    pass.color_attachments[0]={target,0,0,2,1,0,0,1,1};
    // Clear/Store then Load/Store. Both halves must survive one commit.
    for (unsigned part=0; part<2; ++part) {
        pass.color_attachments[0].load_action = part ? 1 : 2;
        auto *e=xm2v_render_encoder_new_with_target(cb,&pass,W,H,1,1);
        assert(e && xm2v_render_encoder_set_pipeline(e,p));
        assert(xm2v_render_encoder_set_fragment_texture(e,src,0));
        assert(xm2v_render_encoder_set_fragment_sampler(e,sampler,0));
        assert(xm2v_render_encoder_set_scissor(e,part?24:0,0,part?W-24:24,H));
        assert(xm2v_render_encoder_draw_primitives(e,3,0,6,1,0));
        assert(xm2v_render_encoder_end(e));
    }
}
static void reader(Xm2vDevice *d, Xm2vQueue *q, Surface *s, int sync, const char *sample_file) {
    Xm2vRenderPipeline *p=nullptr;
    Xm2vSampler *sampler=nullptr;
    if (sampling) {
        p=compile(d,sample_file,true);
        Xm2vSamplerDesc sd{};
        sd.max_anisotropy=1;
        sd.normalized_coordinates=true;
        sampler=xm2v_sampler_new(d,&sd);
        assert(sampler);
    }
    signal_peer(sync,0);
    for (unsigned frame=1; frame<=5; ++frame) {
        expect_peer(sync,frame);
        XcmWindowRecord rec{};
        auto claim = [&] { return xcmConsumeWindow(d,s,80,W,H,PITCH,rec); };
        assert(IOSurfaceGetSeed(s)==frame && !claim());
        signal_peer(sync,frame);
        expect_peer(sync,frame);
        ++generation;
        assert(!claim());
        --generation;
        assert(!xcmConsumeWindow(d,s,80,W-1,H,PITCH,rec));
        if (frame == 5 || (!sampling && frame == 4)) {
            auto inspect = [](const uint8_t *p, size_t pitch, unsigned n, const char *) {
                for (unsigned y=0;y<H;++y) {
                    for (unsigned x=0;x<W;++x) check_pixel(p+y*pitch+4*x,n,x,y);
                    for (unsigned x=ROW;x<pitch;++x) assert(p[y*pitch+x]==0x5d);
                }
            };
            bool ok = claimFrame(d,q,s,frame,W,H,512,0x5d,inspect,frame);
            assert(ok == (frame==4) && IOSurfaceGetSeed(s)==frame && !claim());
            printf("guest claim model seed=%u %s\n",frame,ok?"readback=ok":"pixel-mismatch=refused");
            signal_peer(sync,frame);
            continue;
        }
        Xm2vBuffer *b = nullptr;
        for (unsigned i=0; !b && i<50; ++i) {
            b = claim();
            if (!b) usleep(2000);
        }
        assert(b && rec.seed == frame && !claim());
        auto *base = static_cast<uint8_t *>(xm2v_buffer_contents(b));
        for (unsigned i=0; i<SLOT; ++i)
            if (i>=SPAN || i%PITCH>=ROW) assert(base[i]==0);
        Xm2vTextureDesc read_only = desc;
        read_only.usage = 1|16;
        auto *src = xm2v_buffer_new_iosurface_plane(b,&read_only,0,PITCH,false);
        assert(src);
        constexpr uint64_t stride = 384;
        Xm2vBuffer *out = nullptr;
        auto *target = xr_new_shared_plane(d,stride*H,&desc,stride,&out);
        assert(target && out);
        auto *bytes = static_cast<uint8_t *>(xm2v_buffer_contents(out));
        memset(bytes,0x75,stride*H);
        xm2v_buffer_did_modify_range(out,0,stride*H);
        auto *cb = xm2v_command_buffer_new(q);
        if (sampling) {
            sample_draw(cb,p,sampler,src,target);
            if (frame==4) {
                xm2v_sampler_release(sampler);
                xm2v_render_pipeline_release(p);
            }
        } else {
            auto *e = xm2v_blit_encoder_new(cb);
            assert(e);
            if (frame == 1)
                assert(xm2v_blit_encoder_copy_texture_to_buffer(e,src,0,0,0,0,0,W,H,1,
                                                               out,0,stride,stride*H));
            if (frame == 2)
                assert(xm2v_blit_encoder_copy_texture_to_texture(e,src,0,0,1,2,0,W-4,H-4,1,
                                                                target,0,0,2,1,0));
            if (frame == 3)
                assert(xm2v_blit_encoder_copy_buffer_to_texture(e,b,0,PITCH,SPAN,W,H,1,
                                                               target,0,0,0,0,0));
            assert(xm2v_blit_encoder_end(e));
        }
        xm2v_texture_release(target);
        xm2v_texture_release(src);
        xm2v_buffer_release(b);
        complete(cb);
        for (unsigned y=0;y<H;++y) {
            for (unsigned x=0;x<stride/4;++x) {
                const uint8_t *px=bytes+y*stride+x*4;
                if (sampling && x<W) check_pixel(px,frame,x,y);
                else if (frame==2 && x>=2 && x<W-2 && y>=1 && y<H-3)
                    check_pixel(px,frame,x-1,y+1);
                else if (frame!=2 && x<W) check_pixel(px,frame,x,y);
                else assert(!memcmp(px,"\165\165\165\165",4));
            }
        }
        xm2v_buffer_release(out);
        assert(IOSurfaceGetSeed(s)==frame);
        if (sampling) printf("B13 model sampled AIR seed=%u slots=8 encoders=2 draws=2 pixels=%u pitch=%u->%llu padding=ok\n",
                             frame,W*H,PITCH,(unsigned long long)stride);
        else printf("B13 model surface seed=%u held=miss stale=miss duplicate=miss blit=%u padding=ok\n",
               frame,frame);
        signal_peer(sync,frame);
    }
}
int main(int argc,char **argv) {
    assert((argc==5 || argc==6) && sizeof(Surface)<=SLOT);
    sampling = argc==6;
    int sync=atoi(argv[2]);
    auto *s=static_cast<Surface *>(mmap(nullptr,SLOT,PROT_READ|PROT_WRITE,MAP_SHARED,atoi(argv[3]),0));
    assert(s!=MAP_FAILED);
    auto *d=xm2v_device_open("-","-","-");
    assert(d);
    generation=xm2v_device_recovery_generation(d);
    assert(generation && generation!=XcmInvalidIOSurfaceGeneration);
    printf("surface model generation=%llu\n", (unsigned long long)generation);
    auto *q=xm2v_queue_new(d);
    assert(q);
    if (!strcmp(argv[1],"writer")) writer(d,q,s,sync,argv[4]);
    else reader(d,q,s,sync,sampling?argv[5]:nullptr);
    xm2v_queue_release(q);
    xm2v_device_release(d);
    assert(!munmap(s,SLOT));
}
