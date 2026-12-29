// SPDX-License-Identifier: GPL-2.0-or-later
// Linked only into the explicit metal-surface test. No installed plugin change.
// The child must already hold the IOSurface inherited through its Mach port.
#ifndef YUDI_CLAIM_MODEL
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurface.h>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include "xnu_m2v.h"
#include "iosurface-freshness.h"

extern "C" Xm2vTexture *xr_new_shared_plane(Xm2vDevice *, uint64_t, const Xm2vTextureDesc *,
                                            uint64_t, Xm2vBuffer **);
// The reader opens its own device without initializing the Metal plugin.
// Its record methods consult the reader's recovery generation. Keep them
// local so the linker cannot coalesce them with the writer's plugin methods.
namespace {
#include "xr-window-handoff.h"

static Xm2vDevice *reader;
static Xm2vQueue *queue;

static uint64_t xcmIOSurfaceRecoveryGeneration() {
    return reader ? xm2v_device_recovery_generation(reader) : XcmInvalidIOSurfaceGeneration;
}

} // namespace

extern "C" bool yudi_claim_open() {
    reader = xm2v_device_open("-", "-", "-");
    if (xcmIOSurfaceRecoveryGeneration() == XcmInvalidIOSurfaceGeneration) return false;
#ifdef YUDI_RED_AIR
    char name[128]{};
    if (!xm2v_device_name(reader, name, sizeof name) ||
        strcmp(name, "direct B13 Turnip KGSL test")) return false;
#endif
    queue = xm2v_queue_new(reader);
    return queue != nullptr;
}

#endif
static bool claimFrame(Xm2vDevice *reader, Xm2vQueue *queue,
                       IOSurfaceRef s, uint32_t expected, size_t width, size_t height,
                                  size_t outPitch, uint8_t canary,
                                  void (*inspect)(const uint8_t *, size_t, unsigned, const char *),
                                  unsigned frame) {
    if (!queue || !s || !width || !height || width>16384 || height>16384 ||
        outPitch < width*4 || outPitch>UINT32_MAX || outPitch%4 ||
        IOSurfaceGetSeed(s)!=expected) return false;
    XcmWindowRecord record{};
    size_t pitch = IOSurfaceGetBytesPerRow(s);
    Xm2vBuffer *source = nullptr;
    // Only a handoff can pass this test. No fresh local mirror on a miss.
    for (unsigned n=0; !source && n<60 && IOSurfaceGetSeed(s)==expected; ++n) {
        source = xcmConsumeWindow(reader,s,MTLPixelFormatBGRA8Unorm,width,height,pitch,record);
        if (!source) usleep(2000);
    }
    if (!source) return false;
    Xm2vTextureDesc desc{2,MTLPixelFormatBGRA8Unorm,width,height,1,1,1,1,0,MTLTextureUsageShaderRead};
    auto *src = xm2v_buffer_new_iosurface_plane(source,&desc,0,pitch,false);
    Xm2vBuffer *out = nullptr;
    desc.usage = MTLTextureUsageRenderTarget;
    auto *dst = xr_new_shared_plane(reader,outPitch*height,&desc,outPitch,&out);
    auto *base = out ? static_cast<uint8_t *>(xm2v_buffer_contents(out)) : nullptr;
    bool valid = false;
    if (src && dst && base && record.seed==expected) {
        memset(base,canary,outPitch*height);
        xm2v_buffer_did_modify_range(out,0,outPitch*height);
        auto *cb = xm2v_command_buffer_new(queue);
        auto *enc = cb ? xm2v_blit_encoder_new(cb) : nullptr;
        if (enc) {
            bool copy = xm2v_blit_encoder_copy_texture_to_buffer(enc,src,0,0,0,0,0,width,height,
                                                                  1,out,0,outPitch,outPitch*height);
            bool ended = xm2v_blit_encoder_end(enc);
            valid = copy && ended && xm2v_command_buffer_commit(cb) &&
                    xm2v_command_buffer_wait_until_completed(cb,5000) &&
                    xm2v_command_buffer_status(cb)==4 &&
                    xcmIOSurfaceSameGeneration(record.generation,xcmIOSurfaceRecoveryGeneration()) &&
                    IOSurfaceGetSeed(s)==expected;
            if (valid) inspect(base,outPitch,frame,"claimed-gpu");
        }
        if (cb) xm2v_command_buffer_release(cb);
    }
    if (dst) xm2v_texture_release(dst);
    if (out) xm2v_buffer_release(out);
    if (src) xm2v_texture_release(src);
    xm2v_buffer_release(source);
    return valid;
}

#ifndef YUDI_CLAIM_MODEL
extern "C" bool yudi_claim_frame(IOSurfaceRef s, uint32_t expected, size_t width, size_t height,
                                  size_t outPitch, uint8_t canary,
                                  void (*inspect)(const uint8_t *, size_t, unsigned, const char *),
                                  unsigned frame) {
    return claimFrame(reader,queue,s,expected,width,height,outPitch,canary,inspect,frame);
}

extern "C" void yudi_claim_close() {
    xm2v_queue_release(queue);
    xm2v_device_release(reader);
    queue = nullptr;
    reader = nullptr;
}
#endif
