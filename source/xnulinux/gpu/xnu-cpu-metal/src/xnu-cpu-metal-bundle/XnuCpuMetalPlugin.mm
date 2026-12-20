// SPDX-License-Identifier: GPL-2.0-or-later
#include <objc/message.h>
// XnuCpuMetal.bundle — Pure-CPU Metal plugin for xnulinux (macOS 27).
// Principal class: XnuCpuMetalDevice (subclass of IOGPUMetalDevice).
// Backend: libxnu_m2v.dylib (steelbrain/metal2vulkan) -> libvulkan.1.dylib -> Mesa lavapipe (libvulkan_lvp.dylib).

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>
#import <IOKit/IOKitLib.h>
#import <objc/runtime.h>
#import <objc/message.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <os/log.h>
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <mach-o/loader.h>
#include <atomic>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <mach/mach_vm.h>
#include <libkern/OSCacheControl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <unistd.h>
#include <deque>
#include <functional>
#include <mutex>
#include <memory>
#include <new>
#include <string>
#include <unordered_map>
#include <vector>

#include "xnu_m2v.h"
#include "XnuCpuMetalShim.h"
#include "iosurface-writeback.h"
#include "iosurface-freshness.h"
#include "scanout-fingerprint.h"
#include "composition-witness.h"
#include "iosurface-bgra-patch.h"
#ifdef XR_RING
#include "xr-window-handoff.h"
#ifdef XR_XNU_MAP
extern "C" Xm2vTexture *xr_new_shared_plane(Xm2vDevice *, uint64_t, const Xm2vTextureDesc *,
                                             uint64_t, Xm2vBuffer **);
#endif
#endif

@interface IOGPUMetalDevice : NSObject
@end

@protocol XcmOriginalStitching
- (NSString *)newDagStringWithGraphs:(NSArray<MTLFunctionStitchingGraph *> *)graphs;
@end

@interface MTLFunctionConstantValues (XcmPrivateAccess)
- (NSArray *)newIndexedConstantArray;
- (NSArray *)newNamedConstantArray;
@end

@protocol XcmPrivateConstantValue
- (NSUInteger)dataType;
- (void *)data;
- (NSUInteger)index;
- (NSString *)name;
@end

static bool xcmTraceOn() { static bool on = getenv("XNU_CPU_METAL_TRACE") != nullptr; return on; }

static void xcmLogRenderBarrier(std::atomic_flag &reported, const char *method, bool accepted,
                                NSUInteger argument, MTLRenderStages after, MTLRenderStages before,
                                NSString *fragment) {
    static const char *process = getprogname();
    if (!process || strcmp(process, "WindowServer") != 0 || reported.test_and_set())
        return;
    os_log(OS_LOG_DEFAULT,
           "YUDI_GLASS_BARRIER method=%{public}s accepted=%d argument=%lu after=%lu before=%lu fragment=%{public}s",
           method, accepted, (unsigned long)argument, (unsigned long)after, (unsigned long)before,
           fragment.UTF8String ?: "-");
}

static NSError *xcmError(NSString *domain, NSInteger code, const char *fallback) {
    const char *msg = xm2v_last_error();
    NSString *desc = (msg && msg[0]) ? [NSString stringWithUTF8String:msg]
                                     : [NSString stringWithUTF8String:(fallback ?: "XnuCpuMetal error")];
    return [NSError errorWithDomain:domain code:code userInfo:@{NSLocalizedDescriptionKey: desc}];
}

static uint64_t xcmConstantBytes(uint64_t type) {
    switch (type) {
        case 3: case 29: case 33: return 4;
        case 4: case 30: case 34: return 8;
        case 5: case 31: case 35: return 12;
        case 6: case 32: case 36: return 16;
        case 16: case 37: case 41: case 121: return 2;
        case 17: case 38: case 42: case 122: return 4;
        case 18: case 39: case 43: case 123: return 6;
        case 19: case 40: case 44: case 124: return 8;
        case 45: case 49: case 53: return 1;
        case 46: case 50: case 54: return 2;
        case 47: case 51: case 55: return 3;
        case 48: case 52: case 56: return 4;
        case 81: case 85: return 8;
        case 82: case 86: return 16;
        case 83: case 87: return 24;
        case 84: case 88: return 32;
        default: return 0;
    }
}

/* ======================== MTLCompiler CodeGen (Stitched Libraries) ======================== */

typedef void (^XcmCodeGenReply)(int32_t status, const void *reply, size_t length, const char *message);

template <typename Function>
static Function xcmLoadFunction(void *library, const char *name) {
    void *symbol = library ? dlsym(library, name) : nullptr;
    if (!symbol) return nullptr;
#if defined(__arm64e__)
    Function function = reinterpret_cast<Function>(symbol);
    /*
     * dlsym returns an unauthenticated address, while arm64e calls through a
     * function pointer with blraaz and therefore require an IA-key signature.
     */
    __asm__ volatile("xpaci %0\n\tpaciza %0" : "+r"(function));
    return function;
#else
    return reinterpret_cast<Function>(symbol);
#endif
}

static void *xcmRunBlock(void *block) {
    @autoreleasepool { ((__bridge void (^)(void))block)(); }
    return nullptr;
}

static void xcmOnLargeStack(void (^body)(void)) {
    pthread_attr_t attr;
    pthread_t thread;
    if (pthread_attr_init(&attr)) { body(); return; }
    bool made = !pthread_attr_setstacksize(&attr, 16u << 20) &&
                !pthread_create(&thread, &attr, xcmRunBlock, (__bridge void *)body);
    pthread_attr_destroy(&attr);
    if (made) pthread_join(thread, nullptr);
    else body();
}

static NSData *xcmCodeGenRequest(uint32_t type, const std::vector<uint8_t> &request,
                                 NSString **warnings, NSString **failure) {
    static void *service = nullptr;
    static void (*build)(void *, void *, uint32_t, const void *, size_t, XcmCodeGenReply) = nullptr;
    static dispatch_once_t once;
    static std::mutex lock;
    dispatch_once(&once, ^{
        static const char kFramework[] = "/System/Library/PrivateFrameworks/MTLCompiler.framework";
        std::string path = std::string(kFramework) + "/MTLCompiler";
        void *lib = dlopen(path.c_str(), RTLD_NOW);
        if (!lib) {
            static const char kPrefix[] = "/System/Library/PrivateFrameworks/MTLCompiler.framework/Versions/";
            for (uint32_t i = 0, n = _dyld_image_count(); i < n && !lib; i++) {
                const char *name = _dyld_get_image_name(i);
                if (!name || !strstr(name, "/Metal.framework/") || strcmp(strrchr(name, '/'), "/Metal")) continue;
                unsigned long size = 0;
                const char *strings = (const char *)getsectiondata(
                    (const struct mach_header_64 *)_dyld_get_image_header(i), "__TEXT", "__cstring", &size);
                for (unsigned long at = 0; strings && at + sizeof(kPrefix) < size;) {
                    const char *text = strings + at;
                    size_t len = strnlen(text, size - at);
                    if (!strncmp(text, kPrefix, sizeof(kPrefix) - 1) && len > sizeof(kPrefix) &&
                        !strcmp(text + len - 12, "/MTLCompiler")) {
                        path.assign(text, len);
                        lib = dlopen(path.c_str(), RTLD_NOW);
                        break;
                    }
                    at += len + 1;
                }
            }
        }
        if (!lib) {
            path = std::string(kFramework) + "/Versions/Current/MTLCompiler";
            lib = dlopen(path.c_str(), RTLD_NOW);
        }
        if (!lib) {
            unsigned long highest = 0;
            for (NSString *entry in [[NSFileManager defaultManager]
                     contentsOfDirectoryAtPath:[@(kFramework) stringByAppendingString:@"/Versions"] error:nil]) {
                unsigned long ver = strtoul(entry.UTF8String, nullptr, 10);
                if (ver > highest && [entry isEqualToString:[NSString stringWithFormat:@"%lu", ver]]) highest = ver;
            }
            if (highest) {
                path = std::string(kFramework) + "/Versions/" + std::to_string(highest) + "/MTLCompiler";
                lib = dlopen(path.c_str(), RTLD_NOW);
            }
        }
        using Create = void *(*)(const char *);
        using Build = void (*)(void *, void *, uint32_t, const void *, size_t, XcmCodeGenReply);
        auto create = xcmLoadFunction<Create>(lib, "MTLCodeGenServiceCreate");
        build = xcmLoadFunction<Build>(lib, "MTLCodeGenServiceBuildRequest");
        service = (create && build) ? create("xnu-cpu-metal") : nullptr;
    });
    if (!service) {
        if (failure) *failure = @"MTLCompiler.framework not available";
        return nil;
    }
    __block NSData *metallib = nil;
    __block NSString *warned = nil, *message = nil;
    __block bool called = false;
    {
        std::lock_guard<std::mutex> guard(lock);
        xcmOnLargeStack(^{
            build(service, nullptr, type, request.data(), request.size(),
                  ^(int32_t status, const void *reply, size_t length, const char *why) {
                      called = true;
                      uint32_t hdr = 0, warn = 0;
                      if (reply && length >= 16) {
                          memcpy(&hdr, (const uint8_t *)reply + 8, 4);
                          memcpy(&warn, (const uint8_t *)reply + 12, 4);
                      }
                      if (status || !reply || length < 16 || (uint64_t)hdr + warn > length) {
                          message = (why && *why) ? @(why)
                                                  : [NSString stringWithFormat:@"MTLCompiler failed (status %d)", status];
                          return;
                      }
                      if (warn) {
                          warned = [[NSString alloc] initWithBytes:(const uint8_t *)reply + hdr
                                                            length:warn
                                                          encoding:NSUTF8StringEncoding];
                      }
                      metallib = [NSData dataWithBytes:(const uint8_t *)reply + hdr + warn
                                                length:length - hdr - warn];
                  });
        });
    }
    if (!called) message = @"MTLCompiler did not respond";
    if (warnings) *warnings = warned;
    if (failure) *failure = message;
    return metallib;
}

/* ======================== Base Object ======================== */

@interface XcmObject : NSObject
@property (nonatomic, copy) NSString *label;
@end
@implementation XcmObject
- (uint64_t)globalTraceObjectID { return 0; }
@end

/* ======================== Buffer ======================== */

static std::atomic<uint64_t> gNoCopyAliased{0};
static std::atomic<uint64_t> gNoCopyFallbackNoDeallocator{0};
static std::atomic<uint64_t> gNoCopyFallbackUnaligned{0};
static std::atomic<uint64_t> gNoCopyFallbackReadOnly{0};
static std::atomic<uint64_t> gNoCopyFallbackRemapErr{0};
static std::atomic<uint64_t> gNoCopyCommitSyncCopies{0};
static std::atomic<uint64_t> gNoCopyCommitSyncBytes{0};
static std::atomic<uint64_t> gNoCopyMaxAliasedLen{0};
static std::atomic<uint64_t> gNoCopyMaxNoDeallocLen{0};
static std::atomic<uint64_t> gNoCopyLastLogNs{0};

static void xcmAtomicMax(std::atomic<uint64_t> &slot, uint64_t val) {
    uint64_t cur = slot.load(std::memory_order_relaxed);
    while (val > cur && !slot.compare_exchange_weak(cur, val, std::memory_order_relaxed)) {}
}

static void xcmMaybeLogNoCopyStats(void) {
    uint64_t now = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    uint64_t prev = gNoCopyLastLogNs.load(std::memory_order_relaxed);
    if (prev != 0 && now - prev < 15ULL * 1000000000ULL) return;
    if (!gNoCopyLastLogNs.compare_exchange_strong(prev, now, std::memory_order_relaxed)) return;
    os_log_info(OS_LOG_DEFAULT,
                "XnuCpuMetal: NoCopy stats aliased=%llu(max=%llu) noDealloc=%llu(max=%llu) ro=%llu unal=%llu remapErr=%llu commitSyncCopies=%llu commitSyncBytes=%llu",
                (unsigned long long)gNoCopyAliased.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyMaxAliasedLen.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyFallbackNoDeallocator.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyMaxNoDeallocLen.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyFallbackReadOnly.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyFallbackUnaligned.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyFallbackRemapErr.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyCommitSyncCopies.load(std::memory_order_relaxed),
                (unsigned long long)gNoCopyCommitSyncBytes.load(std::memory_order_relaxed));
}

static BOOL xcmRangeIsFullyWritable(void *ptr, size_t len) {
    if (!ptr || len == 0) return NO;
    mach_vm_address_t cur = (mach_vm_address_t)ptr;
    mach_vm_address_t end = cur + (mach_vm_size_t)len;
    if (end < cur) return NO;
    while (cur < end) {
        mach_vm_address_t regAddr = cur;
        mach_vm_size_t regSize = 0;
        vm_region_basic_info_data_64_t info;
        mach_msg_type_number_t count = VM_REGION_BASIC_INFO_COUNT_64;
        mach_port_t obj = MACH_PORT_NULL;
        kern_return_t kr = mach_vm_region(mach_task_self(), &regAddr, &regSize,
                                          VM_REGION_BASIC_INFO_64,
                                          (vm_region_info_t)&info, &count, &obj);
        if (obj != MACH_PORT_NULL) mach_port_deallocate(mach_task_self(), obj);
        if (kr != KERN_SUCCESS || regSize == 0 || regAddr > cur) return NO;
        if ((info.protection & VM_PROT_WRITE) == 0) return NO;
        mach_vm_address_t next = regAddr + regSize;
        if (next <= cur) return NO;
        cur = next;
    }
    return YES;
}

@interface XcmBuffer : XcmObject {
@public
    Xm2vBuffer *_handle;
    id _device;
    MTLResourceOptions _options;
    uint64_t _length;
    MTLPurgeableState _purgeable;
    void (^_fallbackDeallocator)(void *, NSUInteger);
    void *_fallbackPtr;
    NSUInteger _fallbackLen;
    BOOL _fallbackAliased;
    BOOL _fallbackReadOnly;
    BOOL _contentsAccessed;
#ifdef XCM_WINDOW_HANDOFF
    std::unique_ptr<XcmWindowPublication> _windowPublication;
#endif
}
- (instancetype)initWithHandle:(Xm2vBuffer *)h device:(id)dev options:(MTLResourceOptions)opts;
- (void)syncFromFallbackHostMemory;
@end

@implementation XcmBuffer
- (instancetype)initWithHandle:(Xm2vBuffer *)h device:(id)dev options:(MTLResourceOptions)opts {
    if ((self = [super init])) {
        _handle = h;
        _device = dev;
        _options = opts;
        _length = xm2v_buffer_length(h);
        _purgeable = MTLPurgeableStateNonVolatile;
    }
    return self;
}
- (void)dealloc {
    if (_fallbackAliased && _fallbackDeallocator && _fallbackPtr && _fallbackLen) {
        // Detach caller's VA from the GPU blob's physical pages BEFORE releasing _handle
        // (XnuDrm::doUnmap releases the Linux physical pages immediately on XNUDRM_UNMAP).
        // Aliasing is only enabled when `_fallbackDeallocator != nil`, so the Metal NoCopy
        // contract guarantees `_fallbackPtr` remains mapped and exclusively owned by this
        // buffer until `_fallbackDeallocator` is invoked below.
        mach_vm_address_t addr = (mach_vm_address_t)_fallbackPtr;
        if (xcmRangeIsFullyWritable(_fallbackPtr, _fallbackLen)) {
            mach_vm_allocate(mach_task_self(), &addr, (mach_vm_size_t)_fallbackLen,
                             VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE);
        }
        _fallbackAliased = NO;
    }
#ifdef XCM_WINDOW_HANDOFF
    // Last texture, view and submitted command have relinquished this backing.
    const bool offered = _windowPublication && _windowPublication->offer(_handle);
#endif
    if (_handle) { xm2v_buffer_release(_handle); _handle = nullptr; }
#ifdef XCM_WINDOW_HANDOFF
    if (offered) _windowPublication->announce();
#endif
    if (_fallbackDeallocator) {
        void (^d)(void *, NSUInteger) = _fallbackDeallocator;
        _fallbackDeallocator = nil;
        d(_fallbackPtr, (NSUInteger)_length);
    }
}
- (void)syncFromFallbackHostMemory {
    // True physical-page alias & read-only buffers never need per-commit host copies.
    if (_fallbackAliased || _fallbackReadOnly || !_fallbackPtr || !_fallbackLen || !_handle || _contentsAccessed) return;
    void *dst = xm2v_buffer_contents(_handle);
    if (dst && dst != _fallbackPtr) {
        memcpy(dst, _fallbackPtr, _fallbackLen);
        gNoCopyCommitSyncCopies.fetch_add(1, std::memory_order_relaxed);
        gNoCopyCommitSyncBytes.fetch_add((uint64_t)_fallbackLen, std::memory_order_relaxed);
        xcmMaybeLogNoCopyStats();
        if (self.storageMode == MTLStorageModeManaged) {
            xm2v_buffer_did_modify_range(_handle, 0, _fallbackLen);
        }
    }
}
- (id<MTLDevice>)device { return _device; }
- (void *)contents {
    if (_fallbackAliased) return _fallbackPtr;
    _contentsAccessed = YES;
    return _handle ? xm2v_buffer_contents(_handle) : nullptr;
}
- (NSUInteger)length { return (NSUInteger)_length; }
- (uint64_t)gpuAddress { return _handle ? xm2v_buffer_gpu_address(_handle) : 0; }
- (void)didModifyRange:(NSRange)range {
    [self syncFromFallbackHostMemory];
    if (_handle) xm2v_buffer_did_modify_range(_handle, range.location, range.length);
}
- (MTLResourceOptions)resourceOptions { return _options; }
- (MTLStorageMode)storageMode { return (MTLStorageMode)((_options & MTLResourceStorageModeMask) >> MTLResourceStorageModeShift); }
- (MTLCPUCacheMode)cpuCacheMode { return (MTLCPUCacheMode)((_options & MTLResourceCPUCacheModeMask) >> MTLResourceCPUCacheModeShift); }
- (MTLHazardTrackingMode)hazardTrackingMode { return (MTLHazardTrackingMode)((_options & MTLResourceHazardTrackingModeMask) >> MTLResourceHazardTrackingModeShift); }
- (NSUInteger)allocatedSize { return (NSUInteger)_length; }
- (MTLPurgeableState)setPurgeableState:(MTLPurgeableState)state {
    MTLPurgeableState prev = _purgeable;
    if (state != MTLPurgeableStateKeepCurrent) _purgeable = state;
    return prev;
}
@end

/* ======================== Texture (with IOSurface bidirectional sync) ======================== */

static constexpr MTLTextureSwizzleChannels kXcmIdentitySwizzle{
    MTLTextureSwizzleRed, MTLTextureSwizzleGreen, MTLTextureSwizzleBlue, MTLTextureSwizzleAlpha
};

static bool xcmIsIdentitySwizzle(MTLTextureSwizzleChannels value) {
    return value.red == MTLTextureSwizzleRed && value.green == MTLTextureSwizzleGreen &&
           value.blue == MTLTextureSwizzleBlue && value.alpha == MTLTextureSwizzleAlpha;
}

static MTLTextureSwizzle xcmParentSwizzleChannel(MTLTextureSwizzleChannels parent,
                                               MTLTextureSwizzle channel) {
    switch (channel) {
        case MTLTextureSwizzleRed: return parent.red;
        case MTLTextureSwizzleGreen: return parent.green;
        case MTLTextureSwizzleBlue: return parent.blue;
        case MTLTextureSwizzleAlpha: return parent.alpha;
        default: return channel;
    }
}

@interface XcmTexture : XcmObject {
@public
    Xm2vTexture *_handle;
    id _device;
    MTLTextureType _textureType;
    MTLPixelFormat _pixelFormat;
    NSUInteger _width, _height, _depth, _mipLevels, _sampleCount, _arrayLength;
    MTLTextureUsage _usage;
    MTLResourceOptions _options;
    MTLPurgeableState _purgeable;
    IOSurfaceRef _iosurface;
    NSUInteger _iosurfacePlane;
    uint32_t _iosurfaceSeed;
    BOOL _iosurfaceSyncedIn;
    BOOL _iosurfaceIsYCbCrBacking;
    XcmBuffer *_buffer;
    XcmBuffer *_seededIOSurfaceBacking;
#ifdef XR_RING
    // Not an MTLBuffer view: the backing is private to this texture and its views.
    XcmBuffer *_ringBacking;
#ifdef XCM_WINDOW_HANDOFF
    __weak XcmTexture *_windowSample;
#endif
#endif
    NSUInteger _bufferOffset;
    NSUInteger _bufferBytesPerRow;
@private
    BOOL _isIOSurfaceTextureView;
    MTLTextureSwizzleChannels _swizzle;
    uint64_t _iosurfaceMirrorGeneration;
    uint64_t _iosurfaceBackingGeneration;
@package
    std::atomic<uint64_t> _compositionWitnessID;
}
- (instancetype)initWithHandle:(Xm2vTexture *)h device:(id)dev descriptor:(MTLTextureDescriptor *)desc;
- (void)setIOSurfaceYCbCrBackingGeneration:(uint64_t)generation;
- (BOOL)isIOSurfaceFreshAtSeed:(uint32_t)seed generation:(uint64_t)generation;
- (BOOL)recordIOSurfaceFreshnessAtSeed:(uint32_t)seed generation:(uint64_t)generation;
- (BOOL)usesOrdinaryBGRAMirror;
- (BOOL)syncFromIOSurfaceIfNeeded;
- (BOOL)prepareIOSurfaceRead;
- (void)syncToIOSurface;
- (BOOL)hasPartialIOSurfaceBlitAtOrigin:(MTLOrigin)origin size:(MTLSize)size;
@end


// Opt-in sampling of one wallpaper upload in WindowServer.
enum class XcmWallpaperProbeMode { Off, CPU, GPU, Terminal };

struct XcmWallpaperCut {
    unsigned x;
    unsigned y;
    unsigned width;
};

static constexpr XcmWallpaperCut kWallpaperCuts[] = {
    { 912,   45, 32 }, { 1072,   45, 16 }, { 1280,   45, 16 },
    { 912,  228, 16 }, {  912,  363, 16 },
    {3168, 1958, 32 }, { 2272, 2066, 32 }, { 2320, 2128, 48 },
};
static constexpr size_t kWallpaperCutCount = sizeof(kWallpaperCuts) / sizeof(kWallpaperCuts[0]);
static constexpr size_t kWallpaperRows = 5;
static constexpr size_t kWallpaperReadbackStride = 256;
static constexpr size_t kWallpaperReadbackCutBytes = kWallpaperRows * kWallpaperReadbackStride;

struct XcmWallpaperUpload {
    XcmWallpaperProbeMode mode;
    const char *route;
    const char *armedBy;
    MTLRegion region;
    size_t pitch;
    unsigned firstByteAlignment;
    uint32_t sid;
    uint32_t surfaceFormat;
    uint32_t seed;
    size_t plane;
    bool present[kWallpaperCutCount];
    uint8_t bytes[kWallpaperCutCount][kWallpaperRows][48 * 4];
};

static Xm2vDevice *xcmWallpaperProbeDevice();
static uint64_t xcmIOSurfaceRecoveryGeneration();

struct XcmWallpaperConfig {
    XcmWallpaperProbeMode mode = XcmWallpaperProbeMode::Off;
    const char *route = nullptr;
    const char *armedBy = nullptr;
    unsigned ordinal = 1;
};

static unsigned xcmTerminalProbeOrdinal(const char *value) {
    if (!value) return 1;
    return value[0] >= '1' && value[0] <= '3' && value[1] == '\0'
        ? (unsigned)(value[0] - '0') : 0;
}

static XcmWallpaperConfig xcmWallpaperConfig() {
    static const auto config = []() -> XcmWallpaperConfig {
        const char *name = getprogname();
        const bool windowServer = name && strcmp(name, "WindowServer") == 0;
        const bool terminal = name && strcmp(name, "Terminal") == 0;
        if (!windowServer && !terminal) return {};
        auto parse = [&](const char *value, const char *route, const char *ordinal,
                         const char *armedBy) -> XcmWallpaperConfig {
            const bool upload = !route || !strcmp(route, "iosurface") || !strcmp(route, "replace");
            if (!strcmp(value, "terminal")) {
                const unsigned n = xcmTerminalProbeOrdinal(ordinal);
                if (n && (upload || !strcmp(route, "writeback")))
                    return {XcmWallpaperProbeMode::Terminal, route, armedBy, n};
            } else if (windowServer && upload && !ordinal) {
                if (!strcmp(value, "cpu")) return {XcmWallpaperProbeMode::CPU, route, armedBy};
                if (!strcmp(value, "gpu")) return {XcmWallpaperProbeMode::GPU, route, armedBy};
            }
            return {};
        };
        if (const char *value = getenv("YUDI_WALLPAPER_UPLOAD_PROBE")) {
            const char *ordinal = !strcmp(value, "terminal")
                ? getenv("YUDI_TERMINAL_PROBE_ORDINAL") : nullptr;
            return parse(value, getenv("YUDI_WALLPAPER_UPLOAD_ROUTE"), ordinal, "env");
        }
        int fd = open("/private/var/tmp/yudi-wallpaper-upload-probe.mode",
                      O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
        if (fd < 0) return {};
        char value[32] = {};
        struct stat info = {};
        const bool valid = fstat(fd, &info) == 0 && S_ISREG(info.st_mode) && info.st_uid == 0 &&
                           !(info.st_mode & (S_IWGRP | S_IWOTH)) &&
                           info.st_size > 0 && info.st_size < (off_t)sizeof(value);
        const ssize_t count = valid ? read(fd, value, (size_t)info.st_size) : -1;
        close(fd);
        if (!valid || count != info.st_size || memchr(value, '\0', (size_t)count)) return {};
        if (value[count - 1] == '\n') value[count - 1] = '\0';
        char *arg = strchr(value, ' ');
        if (arg) *arg++ = '\0';
        char *ordinal = nullptr;
        if (arg && !strcmp(value, "terminal")) {
            ordinal = strchr(arg, ' ');
            if (ordinal) *ordinal++ = '\0';
            else if (xcmTerminalProbeOrdinal(arg)) {
                ordinal = arg;
                arg = nullptr;
            }
        }
        // File strings are local to this parser. Map recognized routes to static strings.
        const char *route = nullptr;
        if (arg) {
            if (!strcmp(arg, "iosurface")) route = "iosurface";
            else if (!strcmp(arg, "replace")) route = "replace";
            else if (!strcmp(arg, "writeback")) route = "writeback";
            else return {};
        }
        return parse(value, route, ordinal, "file");
    }();
    return config;
}

static bool xcmWallpaperContains(MTLRegion region, XcmWallpaperCut cut) {
    return cut.x >= region.origin.x && cut.y >= region.origin.y &&
           cut.x + cut.width <= region.origin.x + region.size.width &&
           cut.y + kWallpaperRows <= region.origin.y + region.size.height;
}

static std::unique_ptr<XcmWallpaperUpload> xcmStartWallpaperUpload(
        XcmTexture *texture, MTLRegion region, NSUInteger level, NSUInteger slice,
        const void *source, size_t pitch, size_t sourceSize, const char *route,
        const uint32_t *lockedIOSurfaceSeed) {
    if (texture->_width != 3840 || texture->_height != 2160 ||
        texture->_pixelFormat != MTLPixelFormatBGRA8Unorm ||
        texture->_depth != 1 || texture->_sampleCount != 1 ||
        level || slice || region.origin.z || region.size.depth != 1 || !source)
        return {};
    const auto config = xcmWallpaperConfig();
    if ((config.mode != XcmWallpaperProbeMode::CPU && config.mode != XcmWallpaperProbeMode::GPU) ||
        (config.route && strcmp(config.route, route) != 0))
        return {};
    if (region.origin.x > 3840 || region.size.width > 3840 - region.origin.x ||
        region.origin.y > 2160 || region.size.height > 2160 - region.origin.y ||
        !region.size.width || !region.size.height || pitch < region.size.width * 4 ||
        pitch > SIZE_MAX / region.size.height ||
        (sourceSize && sourceSize < (region.size.height - 1) * pitch + region.size.width * 4))
        return {};
    bool matches = false;
    for (const auto cut : kWallpaperCuts) matches |= xcmWallpaperContains(region, cut);
    static std::atomic_flag captured = ATOMIC_FLAG_INIT;
    if (!matches || captured.test_and_set(std::memory_order_relaxed)) return {};
    auto probe = std::unique_ptr<XcmWallpaperUpload>(new (std::nothrow) XcmWallpaperUpload{});
    if (!probe) return {};
    probe->mode = config.mode;
    probe->route = route;
    probe->armedBy = config.armedBy;
    probe->region = region;
    probe->pitch = pitch;
    probe->firstByteAlignment = (unsigned)(reinterpret_cast<uintptr_t>(source) & 63);
    if (auto surface = texture->_iosurface) {
        probe->sid = IOSurfaceGetID(surface);
        probe->surfaceFormat = IOSurfaceGetPixelFormat(surface);
        probe->seed = lockedIOSurfaceSeed ? *lockedIOSurfaceSeed : IOSurfaceGetSeed(surface);
        probe->plane = texture->_iosurfacePlane;
    }
    const auto *pixels = static_cast<const uint8_t *>(source);
    for (size_t i = 0; i < kWallpaperCutCount; ++i) {
        const auto cut = kWallpaperCuts[i];
        if (!xcmWallpaperContains(region, cut)) continue;
        probe->present[i] = true;
        const auto *start = pixels + (cut.y - region.origin.y) * pitch +
                            (cut.x - region.origin.x) * 4;
        for (size_t row = 0; row < kWallpaperRows; ++row)
            memcpy(probe->bytes[i][row], start + row * pitch, cut.width * 4);
    }
    return probe;
}

static unsigned long long xcmWallpaperHash(const uint8_t *p) {
    uint64_t hash = 0xcbf29ce484222325ULL;
    for (unsigned i = 0; i < 64; ++i) {
        hash ^= p[i];
        hash *= 0x100000001b3ULL;
    }
    return (unsigned long long)hash;
}

static void xcmWallpaperLog(const char *format, ...) __attribute__((format(printf, 1, 2)));

static void xcmWallpaperLog(const char *format, ...) {
    char line[512] = {};
    va_list args;
    va_start(args, format);
    vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    fprintf(stderr, "%s\n", line);
    os_log(OS_LOG_DEFAULT, "%{public}s", line);
}

static void xcmLogWallpaperLines(const XcmWallpaperUpload &probe, const uint8_t *readback) {
    for (size_t i = 0; i < kWallpaperCutCount; ++i) {
        if (!probe.present[i]) continue;
        const auto cut = kWallpaperCuts[i];
        for (size_t row = 0; row < kWallpaperRows; ++row) {
            for (unsigned x = 0; x < cut.width; x += 16) {
                const auto *cpu = probe.bytes[i][row] + x * 4;
                uint32_t first = 0;
                memcpy(&first, cpu, sizeof(first));
                if (readback) {
                    const auto *gpu = readback + i * kWallpaperReadbackCutBytes +
                                      row * kWallpaperReadbackStride + x * 4;
                    uint32_t gpuFirst = 0;
                    memcpy(&gpuFirst, gpu, sizeof(gpuFirst));
                    xcmWallpaperLog("YUDI_WALL_UPLOAD_LINE x=%u y=%zu cpu=%016llx gpu=%016llx same=%d first_bgra=%08x gpu_first_bgra=%08x",
                            cut.x + x, cut.y + row, xcmWallpaperHash(cpu),
                            xcmWallpaperHash(gpu), memcmp(cpu, gpu, 64) == 0, first, gpuFirst);
                } else {
                    xcmWallpaperLog("YUDI_WALL_UPLOAD_LINE x=%u y=%zu cpu=%016llx first_bgra=%08x",
                            cut.x + x, cut.y + row, xcmWallpaperHash(cpu), first);
                }
            }
        }
    }
}

static void xcmFinishWallpaperUpload(XcmTexture *texture, const XcmWallpaperUpload &probe, bool uploaded) {
    xcmWallpaperLog("YUDI_WALL_UPLOAD route=%s arm=%s mode=%s uploaded=%d fmt=%lu size=%lux%lu region=%lu,%lu+%lux%lu pitch=%zu base_mod64=%u surface=0x%x surface_fmt=0x%x seed=%u plane=%zu opts=0x%lx usage=0x%lx",
            probe.route, probe.armedBy,
            probe.mode == XcmWallpaperProbeMode::GPU ? "gpu" : "cpu", uploaded,
            (unsigned long)texture->_pixelFormat, (unsigned long)texture->_width,
            (unsigned long)texture->_height, (unsigned long)probe.region.origin.x,
            (unsigned long)probe.region.origin.y, (unsigned long)probe.region.size.width,
            (unsigned long)probe.region.size.height, probe.pitch, probe.firstByteAlignment,
            probe.sid, probe.surfaceFormat, probe.seed, probe.plane,
            (unsigned long)texture->_options, (unsigned long)texture->_usage);

    Xm2vBuffer *buffer = nullptr;
    Xm2vQueue *queue = nullptr;
    Xm2vCommandBuffer *cb = nullptr;
    const uint8_t *readback = nullptr;
    if (uploaded && probe.mode == XcmWallpaperProbeMode::GPU) {
        if (auto *device = xcmWallpaperProbeDevice()) {
            constexpr size_t length = kWallpaperCutCount * kWallpaperReadbackCutBytes;
            buffer = xm2v_buffer_new(device, length, MTLResourceStorageModeShared, nullptr);
            void *destination = buffer ? xm2v_buffer_contents(buffer) : nullptr;
            // The scratch is independent of the sampled texture. Flush any CPU initialization
            // before the GPU writes it, then invalidate CPU copies before reading the result.
            const int before = destination ? sys_cache_control(kCacheFunctionFlushDcache, destination, length) : -1;
            int after = -1;
            queue = before == 0 ? xm2v_queue_new(device) : nullptr;
            cb = queue ? xm2v_command_buffer_new(queue) : nullptr;
            auto *blit = cb ? xm2v_blit_encoder_new(cb) : nullptr;
            bool copied = blit != nullptr;
            if (blit) {
                for (size_t i = 0; i < kWallpaperCutCount && copied; ++i) {
                    if (!probe.present[i]) continue;
                    const auto cut = kWallpaperCuts[i];
                    copied = xm2v_blit_encoder_copy_texture_to_buffer(
                        blit, texture->_handle, 0, 0, cut.x, cut.y, 0, cut.width,
                        kWallpaperRows, 1, buffer, i * kWallpaperReadbackCutBytes,
                        kWallpaperReadbackStride, 0);
                    if (!copied)
                        xcmWallpaperLog("YUDI_WALL_UPLOAD_GPU encode_error=%s", xm2v_last_error() ?: "-");
                }
                const bool ended = xm2v_blit_encoder_end(blit);
                copied &= ended;
            }
            if (copied && xm2v_command_buffer_commit(cb) &&
                xm2v_command_buffer_wait_until_completed(cb, 500) &&
                xm2v_command_buffer_status(cb) == MTLCommandBufferStatusCompleted) {
                after = sys_cache_control(kCacheFunctionFlushDcache, destination, length);
                if (after == 0) readback = static_cast<const uint8_t *>(destination);
            }
            xcmWallpaperLog("YUDI_WALL_UPLOAD_GPU dst_cache_before=%d dst_cache_after=%d", before, after);
            if (!readback)
                xcmWallpaperLog("YUDI_WALL_UPLOAD_GPU unavailable status=%u err=%s",
                        cb ? xm2v_command_buffer_status(cb) : 0, xm2v_last_error() ?: "-");
        } else {
            xcmWallpaperLog("YUDI_WALL_UPLOAD_GPU unavailable no_device");
        }
    }
    xcmLogWallpaperLines(probe, readback);
    if (cb) xm2v_command_buffer_release(cb);
    if (queue) xm2v_queue_release(queue);
    if (buffer) xm2v_buffer_release(buffer);
    xcmWallpaperLog("YUDI_WALL_UPLOAD_END gpu_read=%d", readback != nullptr);
}


// Coordinates are local to the 860px Terminal backing. Adjacent rows are controls.
struct XcmTerminalLine { unsigned x, y; };
static constexpr XcmTerminalLine kTerminalLines[] = {
    {112,32}, {112,33}, {112,34}, {512,35}, {512,36}, {512,37},
    {112,488}, {112,489}, {128,489}, {144,489},
    {240,490}, {256,490}, {272,490},
    {368,491}, {384,491}, {400,491},
    {496,492}, {512,492}, {528,492},
    {624,493}, {640,493}, {656,493},
    {752,494}, {768,494}, {784,494},
    {128,497}, {256,497}, {256,498}, {272,498},
};
static constexpr size_t kTerminalLineCount = sizeof(kTerminalLines) / sizeof(kTerminalLines[0]);

static constexpr unsigned xcmTerminalTitleHeight(size_t height) {
    return height == 467 ? 32u : 0u;
}

static constexpr XcmTerminalLine xcmTerminalLineAt(size_t index, size_t height) {
    const auto line = kTerminalLines[index];
    return {line.x, line.y - xcmTerminalTitleHeight(height)};
}

struct XcmTerminalProbe {
    const char *route;
    const char *armedBy;
    MTLRegion region;
    size_t width;
    size_t height;
    size_t pixelFormat;
    size_t pitch;
    size_t surfacePitch;
    unsigned baseMod4096;
    uint32_t sid;
    uint32_t surfaceFormat;
    uint32_t seed;
    size_t plane;
    unsigned ordinal;
    bool writeback;
    bool present[kTerminalLineCount];
    size_t inputOffset[kTerminalLineCount];
    uint8_t before[kTerminalLineCount][64];
    uint8_t after[kTerminalLineCount][64];
};

static std::unique_ptr<XcmTerminalProbe> xcmStartTerminalProbe(
        XcmTexture *texture, MTLRegion region, NSUInteger level, NSUInteger slice,
        const void *source, size_t pitch, size_t sourceSize, const char *route,
        bool writeback, const uint32_t *lockedSeed) {
    const size_t width = texture->_width, height = texture->_height;
    if (width != 860 || (height != 467 && (height < 498 || height > 500)) ||
        (texture->_pixelFormat != MTLPixelFormatBGRA8Unorm &&
         texture->_pixelFormat != MTLPixelFormatBGRA8Unorm_sRGB) ||
        texture->_depth != 1 || texture->_sampleCount != 1 || !source ||
        level || slice || region.origin.z || region.size.depth != 1)
        return {};
    const auto config = xcmWallpaperConfig();
    if (config.mode != XcmWallpaperProbeMode::Terminal ||
        (config.route && strcmp(config.route, route) != 0))
        return {};
    if (region.origin.x > width || region.size.width > width - region.origin.x ||
        region.origin.y > height || region.size.height > height - region.origin.y ||
        !region.size.width || !region.size.height || pitch < region.size.width * 4 ||
        pitch > SIZE_MAX / region.size.height ||
        (sourceSize && sourceSize < (region.size.height - 1) * pitch + region.size.width * 4))
        return {};
    auto includes = [&](XcmTerminalLine line) {
        return line.x >= region.origin.x && line.y >= region.origin.y &&
               line.x + 16 <= region.origin.x + region.size.width &&
               line.y < region.origin.y + region.size.height;
    };
    bool any = false;
    for (size_t i = 0; i < kTerminalLineCount; ++i) any |= includes(xcmTerminalLineAt(i, height));
    if (!any) return {};
    // Upload and writeback have independent ordinals, so one sample on either path
    // cannot consume the other. Each process logs at most one sample per direction.
    static std::atomic<unsigned> seen[2] = {};
    auto &attempt = seen[writeback];
    if (attempt.load(std::memory_order_relaxed) >= config.ordinal ||
        attempt.fetch_add(1, std::memory_order_relaxed) + 1 != config.ordinal)
        return {};

    auto probe = std::unique_ptr<XcmTerminalProbe>(new (std::nothrow) XcmTerminalProbe{});
    if (!probe) return {};
    probe->route = route;
    probe->armedBy = config.armedBy;
    probe->region = region;
    probe->width = width;
    probe->height = height;
    probe->pixelFormat = texture->_pixelFormat;
    probe->pitch = pitch;
    probe->baseMod4096 = (unsigned)(reinterpret_cast<uintptr_t>(source) & 4095);
    probe->ordinal = config.ordinal;
    probe->writeback = writeback;
    if (auto surface = texture->_iosurface) {
        probe->sid = IOSurfaceGetID(surface);
        probe->surfaceFormat = IOSurfaceGetPixelFormat(surface);
        probe->seed = lockedSeed ? *lockedSeed : IOSurfaceGetSeed(surface);
        probe->plane = texture->_iosurfacePlane;
        const size_t planes = IOSurfaceGetPlaneCount(surface);
        probe->surfacePitch = planes && probe->plane < planes
            ? IOSurfaceGetBytesPerRowOfPlane(surface, probe->plane)
            : IOSurfaceGetBytesPerRow(surface);
    }
    auto *bytes = static_cast<const uint8_t *>(source);
    for (size_t i = 0; i < kTerminalLineCount; ++i) {
        const auto line = xcmTerminalLineAt(i, height);
        if (!includes(line)) continue;
        probe->present[i] = true;
        const size_t offset = (line.y - region.origin.y) * pitch + (line.x - region.origin.x) * 4;
        probe->inputOffset[i] = offset;
        memcpy(probe->before[i], bytes + offset, 64);
    }
    return probe;
}

static void xcmTerminalCopyAfter(XcmTerminalProbe &probe, const void *source) {
    auto *bytes = static_cast<const uint8_t *>(source);
    for (size_t i = 0; i < kTerminalLineCount; ++i)
        if (probe.present[i]) memcpy(probe.after[i], bytes + probe.inputOffset[i], 64);
}

static int xcmTerminalGray(const uint8_t *bytes) {
    const unsigned first = bytes[0];
    for (size_t i = 0; i < 64; i += 4)
        if (bytes[i] != first || bytes[i+1] != first || bytes[i+2] != first || bytes[i+3] != 255)
            return -1;
    return first;
}

static void xcmFinishTerminalProbe(const XcmTerminalProbe &probe, bool succeeded, uint32_t seedAfter) {
    const char *process = getprogname();
    xcmWallpaperLog("YUDI_TERMINAL_SURFACE process=%s pid=%d route=%s arm=%s ordinal=%u success=%d fmt=%zu size=%zux%zu region=%lu,%lu+%lux%lu pitch=%zu io_pitch=%zu base_mod4096=%u sid=0x%x surface_fmt=0x%x seed=%u seed_after=%u plane=%zu title_rows_removed=%u",
        process, getpid(), probe.route, probe.armedBy, probe.ordinal, succeeded,
        probe.pixelFormat, probe.width, probe.height, (unsigned long)probe.region.origin.x,
        (unsigned long)probe.region.origin.y, (unsigned long)probe.region.size.width,
        (unsigned long)probe.region.size.height, probe.pitch, probe.surfacePitch,
        probe.baseMod4096, probe.sid, probe.surfaceFormat, probe.seed, seedAfter, probe.plane,
        xcmTerminalTitleHeight(probe.height));
    for (size_t i = 0; i < kTerminalLineCount; ++i) {
        if (!probe.present[i]) continue;
        const auto line = xcmTerminalLineAt(i, probe.height);
        const size_t ioOffset = probe.surfacePitch ? line.y * probe.surfacePitch + line.x * 4 : 0;
        uint32_t first = 0;
        memcpy(&first, probe.before[i], sizeof(first));
        if (probe.writeback) {
            uint32_t after = 0;
            memcpy(&after, probe.after[i], sizeof(after));
            xcmWallpaperLog("YUDI_TERMINAL_SURFACE_LINE pid=%d sid=0x%x route=writeback x=%u y=%u byte_off=%zu io_off=%zu io_page_off=%zu pre=%016llx post=%016llx pre_first=%08x post_first=%08x pre_gray=%d post_gray=%d",
                getpid(), probe.sid, line.x, line.y, probe.inputOffset[i], ioOffset, ioOffset & 4095,
                xcmWallpaperHash(probe.before[i]), xcmWallpaperHash(probe.after[i]), first, after,
                xcmTerminalGray(probe.before[i]), xcmTerminalGray(probe.after[i]));
        } else {
            xcmWallpaperLog("YUDI_TERMINAL_SURFACE_LINE pid=%d sid=0x%x route=%s x=%u y=%u byte_off=%zu io_off=%zu io_page_off=%zu input=%016llx first=%08x gray=%d",
                getpid(), probe.sid, probe.route, line.x, line.y, probe.inputOffset[i], ioOffset,
                ioOffset & 4095, xcmWallpaperHash(probe.before[i]), first,
                xcmTerminalGray(probe.before[i]));
        }
    }
    xcmWallpaperLog("YUDI_TERMINAL_SURFACE_END pid=%d sid=0x%x route=%s", getpid(), probe.sid, probe.route);
}

@protocol XcmIOSurfaceWriter <NSObject>
- (void)_waitForIOSurfaceWriteback;
@end

@implementation XcmTexture
- (instancetype)initWithHandle:(Xm2vTexture *)h device:(id)dev descriptor:(MTLTextureDescriptor *)desc {
    if ((self = [super init])) {
        _handle = h;
        _device = dev;
        _textureType = desc.textureType;
        _pixelFormat = desc.pixelFormat;
        _width = desc.width;
        _height = desc.height;
        _depth = desc.depth;
        _mipLevels = desc.mipmapLevelCount;
        _sampleCount = desc.sampleCount;
        _arrayLength = desc.arrayLength;
        _usage = desc.usage;
        _options = desc.resourceOptions;
        _swizzle = kXcmIdentitySwizzle;
        _compositionWitnessID.store(0, std::memory_order_relaxed);
        _purgeable = MTLPurgeableStateNonVolatile;
    }
    return self;
}
- (void)dealloc {
    if (_handle) { xm2v_texture_release(_handle); _handle = nullptr; }
    if (_iosurface) { CFRelease(_iosurface); _iosurface = nullptr; }
}
static std::mutex gIOSurfaceWriterLock;
static std::unordered_map<uint32_t, __weak id> gIOSurfaceLastWriter;

static void xcmRecordIOSurfaceWriter(IOSurfaceRef surf, id cmdBuf) {
    if (!surf || !cmdBuf) return;
    uint32_t sid = IOSurfaceGetID(surf);
    if (!sid) return;
    std::lock_guard<std::mutex> lk(gIOSurfaceWriterLock);
    if (gIOSurfaceLastWriter.size() > 256) {
        for (auto it = gIOSurfaceLastWriter.begin(); it != gIOSurfaceLastWriter.end(); ) {
            id w = it->second;
            if (!w) it = gIOSurfaceLastWriter.erase(it);
            else ++it;
        }
    }
    gIOSurfaceLastWriter[sid] = cmdBuf;
}

static void xcmFlushIOSurfaceWriter(IOSurfaceRef surf) {
    if (!surf) return;
    uint32_t sid = IOSurfaceGetID(surf);
    if (!sid) return;
    id writer = nil;
    {
        std::lock_guard<std::mutex> lk(gIOSurfaceWriterLock);
        auto it = gIOSurfaceLastWriter.find(sid);
        if (it != gIOSurfaceLastWriter.end()) writer = it->second;
    }
    // Only successfully committed XcmCommandBuffers enter the writer table.
    [(id<XcmIOSurfaceWriter>)writer _waitForIOSurfaceWriteback];
}

static NSUInteger xcmPixelFormatBpp(MTLPixelFormat fmt) {
    switch (fmt) {
        case MTLPixelFormatA8Unorm: case MTLPixelFormatR8Unorm: case MTLPixelFormatR8Snorm:
        case MTLPixelFormatR8Uint: case MTLPixelFormatR8Sint: case MTLPixelFormatStencil8:
            return 1;
        case MTLPixelFormatR16Unorm: case MTLPixelFormatR16Snorm: case MTLPixelFormatR16Uint:
        case MTLPixelFormatR16Sint: case MTLPixelFormatR16Float: case MTLPixelFormatRG8Unorm:
        case MTLPixelFormatRG8Snorm: case MTLPixelFormatRG8Uint: case MTLPixelFormatRG8Sint:
        case MTLPixelFormatDepth16Unorm:
            return 2;
        case MTLPixelFormatRGBA16Unorm: case MTLPixelFormatRGBA16Snorm: case MTLPixelFormatRGBA16Uint:
        case MTLPixelFormatRGBA16Sint: case MTLPixelFormatRGBA16Float:
        case MTLPixelFormatRG32Uint: case MTLPixelFormatRG32Sint: case MTLPixelFormatRG32Float:
        case MTLPixelFormatDepth32Float_Stencil8:
        case MTLPixelFormatBGRA10_XR: case MTLPixelFormatBGRA10_XR_sRGB:
            return 8;
        case MTLPixelFormatRGBA32Uint: case MTLPixelFormatRGBA32Sint: case MTLPixelFormatRGBA32Float:
            return 16;
        default:
            return 4;
    }
}

// Resolve linear base pointer and bytes-per-row for an IOSurface plane (while locked),
// treating '&'-prefixed lossless-compressed formats (&BGA, &b3a, &RhA, &R10, etc.) as linear
// uncompressed rows and computing 64-byte aligned planes for 2-plane b3a8/&b3a when bpr==0.
static bool xcmIOSurfacePlaneLayout(IOSurfaceRef surf, NSUInteger plane, NSUInteger width, NSUInteger height,
                                    MTLPixelFormat fmt, void **outBase, size_t *outBpr) {
    if (!surf || !width || !height) return false;
    void *rootBase = IOSurfaceGetBaseAddress(surf);
    size_t allocSz = IOSurfaceGetAllocSize(surf);
    size_t planeCount = IOSurfaceGetPlaneCount(surf);
    bool usePlane = (planeCount > 0 && plane < planeCount);
    void *base = usePlane ? IOSurfaceGetBaseAddressOfPlane(surf, plane) : rootBase;
    size_t bpr = usePlane ? IOSurfaceGetBytesPerRowOfPlane(surf, plane) : IOSurfaceGetBytesPerRow(surf);

    if (bpr == 0) {
        uint32_t pf = IOSurfaceGetPixelFormat(surf);
        // 2-plane RGB10A8_2P_XR10 ('b3a8' or compressed '&b3a') reporting 0 plane row bytes.
        if ((pf == 0x62336138u || pf == 0x26623361u) && plane < 2 && rootBase) {
            size_t sw = IOSurfaceGetWidth(surf), sh = IOSurfaceGetHeight(surf);
            size_t row0 = (sw * 4 + 63) & ~(size_t)63;
            size_t row1 = (sw + 63) & ~(size_t)63;
            if (sw && sh && row0 * sh + row1 * sh <= allocSz) {
                base = (uint8_t *)rootBase + (plane == 0 ? 0 : row0 * sh);
                bpr = (plane == 0) ? row0 : row1;
            }
        }
        if (bpr == 0) {
            if (!base) base = rootBase;
            bpr = IOSurfaceGetBytesPerRow(surf);
        }
        if (bpr == 0) {
            bpr = ((size_t)width * xcmPixelFormatBpp(fmt) + 63) & ~(size_t)63;
        }
    }
    if (!base || !rootBase || !allocSz) return false;
    const size_t bytesPerPixel = xcmPixelFormatBpp(fmt);
    if (width > SIZE_MAX / bytesPerPixel) return false;
    const size_t minBpr = width * bytesPerPixel;
    const uintptr_t root = reinterpret_cast<uintptr_t>(rootBase), address = reinterpret_cast<uintptr_t>(base);
    if (address < root || address - root >= allocSz) return false;
    const size_t available = allocSz - (address - root);
    if (minBpr > available) return false;
    const size_t rowsBeforeLast = height - 1;
    const size_t maxBpr = rowsBeforeLast ? (available - minBpr) / rowsBeforeLast : SIZE_MAX;
    if (bpr < minBpr || bpr > maxBpr) {
        const bool losslessMetadata = (IOSurfaceGetPixelFormat(surf) >> 24) == '&';
        if (!losslessMetadata || minBpr > maxBpr) return false;
        bpr = minBpr;
    }
    *outBase = base;
    *outBpr = bpr;
    return true;
}

static constexpr OSType kXcmPlainBGRAIOSurface = 0x42475241u; // 'BGRA'
static constexpr OSType kXcmX420IOSurface = 0x78343230u; // 'x420'
static constexpr OSType kXcmScanoutBGRAIOSurface = 0x26424741u; // '&BGA'

static bool xcmIsWindowServerScanoutPlane(IOSurfaceRef surface) {
    static const bool isWindowServer = strcmp(getprogname(), "WindowServer") == 0;
    return isWindowServer && IOSurfaceGetPixelFormat(surface) == kXcmScanoutBGRAIOSurface &&
        IOSurfaceGetPlaneCount(surface) == 1;
}

static bool xcmCanUseSeededBGRA(IOSurfaceRef surface) {
    return surface && ((IOSurfaceGetPixelFormat(surface) == kXcmPlainBGRAIOSurface &&
                        IOSurfaceGetPlaneCount(surface) == 0) ||
                       xcmIsWindowServerScanoutPlane(surface));
}

struct XcmSeededBGRALayout {
    uint8_t *base;
    size_t length;
    size_t pitch;
};

// Wrap a whole linear image. WindowServer advertises the scanout as lossless,
// but its CPU-visible single plane contains uncompressed BGRA rows.
static XcmSeededBGRALayout xcmSeededBGRALayout(IOSurfaceRef surface, size_t width, size_t height) {
    if (!xcmCanUseSeededBGRA(surface) || !width || !height || width > SIZE_MAX / 4 ||
        IOSurfaceGetWidth(surface) != width || IOSurfaceGetHeight(surface) != height) {
        return {};
    }
    const bool plane = xcmIsWindowServerScanoutPlane(surface);
    if (plane && (IOSurfaceGetWidthOfPlane(surface, 0) != width ||
                  IOSurfaceGetHeightOfPlane(surface, 0) != height ||
                  IOSurfaceGetBytesPerElementOfPlane(surface, 0) != 4)) {
        return {};
    }
    const size_t pitch = plane ? IOSurfaceGetBytesPerRowOfPlane(surface, 0) : IOSurfaceGetBytesPerRow(surface);
    const size_t allocation = IOSurfaceGetAllocSize(surface);
    auto *root = static_cast<uint8_t *>(IOSurfaceGetBaseAddress(surface));
    auto *base = plane ? static_cast<uint8_t *>(IOSurfaceGetBaseAddressOfPlane(surface, 0)) : root;
    const auto rootAddress = reinterpret_cast<uintptr_t>(root);
    const auto baseAddress = reinterpret_cast<uintptr_t>(base);
    if (!root || !base || baseAddress < rootAddress || baseAddress - rootAddress >= allocation ||
        pitch < width * 4) {
        return {};
    }
    const size_t available = allocation - (baseAddress - rootAddress);
    if (height > available / pitch) return {};
    const size_t length = plane ? pitch * height : allocation;
    if (length > PTRDIFF_MAX || baseAddress > UINTPTR_MAX - (length - 1)) {
        return {};
    }
    return {base, length, pitch};
}

static uint64_t xcmCompositionEpoch() {
    static const bool wanted = [] {
        const char *name = getprogname();
        return name && (!strcmp(name, "WindowServer") || !strcmp(name, "Safari") ||
                        !strcmp(name, "Dock") || !strcmp(name, "com.apple.dock.extra"));
    }();
    if (!wanted) return 0;

    static std::atomic<uint64_t> nextPoll{0};
    static std::atomic<uint64_t> epoch{0};
    const auto now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    auto deadline = nextPoll.load(std::memory_order_relaxed);
    if (now >= deadline && nextPoll.compare_exchange_strong(
            deadline, now + 250000000, std::memory_order_relaxed)) {
        static std::mutex refreshLock;
        static ino_t previousInode = 0;
        static struct timespec previousModified{};
        const std::lock_guard<std::mutex> refresh(refreshLock);
        struct stat marker{};
        const bool armed = stat("/private/var/tmp/yudi-composition-witness.trace", &marker) == 0 &&
                           S_ISREG(marker.st_mode);
        const auto previous = epoch.load(std::memory_order_relaxed);
        const auto modified = marker.st_mtimespec;
        if (armed && (!previous || marker.st_ino != previousInode ||
                      modified.tv_sec != previousModified.tv_sec ||
                      modified.tv_nsec != previousModified.tv_nsec)) {
            previousInode = marker.st_ino;
            previousModified = modified;
            const auto active = now ? now : 1;
            epoch.store(active, std::memory_order_release);
            os_log(OS_LOG_DEFAULT, "YUDI_COMP_READY epoch=%llu output_pass_cap=40 "
                   "intermediate_pass_cap=56 surface_read_cap=128 surface_write_cap=128",
                   (unsigned long long)active);
        } else if (!armed && previous) {
            epoch.store(0, std::memory_order_release);
        }
    }
    return epoch.load(std::memory_order_acquire);
}

using XcmWitnessInt = unsigned long long;

static uint64_t xcmCompositionID(std::atomic<uint64_t> &value) {
    static std::atomic<uint64_t> serial{0};
    return yudi::composition::object_id(value, serial);
}

struct XcmWitnessSurface {
    yudi::composition::SurfacePixels pixels;
    uint64_t epoch = 0, sampled = 0;
    uint32_t sid = 0, seed = 0, format = 0;
    size_t width = 0, height = 0, pitch = 0, plane = 0;
};

static XcmWitnessSurface xcmCompositionLockedSurface(IOSurfaceRef surface, bool write,
    const uint8_t *base = nullptr, size_t pitch = 0, size_t width = 0, size_t height = 0,
    size_t plane = 0) {
    const auto epoch = xcmCompositionEpoch();
    if (!epoch || !surface || !xcmCanUseSeededBGRA(surface)) return {};
    static yudi::composition::Budget readers, writers;
    if (!(write ? writers : readers).take(epoch, 128)) return {};

    if (!base) {
        width = IOSurfaceGetWidth(surface);
        height = IOSurfaceGetHeight(surface);
        const auto layout = xcmSeededBGRALayout(surface, width, height);
        base = layout.base;
        pitch = layout.pitch;
    }
    const auto root = reinterpret_cast<uintptr_t>(IOSurfaceGetBaseAddress(surface));
    const auto start = reinterpret_cast<uintptr_t>(base);
    const auto size = IOSurfaceGetAllocSize(surface);
    if (!root || start < root || start - root >= size) return {};
    const auto pixels = yudi::composition::sample(base, width, height, pitch, size - (start - root));
    if (!pixels.valid) return {};
    return {pixels, epoch, mach_absolute_time(), IOSurfaceGetID(surface), IOSurfaceGetSeed(surface),
            IOSurfaceGetPixelFormat(surface), width, height, pitch, plane};
}

static void xcmCompositionReportSurface(const XcmWitnessSurface &sample, const char *operation,
                                        uint32_t endSeed, bool ok) {
    if (!sample.epoch) return;
    const auto &p = sample.pixels;
    os_log(OS_LOG_DEFAULT,
        "YUDI_COMP_SURFACE epoch=%llu op=%{public}s sid=%u plane=%lu fmt=%#x seed=%u/%u "
        "w=%lu h=%lu pitch=%lu t=%llu ok=%d fp_bgra=%08x a0=%u a255=%u "
        "row42=%08x,%08x,%08x,%08x,%08x,%08x,%08x",
        XcmWitnessInt(sample.epoch), operation, sample.sid, sample.plane, sample.format,
        sample.seed, endSeed, sample.width, sample.height, sample.pitch, XcmWitnessInt(sample.sampled),
        ok, p.hash, p.transparent, p.opaque, p.marked[0], p.marked[1], p.marked[2], p.marked[3],
        p.marked[4], p.marked[5], p.marked[6]);
}


static IOSurfaceLockOptions xcmSeededAccessOptions(bool write) {
    return write ? static_cast<IOSurfaceLockOptions>(0) : kIOSurfaceLockReadOnly;
}

#if defined(YUDI_TRACE_SCANOUT_REOPEN)
// Diagnostic build only. Tokens contain no addresses or retained objects.
// A slot collision can drop a sample, never pair two surfaces.
static std::atomic<uint64_t> gXcmScanoutSamples[8]{};

static uint64_t xcmScanoutSampleKey(uint32_t sid, uint32_t seed) {
    return (uint64_t(sid) << 32) | seed;
}

static void xcmNoteScanoutWrite(uint32_t sid, uint32_t seed) {
    if (sid && yudi_scanout_sample_seed(seed))
        gXcmScanoutSamples[sid % 8].store(xcmScanoutSampleKey(sid, seed), std::memory_order_release);
}

static void xcmSampleScanoutReopen(IOSurfaceRef surface) {
    if (!xcmIsWindowServerScanoutPlane(surface)) return;
    const uint32_t seed = IOSurfaceGetSeed(surface);
    if (!yudi_scanout_sample_seed(seed)) return;
    const uint32_t sid = IOSurfaceGetID(surface);
    if (!sid) return;
    auto key = xcmScanoutSampleKey(sid, seed);
    auto &slot = gXcmScanoutSamples[sid % 8];
    if (slot.load(std::memory_order_acquire) != key) return;
    const size_t w = IOSurfaceGetWidth(surface), h = IOSurfaceGetHeight(surface);
    const auto layout = xcmSeededBGRALayout(surface, w, h);
    if (!layout.base || !slot.compare_exchange_strong(key, 0, std::memory_order_acq_rel)) return;
    const uint64_t start = mach_absolute_time();
    const auto fp = yudi_scanout_fp(layout.base, w, h, layout.pitch);
    const uint32_t after = IOSurfaceGetSeed(surface);
    os_log(OS_LOG_DEFAULT,
           "YUDI_COMP_SCANOUT_REOPEN sid=%u seed=%u/%u t=%llu/%llu fp=%08x w=%lu h=%lu pitch=%lu",
           sid, seed, after, (unsigned long long)start, (unsigned long long)mach_absolute_time(),
           fp.hash, (unsigned long)w, (unsigned long)h, (unsigned long)layout.pitch);
}
#endif

static bool xcmBeginSeededIOSurfaceAccess(void *context, bool write) {
    const auto surface = static_cast<IOSurfaceRef>(context);
    const auto status = IOSurfaceLock(surface, xcmSeededAccessOptions(write), nullptr);
    if (!write && status == kIOReturnSuccess) {
#if defined(YUDI_TRACE_SCANOUT_REOPEN)
        xcmSampleScanoutReopen(surface);
#endif
        const auto witness = xcmCompositionLockedSurface(surface, false);
        xcmCompositionReportSurface(witness, "seeded-read", witness.seed, true);
    }
    return status == kIOReturnSuccess;
}

static bool xcmEndSeededIOSurfaceAccess(void *context, bool write) {
    auto surface = static_cast<IOSurfaceRef>(context);
    const auto witness = write ? xcmCompositionLockedSurface(surface, true) : XcmWitnessSurface{};
    if (!write || !xcmIsWindowServerScanoutPlane(surface)) {
        uint32_t witnessSeed = 0;
        const auto status = IOSurfaceUnlock(surface, xcmSeededAccessOptions(write),
                                             witness.epoch ? &witnessSeed : nullptr);
        xcmCompositionReportSurface(witness, "seeded-write", witnessSeed, status == kIOReturnSuccess);
        return status == kIOReturnSuccess;
    }

    // Capture the producer's bytes before publishing the seed at unlock.
    // Use the locked seed directly. Also cover its successor if this
    // surface reports the increment only once the write is unlocked.
    const uint32_t lockedSeed = IOSurfaceGetSeed(surface);
    const bool sample = yudi_scanout_sample_seed(lockedSeed) ||
                        yudi_scanout_sample_seed(lockedSeed + uint32_t{1});
    const size_t width = sample ? IOSurfaceGetWidth(surface) : 0;
    const size_t height = sample ? IOSurfaceGetHeight(surface) : 0;
    const auto layout = sample ? xcmSeededBGRALayout(surface, width, height) : XcmSeededBGRALayout{};
    const uint64_t sampleTime = layout.base ? mach_absolute_time() : 0;
    const auto fingerprint = layout.base ? yudi_scanout_fp(layout.base, width, height, layout.pitch)
                                         : YudiScanoutFingerprint{};

    uint32_t seed = 0;
    const auto status = IOSurfaceUnlock(surface, xcmSeededAccessOptions(true), &seed);
#if defined(YUDI_TRACE_SCANOUT_REOPEN)
    if (sampleTime && status == kIOReturnSuccess)
        xcmNoteScanoutWrite(IOSurfaceGetID(surface), seed);
#endif
    xcmCompositionReportSurface(witness, "seeded-scanout-write", seed, status == kIOReturnSuccess);
    if (sampleTime) {
        const auto published = mach_absolute_time();
        os_log(OS_LOG_DEFAULT,
               "YUDI_SCANOUT_WRITE sid=%u seed=%u t=%llu/%llu fp=%08x lit=%u w=%lu h=%lu pitch=%lu ok=%d",
               IOSurfaceGetID(surface), seed, (unsigned long long)sampleTime,
               (unsigned long long)published, fingerprint.hash, fingerprint.lit,
               (unsigned long)width, (unsigned long)height, (unsigned long)layout.pitch,
               status == kIOReturnSuccess);
    }
    static std::atomic<unsigned> logged{0};
    if (logged.load(std::memory_order_relaxed) < 72 && logged.fetch_add(1, std::memory_order_relaxed) < 72) {
        os_log(OS_LOG_DEFAULT, "YUDI_DISPLAY_PLANE_WRITE sid=%u seed=%u t=%llu status=%#x",
               IOSurfaceGetID(surface), seed, (unsigned long long)mach_absolute_time(), status);
    }
    return status == kIOReturnSuccess;
}

static void xcmReleaseSeededIOSurface(void *context) {
    CFRelease(static_cast<IOSurfaceRef>(context));
}

static bool xcmSeededCPURegion(MTLRegion region, size_t width, size_t height,
                               const void *bytes, size_t pitch, size_t imageStride) {
    if (!bytes || region.origin.z != 0 || region.size.depth != 1 ||
        !region.size.width || !region.size.height || region.size.width > SIZE_MAX / 4 ||
        region.origin.x >= width || region.origin.y >= height ||
        region.size.width > width - region.origin.x || region.size.height > height - region.origin.y) {
        return false;
    }
    const size_t rowBytes = region.size.width * 4;
    if (pitch < rowBytes || region.size.height - 1 > (SIZE_MAX - rowBytes) / pitch)
        return false;
    const size_t reach = (region.size.height - 1) * pitch + rowBytes;
    return (!imageStride || imageStride >= reach) &&
        reinterpret_cast<uintptr_t>(bytes) <= UINTPTR_MAX - (reach - 1);
}

template <typename Copy>
static void xcmCopySeededYCbCr(IOSurfaceRef surface, uint64_t generation, bool write, Copy copy) {
    xcmFlushIOSurfaceWriter(surface);
    if (!xcmIOSurfaceSameGeneration(generation, xcmIOSurfaceRecoveryGeneration()) ||
        !xcmBeginSeededIOSurfaceAccess(surface, write)) return;
    if (xcmIOSurfaceSameGeneration(generation, xcmIOSurfaceRecoveryGeneration())) copy();
    xcmEndSeededIOSurfaceAccess(surface, write);
}

static void xcmSeededIOSurfaceReplace(IOSurfaceRef surface, MTLRegion region, size_t width, size_t height,
                                     const void *bytes, size_t bytesPerRow, size_t bytesPerImage) {
    if (!xcmSeededCPURegion(region, width, height, bytes, bytesPerRow, bytesPerImage)) return;
    // The caller's input can alias the IOSurface through another mapping.
    const auto patch = xcmSnapshotBGRAPatch(bytes, bytesPerRow, bytesPerImage,
                                           region.size.width, region.size.height);
    if (!patch.bytes || !xcmBeginSeededIOSurfaceAccess(surface, true)) return;
    const auto layout = xcmSeededBGRALayout(surface, width, height);
    if (layout.base) {
        auto *destination = layout.base + region.origin.y * layout.pitch + region.origin.x * 4;
        for (size_t row = 0; row < patch.rows; ++row)
            memcpy(destination + row * layout.pitch, patch.bytes.get() + row * patch.rowBytes, patch.rowBytes);
    }
    xcmEndSeededIOSurfaceAccess(surface, true);
}

static void xcmSeededIOSurfaceRead(IOSurfaceRef surface, MTLRegion region, size_t width, size_t height,
                                  void *bytes, size_t bytesPerRow, size_t bytesPerImage) {
    if (!xcmSeededCPURegion(region, width, height, bytes, bytesPerRow, bytesPerImage) ||
        !xcmBeginSeededIOSurfaceAccess(surface, false)) return;
    const auto layout = xcmSeededBGRALayout(surface, width, height);
    XcmBGRAPatch snapshot;
    if (layout.base) {
        const auto *source = layout.base + region.origin.y * layout.pitch + region.origin.x * 4;
        snapshot = xcmSnapshotBGRAPatch(source, layout.pitch, 0, region.size.width, region.size.height);
    }
    if (!xcmEndSeededIOSurfaceAccess(surface, false) || !snapshot.bytes) return;
    auto *destination = static_cast<uint8_t *>(bytes);
    for (size_t row = 0; row < snapshot.rows; ++row)
        memcpy(destination + row * bytesPerRow, snapshot.bytes.get() + row * snapshot.rowBytes,
               snapshot.rowBytes);
}

- (BOOL)hasPartialIOSurfaceBlitAtOrigin:(MTLOrigin)origin size:(MTLSize)size {
    return !_seededIOSurfaceBacking && !_isIOSurfaceTextureView && !_iosurfaceIsYCbCrBacking &&
        _textureType == MTLTextureType2D && _sampleCount == 1 && origin.z == 0 && size.depth == 1 &&
        xcmIsPartialTexture2DRegion(_width, _height, origin.x, origin.y, size.width, size.height);
}
- (void)setIOSurfaceYCbCrBackingGeneration:(uint64_t)generation {
    _iosurfaceIsYCbCrBacking = YES;
    _iosurfaceBackingGeneration = generation;
}
- (BOOL)isIOSurfaceFreshAtSeed:(uint32_t)seed generation:(uint64_t)generation {
    return _iosurfaceSyncedIn && _iosurfaceSeed == seed &&
           xcmIOSurfaceSameGeneration(_iosurfaceMirrorGeneration, generation);
}
- (BOOL)recordIOSurfaceFreshnessAtSeed:(uint32_t)seed generation:(uint64_t)generation {
    const bool backingMatches = !_iosurfaceIsYCbCrBacking ||
        xcmIOSurfaceSameGeneration(_iosurfaceBackingGeneration, generation);
    _iosurfaceSyncedIn = backingMatches &&
        xcmIOSurfaceSameGeneration(generation, xcmIOSurfaceRecoveryGeneration());
    if (_iosurfaceSyncedIn) {
        _iosurfaceSeed = seed;
        _iosurfaceMirrorGeneration = generation;
    }
    return _iosurfaceSyncedIn;
}
- (BOOL)usesOrdinaryBGRAMirror {
    return _iosurface && !_seededIOSurfaceBacking && !_iosurfaceIsYCbCrBacking &&
        (_pixelFormat == MTLPixelFormatBGRA8Unorm || _pixelFormat == MTLPixelFormatBGRA8Unorm_sRGB) &&
        IOSurfaceGetPixelFormat(_iosurface) == kXcmPlainBGRAIOSurface &&
        IOSurfaceGetPlaneCount(_iosurface) == 0;
}
#ifdef XR_RING
// Caller holds the IOSurface lock. The GPU uses the DMA16 mapping directly.
// Never put a whole surface in the command stream or copy row/tail padding.
- (BOOL)copyRingRows:(void *)base pitch:(size_t)pitch publish:(BOOL)publish {
    if (!_ringBacking || !_ringBacking->_handle || !base || !_width || !_height ||
        _width > SIZE_MAX / 4 || pitch != _bufferBytesPerRow || pitch < _width * 4 ||
        _height > xm2v_buffer_length(_ringBacking->_handle) / pitch) return NO;
    auto *mapped = static_cast<uint8_t *>(xm2v_buffer_contents(_ringBacking->_handle));
    if (!mapped) return NO;
    auto *surface = static_cast<uint8_t *>(base);
    uint8_t *dst = publish ? surface : mapped;
    const uint8_t *src = publish ? mapped : surface;
    if (pitch == _width * 4) {
        memcpy(dst, src, pitch * _height);
    } else {
        for (size_t y = 0; y < _height; ++y)
            memcpy(dst + y * pitch, src + y * pitch, _width * 4);
    }
    if (!publish) xm2v_buffer_did_modify_range(_ringBacking->_handle, 0, pitch * _height);
    return YES;
}
#endif
- (BOOL)syncFromIOSurfaceIfNeeded {
    if (!_iosurface || (_seededIOSurfaceBacking && !_iosurfaceIsYCbCrBacking)) return YES;
    if (!_handle) return NO;
    // A plane imported through the legacy path can still publish to the same surface.
    xcmFlushIOSurfaceWriter(_iosurface);
    if (_seededIOSurfaceBacking) return YES;
    @synchronized(self) {
        if (!_iosurface || !_handle) return NO;
        const uint64_t generation = xcmIOSurfaceRecoveryGeneration();
        uint32_t seed = IOSurfaceGetSeed(_iosurface);
        if ([self isIOSurfaceFreshAtSeed:seed generation:generation]) return YES;
        _iosurfaceSyncedIn = NO;
        // An old pooled video buffer can still return its former CPU mapping after a loss.
        // Writing that mapping cannot make a recovered texture current.
        if (_iosurfaceIsYCbCrBacking &&
            !xcmIOSurfaceSameGeneration(_iosurfaceBackingGeneration, generation)) return NO;
        if (IOSurfaceLock(_iosurface, kIOSurfaceLockReadOnly, &seed) == kIOReturnSuccess) {
            bool loaded = false;
            XcmWitnessSurface witness;
            std::unique_ptr<XcmWallpaperUpload> wallpaper;
            std::unique_ptr<XcmTerminalProbe> terminal;
            if (_iosurfaceIsYCbCrBacking) {
                if (_buffer && _buffer->_handle) {
                    // Texture views retain the same whole-surface backing.
                    @synchronized(_buffer) {
                        const void *src = IOSurfaceGetBaseAddress(_iosurface);
                        const size_t allocSz = IOSurfaceGetAllocSize(_iosurface);
                        void *dst = xm2v_buffer_contents(_buffer->_handle);
                        if (src && dst && allocSz && allocSz <= _buffer->_length) {
                            memcpy(dst, src, allocSz);
                            loaded = true;
                        }
                    }
                }
            } else {
                void *base = nullptr;
                size_t bpr = 0;
                if (xcmIOSurfacePlaneLayout(_iosurface, _iosurfacePlane, _width, _height, _pixelFormat, &base, &bpr)) {
                    const auto region = MTLRegionMake2D(0, 0, _width, _height);
                    wallpaper = xcmStartWallpaperUpload(self, region, 0, 0, base, bpr, 0, "iosurface", &seed);
                    terminal = xcmStartTerminalProbe(self, region, 0, 0, base, bpr, 0, "iosurface", false, &seed);
#ifdef XR_RING
                    if (_ringBacking)
                        loaded = [self copyRingRows:base pitch:bpr publish:NO];
                    else
#endif
                        loaded = xm2v_texture_replace_region(_handle, 0, 0, 0, _width, _height, 1, 0, 0, base, bpr, 0);
                    if (loaded && (_pixelFormat == MTLPixelFormatBGRA8Unorm ||
                                   _pixelFormat == MTLPixelFormatBGRA8Unorm_sRGB))
                        witness = xcmCompositionLockedSurface(_iosurface, false,
                            static_cast<const uint8_t *>(base), bpr, _width, _height, _iosurfacePlane);
                }
            }
            uint32_t unlockSeed = 0;
            const bool unlocked = IOSurfaceUnlock(_iosurface, kIOSurfaceLockReadOnly, &unlockSeed) == kIOReturnSuccess;
            if (loaded && unlocked && seed == unlockSeed)
                [self recordIOSurfaceFreshnessAtSeed:unlockSeed generation:generation];
            xcmCompositionReportSurface(witness, "mirror-read", unlockSeed,
                                        loaded && unlocked && seed == unlockSeed);
            if (wallpaper) xcmFinishWallpaperUpload(self, *wallpaper, loaded);
            if (terminal) xcmFinishTerminalProbe(*terminal, loaded, unlocked ? unlockSeed : seed);
        }
        return _iosurfaceSyncedIn;
    }
}
- (BOOL)prepareIOSurfaceRead {
    return [self syncFromIOSurfaceIfNeeded] || ![self usesOrdinaryBGRAMirror];
}
- (void)syncToIOSurface {
    if (_seededIOSurfaceBacking) return;
    @synchronized(self) {
        if (!_iosurface || !_handle) return;
        const uint64_t generation = xcmIOSurfaceRecoveryGeneration();
        _iosurfaceSyncedIn = NO;
        if (IOSurfaceLock(_iosurface, 0, nullptr) == kIOReturnSuccess) {
            bool written = false;
            XcmWitnessSurface witness;
            std::unique_ptr<XcmTerminalProbe> terminal;
            void *base = nullptr;
            size_t bpr = 0;
            if (xcmIOSurfacePlaneLayout(_iosurface, _iosurfacePlane, _width, _height, _pixelFormat, &base, &bpr)) {
                const auto region = MTLRegionMake2D(0, 0, _width, _height);
                terminal = xcmStartTerminalProbe(self, region, 0, 0, base, bpr, 0, "writeback", true, nullptr);
#ifdef XR_RING
                if (_ringBacking)
                    written = [self copyRingRows:base pitch:bpr publish:YES];
                else
#endif
                    written = xm2v_texture_get_bytes(_handle, base, bpr, 0, 0, 0, 0, _width, _height, 1, 0, 0);
                if (terminal) xcmTerminalCopyAfter(*terminal, base);
                if (written && (_pixelFormat == MTLPixelFormatBGRA8Unorm ||
                                _pixelFormat == MTLPixelFormatBGRA8Unorm_sRGB))
                    witness = xcmCompositionLockedSurface(_iosurface, true,
                        static_cast<const uint8_t *>(base), bpr, _width, _height, _iosurfacePlane);
                if (!written) {
                    static int sSyncFailLogs = 0;
                    if (sSyncFailLogs < 10) {
                        sSyncFailLogs++;
                        os_log_error(OS_LOG_DEFAULT,
                                     "XnuCpuMetal: syncToIOSurface failed (sid=0x%x surfFmt=0x%x fmt=%lu %lux%lu bpr=%zu): %{public}s",
                                     IOSurfaceGetID(_iosurface), IOSurfaceGetPixelFormat(_iosurface),
                                     (unsigned long)_pixelFormat, (unsigned long)_width, (unsigned long)_height,
                                     bpr, xm2v_last_error() ?: "?");
                    }
                }
            }
            uint32_t publishedSeed = 0;
            const bool unlocked = IOSurfaceUnlock(_iosurface, 0, &publishedSeed) == kIOReturnSuccess;
            const bool synced = written && unlocked &&
                [self recordIOSurfaceFreshnessAtSeed:publishedSeed generation:generation];
#ifdef XCM_WINDOW_HANDOFF
            // Views share the backing. Replace any earlier offer at the same
            // point at which the CPU-visible version becomes authoritative.
            if (_ringBacking && !xcmWindowServerProcess()) {
                @synchronized(_ringBacking) {
                    _ringBacking->_windowPublication.reset();
                    if (synced && !_iosurfacePlane && [self usesOrdinaryBGRAMirror] &&
                        xcmIsIdentitySwizzle(_swizzle) && bpr == _bufferBytesPerRow &&
                        bpr && _height && _width && _width <= UINT32_MAX &&
                        bpr <= UINT32_MAX && _height <= UINT32_MAX &&
                        _ringBacking->_length == uint64_t(bpr) * _height) {
                        _ringBacking->_windowPublication.reset(new (std::nothrow)
                            XcmWindowPublication(_iosurface, publishedSeed, generation,
                                                 _pixelFormat, _width, _height, bpr));
                    }
                }
            }
#endif
            xcmCompositionReportSurface(witness, "mirror-write", publishedSeed, synced);
            if (terminal) xcmFinishTerminalProbe(*terminal, synced, unlocked ? publishedSeed : terminal->seed);
        }
    }
}
- (id<MTLDevice>)device { return _device; }
- (MTLTextureType)textureType { return _textureType; }
- (MTLPixelFormat)pixelFormat { return _pixelFormat; }
- (NSUInteger)width { return _width; }
- (NSUInteger)height { return _height; }
- (NSUInteger)depth { return _depth; }
- (NSUInteger)mipmapLevelCount { return _mipLevels; }
- (NSUInteger)sampleCount { return _sampleCount; }
- (NSUInteger)arrayLength { return _arrayLength; }
- (MTLTextureUsage)usage { return _usage; }
- (MTLResourceOptions)resourceOptions { return _options; }
- (MTLStorageMode)storageMode { return (MTLStorageMode)((_options & MTLResourceStorageModeMask) >> MTLResourceStorageModeShift); }
- (MTLCPUCacheMode)cpuCacheMode { return (MTLCPUCacheMode)((_options & MTLResourceCPUCacheModeMask) >> MTLResourceCPUCacheModeShift); }
- (MTLHazardTrackingMode)hazardTrackingMode { return (MTLHazardTrackingMode)((_options & MTLResourceHazardTrackingModeMask) >> MTLResourceHazardTrackingModeShift); }
- (BOOL)isFramebufferOnly { return NO; }
- (BOOL)allowGPUOptimizedContents { return YES; }
- (BOOL)isDrawable { return NO; }
- (NSUInteger)protectionOptions { return 0; }
- (NSUInteger)allocatedSize {
    NSUInteger bpp = xcmPixelFormatBpp(_pixelFormat);
    NSUInteger sz = MAX(1ul, _width) * MAX(1ul, _height) * MAX(1ul, _depth) * MAX(1ul, _arrayLength) * MAX(1ul, _sampleCount) * bpp;
    return (sz + 255ul) & ~255ul;
}
- (id<MTLTexture>)parentTexture { return nil; }
- (id<MTLBuffer>)buffer { return (id<MTLBuffer>)_buffer; }
- (NSUInteger)bufferOffset { return _bufferOffset; }
- (NSUInteger)bufferBytesPerRow { return _bufferBytesPerRow; }
- (IOSurfaceRef)iosurface { return _iosurface; }
- (NSUInteger)iosurfacePlane { return _iosurfacePlane; }
- (MTLPurgeableState)setPurgeableState:(MTLPurgeableState)state {
    MTLPurgeableState prev = _purgeable;
    if (state != MTLPurgeableStateKeepCurrent) _purgeable = state;
    return prev;
}
- (void)replaceRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level slice:(NSUInteger)slice
            withBytes:(const void *)pixelBytes bytesPerRow:(NSUInteger)bytesPerRow bytesPerImage:(NSUInteger)bytesPerImage {
    if (!_handle) return;
    const bool surfaceLevel = _iosurface && level == 0 && slice == 0;
    if (_seededIOSurfaceBacking) {
        if (!surfaceLevel) return;
        if (_iosurfaceIsYCbCrBacking) {
            xcmCopySeededYCbCr(_iosurface, _iosurfaceBackingGeneration, true, [&] {
                xm2v_texture_replace_region(_handle, region.origin.x, region.origin.y, region.origin.z,
                    region.size.width, region.size.height, region.size.depth,
                    level, slice, pixelBytes, bytesPerRow, bytesPerImage);
            });
        } else {
            xcmSeededIOSurfaceReplace(_iosurface, region, _width, _height, pixelBytes, bytesPerRow, bytesPerImage);
        }
        return;
    }
    const bool directPatch = surfaceLevel && !_isIOSurfaceTextureView && !_iosurfaceIsYCbCrBacking &&
        _iosurfacePlane == 0 && _textureType == MTLTextureType2D && _sampleCount == 1 &&
        (_pixelFormat == MTLPixelFormatBGRA8Unorm || _pixelFormat == MTLPixelFormatBGRA8Unorm_sRGB) &&
        IOSurfaceGetPixelFormat(_iosurface) == 0x42475241u &&
        _width == IOSurfaceGetWidth(_iosurface) && _height == IOSurfaceGetHeight(_iosurface) &&
        region.origin.z == 0 && region.size.depth == 1 &&
        xcmIsPartialTexture2DRegion(_width, _height, region.origin.x, region.origin.y,
                               region.size.width, region.size.height);
    auto replace = [&] {
        const uint64_t generation = directPatch ? xcmIOSurfaceRecoveryGeneration()
                                                : XcmInvalidIOSurfaceGeneration;
        auto wallpaper = xcmStartWallpaperUpload(self, region, level, slice, pixelBytes,
                                                 bytesPerRow, bytesPerImage, "replace", nullptr);
        auto terminal = xcmStartTerminalProbe(self, region, level, slice, pixelBytes,
                                              bytesPerRow, bytesPerImage, "replace", false, nullptr);
        // Use the same immutable bytes for the two destinations, including when caller
        // storage aliases the IOSurface through another virtual-address mapping.
        const auto patch = directPatch ? xcmSnapshotBGRAPatch(pixelBytes, bytesPerRow, bytesPerImage,
                                                            region.size.width, region.size.height)
                                       : XcmBGRAPatch{};
        const bool uploaded = (!directPatch || patch.bytes) && xm2v_texture_replace_region(_handle,
            region.origin.x, region.origin.y, region.origin.z,
            region.size.width, region.size.height, region.size.depth,
            level, slice, directPatch ? patch.bytes.get() : pixelBytes,
            directPatch ? patch.rowBytes : bytesPerRow, directPatch ? 0 : bytesPerImage);
        if (wallpaper) xcmFinishWallpaperUpload(self, *wallpaper, uploaded);
        if (terminal) xcmFinishTerminalProbe(*terminal, uploaded, terminal->seed);
        if (!uploaded) {
            if (surfaceLevel) {
                @synchronized(self) { _iosurfaceSyncedIn = NO; }
            }
            return;
        }
        if (!surfaceLevel) return;
        if (!directPatch) {
            [self syncToIOSurface];
            return;
        }

        const bool wasSynced = _iosurfaceSyncedIn &&
            xcmIOSurfaceSameGeneration(_iosurfaceMirrorGeneration, generation);
        _iosurfaceSyncedIn = NO;
        uint32_t lockedSeed = 0;
        if (IOSurfaceLock(_iosurface, 0, &lockedSeed) != kIOReturnSuccess) return;
        void *base = nullptr;
        size_t bpr = 0;
        const bool copied = xcmIOSurfacePlaneLayout(_iosurface, _iosurfacePlane,
                                                   _width, _height, _pixelFormat, &base, &bpr) &&
            xcmCopyBGRAPatch(patch, base, bpr, _width, _height, region.origin.x, region.origin.y);
        uint32_t publishedSeed = 0;
        const bool unlocked = IOSurfaceUnlock(_iosurface, 0, &publishedSeed) == kIOReturnSuccess;
        if (wasSynced && lockedSeed == _iosurfaceSeed && copied && unlocked &&
            publishedSeed == static_cast<uint32_t>(lockedSeed + 1u)) {
            [self recordIOSurfaceFreshnessAtSeed:publishedSeed generation:generation];
        }
    };
    if (directPatch) {
        @synchronized(self) { replace(); }
    } else {
        replace();
    }
}
- (void)replaceRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level
            withBytes:(const void *)pixelBytes bytesPerRow:(NSUInteger)bytesPerRow {
    [self replaceRegion:region mipmapLevel:level slice:0 withBytes:pixelBytes bytesPerRow:bytesPerRow bytesPerImage:0];
}
- (void)getBytes:(void *)pixelBytes bytesPerRow:(NSUInteger)bytesPerRow bytesPerImage:(NSUInteger)bytesPerImage
      fromRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level slice:(NSUInteger)slice {
    if (_seededIOSurfaceBacking) {
        if (!_handle || level != 0 || slice != 0) return;
        if (_iosurfaceIsYCbCrBacking) {
            xcmCopySeededYCbCr(_iosurface, _iosurfaceBackingGeneration, false, [&] {
                xm2v_texture_get_bytes(_handle, pixelBytes, bytesPerRow, bytesPerImage,
                    region.origin.x, region.origin.y, region.origin.z,
                    region.size.width, region.size.height, region.size.depth, level, slice);
            });
        } else {
            xcmSeededIOSurfaceRead(_iosurface, region, _width, _height, pixelBytes, bytesPerRow, bytesPerImage);
        }
        return;
    }
    if (_handle) {
        if (_iosurface && level == 0 && slice == 0 && ![self prepareIOSurfaceRead]) return;
        xm2v_texture_get_bytes(_handle, pixelBytes, bytesPerRow, bytesPerImage,
            region.origin.x, region.origin.y, region.origin.z,
            region.size.width, region.size.height, region.size.depth,
            level, slice);
    }
}
- (void)getBytes:(void *)pixelBytes bytesPerRow:(NSUInteger)bytesPerRow
      fromRegion:(MTLRegion)region mipmapLevel:(NSUInteger)level {
    [self getBytes:pixelBytes bytesPerRow:bytesPerRow bytesPerImage:0 fromRegion:region mipmapLevel:level slice:0];
}
- (id<MTLTexture>)xcmNewTextureViewWithPixelFormat:(MTLPixelFormat)pixelFormat
                                      textureType:(MTLTextureType)textureType
                                           levels:(NSRange)levelRange
                                           slices:(NSRange)sliceRange
                                 effectiveSwizzle:(const MTLTextureSwizzleChannels *)effectiveSwizzle {
    if (!_handle) return nil;
    const uint64_t generation = _iosurface ? xcmIOSurfaceRecoveryGeneration()
                                          : XcmInvalidIOSurfaceGeneration;
    Xm2vTexture *vh = effectiveSwizzle
        ? xm2v_texture_new_view_with_swizzle(_handle, pixelFormat, textureType,
              levelRange.location, levelRange.length, sliceRange.location, sliceRange.length,
              effectiveSwizzle->red, effectiveSwizzle->green,
              effectiveSwizzle->blue, effectiveSwizzle->alpha)
        : xm2v_texture_new_view(_handle, pixelFormat, textureType,
              levelRange.location, levelRange.length, sliceRange.location, sliceRange.length);
    if (effectiveSwizzle && !xcmIsIdentitySwizzle(*effectiveSwizzle) &&
        strcmp(getprogname(), "WindowServer") == 0) {
        static std::atomic<unsigned> logged{0};
        if (logged.fetch_add(1, std::memory_order_relaxed) < 8) {
            os_log(OS_LOG_DEFAULT, "YUDI_TEXTURE_SWIZZLE format=%lu source=%lux%lu rgba=%u,%u,%u,%u created=%d",
                   (unsigned long)pixelFormat, (unsigned long)_width, (unsigned long)_height,
                   (unsigned)effectiveSwizzle->red, (unsigned)effectiveSwizzle->green,
                   (unsigned)effectiveSwizzle->blue, (unsigned)effectiveSwizzle->alpha, vh != nullptr);
        }
    }
    if (!vh) return nil;
    MTLTextureDescriptor *desc = [[MTLTextureDescriptor alloc] init];
    desc.textureType = textureType;
    desc.pixelFormat = pixelFormat;
    desc.width = MAX(1ul, _width >> levelRange.location);
    desc.height = MAX(1ul, _height >> levelRange.location);
    desc.depth = MAX(1ul, _depth >> levelRange.location);
    desc.mipmapLevelCount = levelRange.length;
    desc.sampleCount = _sampleCount;
    desc.arrayLength = sliceRange.length;
    desc.usage = _usage;
    desc.resourceOptions = _options;
    XcmTexture *view = [[XcmTexture alloc] initWithHandle:vh device:_device descriptor:desc];
    if (view) {
        view->_isIOSurfaceTextureView = YES;
        view->_swizzle = effectiveSwizzle ? *effectiveSwizzle : _swizzle;
    }
    if (view && _iosurface && levelRange.location == 0 && sliceRange.location == 0) {
        CFRetain(_iosurface);
        view->_iosurface = _iosurface;
        view->_iosurfacePlane = _iosurfacePlane;
        view->_seededIOSurfaceBacking = _seededIOSurfaceBacking;
#ifdef XR_RING
        view->_ringBacking = _ringBacking;
        if (_ringBacking) view->_bufferBytesPerRow = _bufferBytesPerRow;
#endif
        if (_iosurfaceIsYCbCrBacking)
            [view setIOSurfaceYCbCrBackingGeneration:_iosurfaceBackingGeneration];
        if (!_seededIOSurfaceBacking) {
            @synchronized(self) {
                const uint32_t seed = IOSurfaceGetSeed(_iosurface);
                if ([self isIOSurfaceFreshAtSeed:seed generation:generation])
                    [view recordIOSurfaceFreshnessAtSeed:seed generation:generation];
            }
        }
    }
    if (view && _buffer && levelRange.location == 0 && sliceRange.location == 0) {
        view->_buffer = _buffer;
        view->_bufferOffset = _bufferOffset;
        view->_bufferBytesPerRow = _bufferBytesPerRow;
    }
    return (id<MTLTexture>)view;
}
- (id<MTLTexture>)newTextureViewWithPixelFormat:(MTLPixelFormat)pixelFormat
                                    textureType:(MTLTextureType)textureType
                                         levels:(NSRange)levelRange
                                         slices:(NSRange)sliceRange {
    return [self xcmNewTextureViewWithPixelFormat:pixelFormat textureType:textureType
                                         levels:levelRange slices:sliceRange effectiveSwizzle:nullptr];
}
- (id<MTLTexture>)newTextureViewWithPixelFormat:(MTLPixelFormat)pixelFormat {
    return [self newTextureViewWithPixelFormat:pixelFormat textureType:_textureType
                                        levels:NSMakeRange(0, _mipLevels)
                                        slices:NSMakeRange(0, _arrayLength)];
}
- (id<MTLTexture>)newTextureViewWithPixelFormat:(MTLPixelFormat)pixelFormat
                                    textureType:(MTLTextureType)textureType
                                         levels:(NSRange)levelRange
                                         slices:(NSRange)sliceRange
                                        swizzle:(MTLTextureSwizzleChannels)swizzle {
    const MTLTextureSwizzleChannels effective{
        xcmParentSwizzleChannel(_swizzle, swizzle.red),
        xcmParentSwizzleChannel(_swizzle, swizzle.green),
        xcmParentSwizzleChannel(_swizzle, swizzle.blue),
        xcmParentSwizzleChannel(_swizzle, swizzle.alpha),
    };
    return [self xcmNewTextureViewWithPixelFormat:pixelFormat textureType:textureType
                                         levels:levelRange slices:sliceRange effectiveSwizzle:&effective];
}
- (id<MTLHeap>)heap { return nil; }
- (NSUInteger)heapOffset { return 0; }
- (BOOL)isAliasable { return NO; }
- (MTLTextureSwizzleChannels)swizzle {
    return _swizzle;
}
- (MTLResourceID)gpuResourceID {
    MTLResourceID rid = { _handle ? xm2v_texture_gpu_resource_id(_handle) : 0 };
    return rid;
}
@end

static void xcmFillTextureDesc(MTLTextureDescriptor *desc, Xm2vTextureDesc &td) {
    td = {};
    td.texture_type = (uint64_t)desc.textureType;
    td.pixel_format = (uint64_t)desc.pixelFormat;
    td.width = desc.width;
    td.height = desc.height;
    td.depth = desc.depth;
    td.mipmap_level_count = desc.mipmapLevelCount;
    td.sample_count = desc.sampleCount;
    td.array_length = desc.arrayLength;
    td.resource_options = (uint64_t)desc.resourceOptions;
    td.usage = (uint64_t)desc.usage;
}

static Xm2vDevice *gXm2vDevice = nullptr;
#ifdef XCM_WINDOW_HANDOFF
static bool xcmWindowReadUsage(uint64_t usage) {
    return (usage & ~uint64_t(MTLTextureUsagePixelFormatView)) == MTLTextureUsageShaderRead;
}

// Offers that arrive after the root texture was created can still be used
// by a fragment read. They never replace a live texture's backing.
static XcmTexture *xcmWindowFragment(XcmTexture *source) {
    if (!source->_ringBacking || !source->_iosurface || !xcmWindowServerProcess() ||
        source->_iosurfacePlane || source->_textureType != MTLTextureType2D ||
        source->_mipLevels != 1 || source->_arrayLength != 1 || source->_sampleCount != 1 ||
        !xcmWindowReadUsage(source->_usage) ||
        ![source usesOrdinaryBGRAMirror] || !xcmIsIdentitySwizzle([source swizzle])) return nil;
    auto surface = source->_iosurface;
    xcmFlushIOSurfaceWriter(surface);
    @synchronized(source) {
        const auto generation = xcmIOSurfaceRecoveryGeneration();
        const auto seed = IOSurfaceGetSeed(surface);
        // Reuse a still-retained immutable sample, but never retain a stale
        // mapping on a persistent source texture or overwrite its A6 state.
        auto previous = source->_windowSample;
        if (previous && [previous isIOSurfaceFreshAtSeed:seed generation:generation]) return previous;
        // Already flushed the writer. The caller retains the original texture.
        if ([source isIOSurfaceFreshAtSeed:seed generation:generation]) return source;
        XcmWindowRecord record{};
        Xm2vBuffer *raw = xcmConsumeWindow(gXm2vDevice, surface, source->_pixelFormat,
                                          source->_width, source->_height,
                                          source->_bufferBytesPerRow, record);
        if (!raw) return nil;
        auto *backing = [[XcmBuffer alloc] initWithHandle:raw device:source->_device
                                                   options:MTLResourceStorageModeShared];
        if (!backing) { xm2v_buffer_release(raw); return nil; }
        auto *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:source->_pixelFormat
                                   width:record.width height:record.height mipmapped:NO];
        if (!desc) return nil;
        desc.storageMode = MTLStorageModeShared;
        desc.usage = MTLTextureUsageShaderRead;
        Xm2vTextureDesc native{};
        xcmFillTextureDesc(desc, native);
        auto *plane = xm2v_buffer_new_iosurface_plane(raw, &native, 0, record.pitch, false);
        if (!plane) return nil;
        auto *sample = [[XcmTexture alloc] initWithHandle:plane device:source->_device descriptor:desc];
        if (!sample) { xm2v_texture_release(plane); return nil; }
        sample->_ringBacking = backing;
        sample->_bufferBytesPerRow = record.pitch;
        if (IOSurfaceGetSeed(surface) != record.seed ||
            ![sample recordIOSurfaceFreshnessAtSeed:record.seed generation:record.generation]) return nil;
        source->_windowSample = sample;
        static std::atomic<uint64_t> hits{0};
        const auto hit = hits.fetch_add(1, std::memory_order_relaxed) + 1;
        if (hit <= 8 || !(hit % 128))
            os_log(OS_LOG_DEFAULT, "YUDI_WINDOW_SAMPLE count=%llu sid=%u seed=%u bytes=%llu",
                   (unsigned long long)hit, record.sid, record.seed,
                   (unsigned long long)(record.row() * record.height));
        return sample;
    }
}
#endif

@implementation XcmBuffer (LinearTextures)
- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)desc offset:(NSUInteger)offset bytesPerRow:(NSUInteger)bytesPerRow {
    if (!_handle || !desc) return nil;
    [self syncFromFallbackHostMemory];
    Xm2vTextureDesc td;
    xcmFillTextureDesc(desc, td);
    Xm2vTexture *t = xm2v_buffer_new_texture(_handle, &td, offset, bytesPerRow);
    if (!t) {
        const char *err = xm2v_last_error();
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: buffer newTexture failed (fmt=%lu %lux%lu off=%lu bpr=%lu len=%llu): %{public}s",
                     (unsigned long)desc.pixelFormat, (unsigned long)desc.width, (unsigned long)desc.height,
                     (unsigned long)offset, (unsigned long)bytesPerRow, (unsigned long long)_length, err ?: "?");
        return nil;
    }
    XcmTexture *tex = [[XcmTexture alloc] initWithHandle:t device:_device descriptor:desc];
    if (tex) {
        tex->_buffer = self;
        tex->_bufferOffset = offset;
        tex->_bufferBytesPerRow = bytesPerRow;
    }
    return (id<MTLTexture>)tex;
}
- (id<MTLTexture>)newLinearTextureWithDescriptor:(MTLTextureDescriptor *)desc offset:(NSUInteger)offset bytesPerRow:(NSUInteger)bytesPerRow bytesPerImage:(NSUInteger)bytesPerImage {
    if (!_handle || !desc) return nil;
    [self syncFromFallbackHostMemory];
    Xm2vTextureDesc td;
    xcmFillTextureDesc(desc, td);
    Xm2vTexture *t = xm2v_buffer_new_linear_texture(_handle, &td, offset, bytesPerRow, bytesPerImage);
    if (!t) {
        const char *err = xm2v_last_error();
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: buffer newLinearTexture failed (fmt=%lu %lux%lu off=%lu bpr=%lu bpi=%lu len=%llu): %{public}s",
                     (unsigned long)desc.pixelFormat, (unsigned long)desc.width, (unsigned long)desc.height,
                     (unsigned long)offset, (unsigned long)bytesPerRow, (unsigned long)bytesPerImage,
                     (unsigned long long)_length, err ?: "?");
        return nil;
    }
    XcmTexture *tex = [[XcmTexture alloc] initWithHandle:t device:_device descriptor:desc];
    if (tex) {
        tex->_buffer = self;
        tex->_bufferOffset = offset;
        tex->_bufferBytesPerRow = bytesPerRow;
    }
    return (id<MTLTexture>)tex;
}
@end

/* ======================== Function & Library ======================== */

@class XcmLibrary;

@interface XcmArgumentEncoder : XcmObject {
@public
    Xm2vArgumentEncoder *_handle;
    id _device;
    id _argumentBuffer;
}
- (instancetype)initWithHandle:(Xm2vArgumentEncoder *)h device:(id)dev;
@end

@interface XcmFunction : XcmObject {
@public
    Xm2vFunction *_handle;
    id _device;
    XcmLibrary *_library;
    NSString *_name;
    NSString *_sourceName;
    MTLFunctionType _functionType;
    MTLFunctionConstantValues *_constantValues;
}
- (instancetype)initWithHandle:(Xm2vFunction *)h device:(id)dev library:(XcmLibrary *)lib name:(NSString *)name type:(MTLFunctionType)type;
@end

@implementation XcmFunction
- (instancetype)initWithHandle:(Xm2vFunction *)h device:(id)dev library:(XcmLibrary *)lib name:(NSString *)name type:(MTLFunctionType)type {
    if ((self = [super init])) {
        _handle = h;
        _device = dev;
        _library = lib;
        _name = [name copy];
        _sourceName = [name copy];
        _functionType = h ? (MTLFunctionType)xm2v_function_type(h) : type;
    }
    return self;
}
- (void)dealloc {
    if (_handle) { xm2v_function_release(_handle); _handle = nullptr; }
}
- (id<MTLDevice>)device { return _device; }
- (NSString *)name { return _name; }
- (MTLFunctionType)functionType { return _functionType; }
- (NSArray *)vertexAttributes { return @[]; }
- (NSArray *)stageInputAttributes { return @[]; }
- (NSDictionary *)functionConstantsDictionary { return @{}; }
- (id<MTLArgumentEncoder>)newArgumentEncoderWithBufferIndex:(NSUInteger)bufferIndex {
    if (!_handle) return nil;
    Xm2vArgumentEncoder *enc = xm2v_function_new_argument_encoder(_handle, (uint32_t)bufferIndex);
    if (!enc) {
        if (xcmTraceOn()) fprintf(stderr, "XCM newArgumentEncoderWithBufferIndex:%lu (%s) FAILED: %s\n",
                                  (unsigned long)bufferIndex, _name.UTF8String ?: "?", xm2v_last_error());
        return nil;
    }
    return (id<MTLArgumentEncoder>)[[XcmArgumentEncoder alloc] initWithHandle:enc device:_device];
}
- (id<MTLArgumentEncoder>)newArgumentEncoderWithBufferIndex:(NSUInteger)bufferIndex
                                                 reflection:(MTLAutoreleasedArgument *)reflection {
    if (reflection) *reflection = nil;
    return [self newArgumentEncoderWithBufferIndex:bufferIndex];
}
@end

@interface XcmLibrary : XcmObject {
@public
    Xm2vLibrary *_handle;
    id _device;
    NSData *_metallibData;
}
- (instancetype)initWithHandle:(Xm2vLibrary *)h device:(id)dev data:(NSData *)data;
@end

static bool xcmForEachMetallibEntry(NSData *data, const std::function<bool(const std::string &, int)> &visit) {
    if (!data || data.length < 88) return false;
    const uint8_t *file = (const uint8_t *)data.bytes;
    size_t length = data.length;
    if (memcmp(file, "MTLB", 4) != 0) return false;
    uint64_t listAt = 0;
    memcpy(&listAt, file + 24, 8);
    if (listAt > length - 4) return false;
    uint32_t count = 0;
    memcpy(&count, file + listAt, 4);
    size_t at = listAt + 4;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t size = 0;
        if (at > length - 4) return false;
        memcpy(&size, file + at, 4);
        if (size < 8 || size > length - at) return false;
        size_t end = at + size;
        std::string entry;
        int type = -1;
        for (size_t t = at + 4; t + 4 <= end && memcmp(file + t, "ENDT", 4) != 0;) {
            if (t + 6 > end) return false;
            uint16_t n = 0;
            memcpy(&n, file + t + 4, 2);
            const uint8_t *v = file + t + 6;
            if (n > end - (t + 6)) return false;
            if (!memcmp(file + t, "NAME", 4)) entry.assign((const char *)v, strnlen((const char *)v, n));
            else if (!memcmp(file + t, "TYPE", 4) && n >= 1) type = v[0];
            t += 6 + n;
        }
        if (!visit(entry, type)) return true;
        at = end;
    }
    return true;
}

static NSData *xcmExtractFunctionBitcode(XcmFunction *fn) {
    if (!fn || !fn->_library || !fn->_library->_metallibData) return nil;
    NSData *data = fn->_library->_metallibData;
    const uint8_t *file = (const uint8_t *)data.bytes;
    size_t length = data.length;
    const char *wanted = (fn->_sourceName ?: fn->_name).UTF8String;
    if (!file || !wanted || length < 88 || memcmp(file, "MTLB", 4) != 0) return nil;
    uint64_t listAt = 0, bitcodeAt = 0, bitcodeSize = 0;
    memcpy(&listAt, file + 24, 8);
    memcpy(&bitcodeAt, file + 72, 8);
    memcpy(&bitcodeSize, file + 80, 8);
    if (listAt > length - 4 || bitcodeAt > length || bitcodeSize > length - bitcodeAt) return nil;
    uint32_t count = 0;
    memcpy(&count, file + listAt, 4);
    size_t at = listAt + 4;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t size = 0;
        if (at > length - 4) return nil;
        memcpy(&size, file + at, 4);
        if (size < 8 || size > length - at) return nil;
        size_t end = at + size;
        std::string name;
        uint64_t bytes = 0, offset = 0;
        bool sized = false, placed = false;
        for (size_t t = at + 4; t + 4 <= end && memcmp(file + t, "ENDT", 4) != 0;) {
            if (t + 6 > end) return nil;
            uint16_t n = 0;
            memcpy(&n, file + t + 4, 2);
            const uint8_t *v = file + t + 6;
            if (n > end - (t + 6)) return nil;
            if (!memcmp(file + t, "NAME", 4)) name.assign((const char *)v, strnlen((const char *)v, n));
            else if (!memcmp(file + t, "MDSZ", 4) && n >= 8) { memcpy(&bytes, v, 8); sized = true; }
            else if (!memcmp(file + t, "OFFT", 4) && n >= 24) { memcpy(&offset, v + 16, 8); placed = true; }
            t += 6 + n;
        }
        if (name == wanted) {
            if (!sized || !placed || offset > bitcodeSize || bytes > bitcodeSize - offset) return nil;
            return [NSData dataWithBytes:file + bitcodeAt + offset length:(NSUInteger)bytes];
        }
        at = end;
    }
    return nil;
}

static XcmFunction *xcmLookupCIKernelFunction(XcmLibrary *lib, NSString *name) {
    if (!lib || !lib->_metallibData || !name || lib->_metallibData.length < 88) return nil;
    const uint8_t *file = (const uint8_t *)lib->_metallibData.bytes;
    if (file[10] != 1) return nil; // file_type 1 = CoreImage / dynamic kernel library
    const char *wanted = name.UTF8String;
    if (!wanted) return nil;
    XcmFunction *found = nil;
    xcmForEachMetallibEntry(lib->_metallibData, [&](const std::string &entry, int type) {
        if (entry != wanted) return true;
        if (type == 5) {
            found = [[XcmFunction alloc] initWithHandle:nullptr device:lib->_device library:lib name:name type:(MTLFunctionType)4];
        }
        return false;
    });
    return found;
}

@implementation XcmLibrary
- (instancetype)initWithHandle:(Xm2vLibrary *)h device:(id)dev data:(NSData *)data {
    if ((self = [super init])) {
        _handle = h;
        _device = dev;
        _metallibData = data;
    }
    return self;
}
- (void)dealloc {
    if (_handle) { xm2v_library_release(_handle); _handle = nullptr; }
}
- (id<MTLDevice>)device { return _device; }
- (MTLLibraryType)type { return MTLLibraryTypeExecutable; }
- (NSString *)installName { return nil; }
- (NSArray<NSString *> *)functionNames {
    NSMutableArray<NSString *> *arr = [NSMutableArray array];
    if (!_handle) return arr;
    size_t count = xm2v_library_function_count(_handle);
    char buf[512];
    for (size_t i = 0; i < count; i++) {
        size_t len = xm2v_library_function_name_at(_handle, i, buf, sizeof(buf));
        if (len > 0) [arr addObject:[NSString stringWithUTF8String:buf]];
    }
    return arr;
}
- (NSArray<NSString *> *)externFunctionNames {
    NSMutableArray<NSString *> *arr = [NSMutableArray array];
    if (_handle) {
        size_t count = xm2v_library_extern_function_count(_handle);
        char buf[512];
        for (size_t i = 0; i < count; i++) {
            size_t len = xm2v_library_extern_function_name_at(_handle, i, buf, sizeof(buf));
            if (len > 0) [arr addObject:[NSString stringWithUTF8String:buf]];
        }
    }
    if (arr.count == 0 && _metallibData) {
        xcmForEachMetallibEntry(_metallibData, [&](const std::string &entry, int type) {
            if (type == 5 && !entry.empty()) [arr addObject:@(entry.c_str())];
            return true;
        });
    }
    return arr;
}
- (id<MTLFunction>)newFunctionWithName:(NSString *)functionName {
    if (!functionName) return nil;
    if (XcmFunction *ciFn = xcmLookupCIKernelFunction(self, functionName))
        return (id<MTLFunction>)ciFn;
    if (!_handle) return nil;
    Xm2vFunction *fn = xm2v_library_new_function(_handle, functionName.UTF8String);
    if (!fn) fn = xm2v_library_new_extern_function(_handle, functionName.UTF8String);
    if (!fn) return nil;
    return (id<MTLFunction>)[[XcmFunction alloc] initWithHandle:fn device:_device library:self name:functionName type:MTLFunctionTypeKernel];
}
static void xcmExtractConstants(MTLFunctionConstantValues *constantValues,
                                std::vector<Xm2vConstant> &constants,
                                std::deque<std::string> &nameStorage,
                                std::deque<std::vector<uint8_t>> &byteStorage) {
    if (!constantValues) return;
    MTLFunctionConstantValues *snap = [constantValues copy];
    NSArray *indexed = [snap respondsToSelector:@selector(newIndexedConstantArray)] ? [snap newIndexedConstantArray] : nil;
    NSArray *named = [snap respondsToSelector:@selector(newNamedConstantArray)] ? [snap newNamedConstantArray] : nil;
    for (int grp = 0; grp < 2; grp++) {
        for (id<XcmPrivateConstantValue> v in (grp ? named : indexed)) {
            uint64_t dt = v.dataType;
            uint64_t sz = xcmConstantBytes(dt);
            void *ptr = v.data;
            if (!sz || !ptr) continue;
            byteStorage.emplace_back((const uint8_t *)ptr, (const uint8_t *)ptr + (size_t)sz);
            Xm2vConstant c = {};
            c.data_type = dt;
            if (grp == 0) {
                c.index = (uint32_t)v.index;
                c.name = nullptr;
            } else {
                nameStorage.emplace_back(v.name.UTF8String ?: "");
                c.name = nameStorage.back().c_str();
            }
            c.bytes = byteStorage.back().data();
            c.length = (size_t)sz;
            constants.push_back(c);
        }
    }
}

- (id<MTLFunction>)newFunctionWithName:(NSString *)name
                        constantValues:(MTLFunctionConstantValues *)constantValues
                                 error:(NSError **)error {
    if (!name) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorFunctionNotFound, "Nil function name");
        return nil;
    }
    if (XcmFunction *ciFn = xcmLookupCIKernelFunction(self, name)) {
        if (error) *error = nil;
        return (id<MTLFunction>)ciFn;
    }
    if (!_handle) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "Null library");
        return nil;
    }
    std::vector<Xm2vConstant> constants;
    std::deque<std::string> nameStorage;
    std::deque<std::vector<uint8_t>> byteStorage;
    xcmExtractConstants(constantValues, constants, nameStorage, byteStorage);
    Xm2vFunction *fn = constants.empty()
        ? xm2v_library_new_function(_handle, name.UTF8String)
        : xm2v_library_new_function_specialized(_handle, name.UTF8String, constants.data(), (uint32_t)constants.size());
    if (!fn) fn = xm2v_library_new_extern_function(_handle, name.UTF8String);
    if (!fn) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorFunctionNotFound, "Function not found");
        return nil;
    }
    if (error) *error = nil;
    XcmFunction *out = [[XcmFunction alloc] initWithHandle:fn device:_device library:self name:name type:MTLFunctionTypeKernel];
    if (constantValues) out->_constantValues = [constantValues copy];
    return (id<MTLFunction>)out;
}
- (void)newFunctionWithName:(NSString *)name
             constantValues:(MTLFunctionConstantValues *)constantValues
          completionHandler:(void (^)(id<MTLFunction>, NSError *))completionHandler {
    NSError *err = nil;
    id<MTLFunction> fn = [self newFunctionWithName:name constantValues:constantValues error:&err];
    if (completionHandler) completionHandler(fn, err);
}
- (id<MTLFunction>)newFunctionWithDescriptor:(MTLFunctionDescriptor *)d error:(NSError **)error {
    if (!d || !d.name) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorFunctionNotFound, "Missing function name");
        return nil;
    }
    if (XcmFunction *ciFn = xcmLookupCIKernelFunction(self, d.name)) {
        if (d.specializedName) ciFn->_name = [d.specializedName copy];
        if (error) *error = nil;
        return (id<MTLFunction>)ciFn;
    }
    if (!_handle) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "Null library");
        return nil;
    }
    std::vector<Xm2vConstant> constants;
    std::deque<std::string> nameStorage;
    std::deque<std::vector<uint8_t>> byteStorage;
    xcmExtractConstants(d.constantValues, constants, nameStorage, byteStorage);
    Xm2vFunction *fn = xm2v_library_new_function_with_descriptor(
        _handle,
        d.name.UTF8String,
        d.specializedName ? d.specializedName.UTF8String : nullptr,
        constants.empty() ? nullptr : constants.data(),
        (uint32_t)constants.size(),
        (uint64_t)d.options);
    if (!fn) fn = xm2v_library_new_extern_function(_handle, d.name.UTF8String);
    if (!fn) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorFunctionNotFound, "Function not found");
        return nil;
    }
    if (error) *error = nil;
    XcmFunction *out = [[XcmFunction alloc] initWithHandle:fn device:_device library:self name:d.name type:MTLFunctionTypeKernel];
    if (d.specializedName) out->_name = [d.specializedName copy];
    if (d.constantValues) out->_constantValues = [d.constantValues copy];
    return (id<MTLFunction>)out;
}
- (void)newFunctionWithDescriptor:(MTLFunctionDescriptor *)d
                completionHandler:(void (^)(id<MTLFunction>, NSError *))completionHandler {
    NSError *err = nil;
    id<MTLFunction> fn = [self newFunctionWithDescriptor:d error:&err];
    if (completionHandler) completionHandler(fn, err);
}
@end

/* ======================== Pipelines & States ======================== */

@interface XcmComputePipeline : XcmObject {
@public
    Xm2vComputePipeline *_handle;
    id _device;
}
- (instancetype)initWithHandle:(Xm2vComputePipeline *)h device:(id)dev;
@end

@implementation XcmComputePipeline
- (instancetype)initWithHandle:(Xm2vComputePipeline *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_compute_pipeline_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
- (NSUInteger)maxTotalThreadsPerThreadgroup { return _handle ? (NSUInteger)xm2v_compute_pipeline_max_threads(_handle) : 64; }
- (NSUInteger)threadExecutionWidth { return _handle ? (NSUInteger)xm2v_compute_pipeline_thread_width(_handle) : 4; }
- (NSUInteger)staticThreadgroupMemoryLength { return _handle ? (NSUInteger)xm2v_compute_pipeline_static_tg_mem(_handle) : 0; }
- (BOOL)supportIndirectCommandBuffers { return NO; }
@end

@interface XcmRenderPipeline : XcmObject {
@public
    Xm2vRenderPipeline *_handle;
    id _device;
    NSString *_vName;
    NSString *_fName;
    BOOL _blendEnabled;
    uint64_t _writeMask;
@package
    NSUInteger _witnessRasterSamples;
    XcmWitnessInt _witnessBlend[6];
}
- (instancetype)initWithHandle:(Xm2vRenderPipeline *)h device:(id)dev;
@end

@implementation XcmRenderPipeline
- (instancetype)initWithHandle:(Xm2vRenderPipeline *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_render_pipeline_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
- (BOOL)supportIndirectCommandBuffers { return NO; }
@end

@interface XcmSampler : XcmObject {
@public
    Xm2vSampler *_handle;
    id _device;
}
- (instancetype)initWithHandle:(Xm2vSampler *)h device:(id)dev;
@end
@implementation XcmSampler
- (instancetype)initWithHandle:(Xm2vSampler *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_sampler_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
- (MTLResourceID)gpuResourceID {
    MTLResourceID rid = { _handle ? xm2v_sampler_gpu_resource_id(_handle) : 0 };
    return rid;
}
@end

@implementation XcmArgumentEncoder
- (instancetype)initWithHandle:(Xm2vArgumentEncoder *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc {
    if (_handle) { xm2v_argument_encoder_release(_handle); _handle = nullptr; }
}
- (id<MTLDevice>)device { return _device; }
- (NSUInteger)encodedLength { return _handle ? (NSUInteger)xm2v_argument_encoder_encoded_length(_handle) : 0; }
- (NSUInteger)alignment { return _handle ? (NSUInteger)xm2v_argument_encoder_alignment(_handle) : 1; }
- (void)setArgumentBuffer:(id<MTLBuffer>)argumentBuffer offset:(NSUInteger)offset {
    if (!_handle) return;
    _argumentBuffer = argumentBuffer;
    Xm2vBuffer *bh = (argumentBuffer && [argumentBuffer isKindOfClass:[XcmBuffer class]])
        ? ((XcmBuffer *)argumentBuffer)->_handle : nullptr;
    if (!xm2v_argument_encoder_set_argument_buffer(_handle, bh, offset) && xcmTraceOn())
        fprintf(stderr, "XCM argEnc setArgumentBuffer:offset:%lu FAILED: %s\n", (unsigned long)offset, xm2v_last_error());
}
- (void)setArgumentBuffer:(id<MTLBuffer>)argumentBuffer startOffset:(NSUInteger)startOffset arrayElement:(NSUInteger)arrayElement {
    if (!_handle) return;
    _argumentBuffer = argumentBuffer;
    Xm2vBuffer *bh = (argumentBuffer && [argumentBuffer isKindOfClass:[XcmBuffer class]])
        ? ((XcmBuffer *)argumentBuffer)->_handle : nullptr;
    if (!xm2v_argument_encoder_set_argument_buffer_array_element(_handle, bh, startOffset, arrayElement) && xcmTraceOn())
        fprintf(stderr, "XCM argEnc setArgumentBuffer:startOffset:%lu:arrayElement:%lu FAILED: %s\n",
                (unsigned long)startOffset, (unsigned long)arrayElement, xm2v_last_error());
}
- (void)setBuffer:(id<MTLBuffer>)buffer offset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vBuffer *bh = (buffer && [buffer isKindOfClass:[XcmBuffer class]]) ? ((XcmBuffer *)buffer)->_handle : nullptr;
    xm2v_argument_encoder_set_buffer(_handle, bh, offset, (uint32_t)index);
}
- (void)setBuffers:(const id<MTLBuffer> *)buffers offsets:(const NSUInteger *)offsets withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setBuffer:buffers[i] offset:offsets[i] atIndex:range.location + i];
}
- (void)setTexture:(id<MTLTexture>)texture atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vTexture *th = nullptr;
    if (texture && [texture isKindOfClass:[XcmTexture class]]) {
        XcmTexture *xt = (XcmTexture *)texture;
        [xt syncFromIOSurfaceIfNeeded];
        th = xt->_handle;
    }
    xm2v_argument_encoder_set_texture(_handle, th, (uint32_t)index);
}
- (void)setTextures:(const id<MTLTexture> *)textures withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setTexture:textures[i] atIndex:range.location + i];
}
- (void)setSamplerState:(id<MTLSamplerState>)sampler atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vSampler *sh = (sampler && [sampler isKindOfClass:[XcmSampler class]]) ? ((XcmSampler *)sampler)->_handle : nullptr;
    xm2v_argument_encoder_set_sampler(_handle, sh, (uint32_t)index);
}
- (void)setSamplerStates:(const id<MTLSamplerState> *)samplers withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setSamplerState:samplers[i] atIndex:range.location + i];
}
- (void)setComputePipelineState:(id<MTLComputePipelineState>)pipeline atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vComputePipeline *ph = (pipeline && [pipeline isKindOfClass:[XcmComputePipeline class]]) ? ((XcmComputePipeline *)pipeline)->_handle : nullptr;
    xm2v_argument_encoder_set_compute_pipeline(_handle, ph, (uint32_t)index);
}
- (void)setComputePipelineStates:(const id<MTLComputePipelineState> *)pipelines withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setComputePipelineState:pipelines[i] atIndex:range.location + i];
}
- (void)setRenderPipelineState:(id<MTLRenderPipelineState>)pipeline atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vRenderPipeline *ph = (pipeline && [pipeline isKindOfClass:[XcmRenderPipeline class]]) ? ((XcmRenderPipeline *)pipeline)->_handle : nullptr;
    xm2v_argument_encoder_set_render_pipeline(_handle, ph, (uint32_t)index);
}
- (void)setRenderPipelineStates:(const id<MTLRenderPipelineState> *)pipelines withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setRenderPipelineState:pipelines[i] atIndex:range.location + i];
}
- (void *)constantDataAtIndex:(NSUInteger)index {
    return _handle ? xm2v_argument_encoder_constant_data(_handle, (uint32_t)index) : nullptr;
}
- (id<MTLArgumentEncoder>)newArgumentEncoderForBufferAtIndex:(NSUInteger)index {
    if (!_handle) return nil;
    Xm2vArgumentEncoder *nested = xm2v_argument_encoder_new_nested(_handle, (uint32_t)index);
    return nested ? (id<MTLArgumentEncoder>)[[XcmArgumentEncoder alloc] initWithHandle:nested device:_device] : nil;
}
@end

@interface XcmDepthStencil : XcmObject {
@public
    Xm2vDepthStencil *_handle;
    id _device;
}
- (instancetype)initWithHandle:(Xm2vDepthStencil *)h device:(id)dev;
@end
@implementation XcmDepthStencil
- (instancetype)initWithHandle:(Xm2vDepthStencil *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_depth_stencil_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
@end

@interface XcmEvent : XcmObject {
@public
    Xm2vEvent *_handle;
    id _device;
}
- (instancetype)initWithHandle:(Xm2vEvent *)h device:(id)dev;
@end
@implementation XcmEvent
- (instancetype)initWithHandle:(Xm2vEvent *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_event_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
@end

@interface XcmSharedEventHandle : NSObject {
@public
    Xm2vSharedEventHandle *_handle;
    NSString *_label;
}
- (instancetype)initWithHandle:(Xm2vSharedEventHandle *)h label:(NSString *)label;
@end

@implementation XcmSharedEventHandle
- (instancetype)initWithHandle:(Xm2vSharedEventHandle *)h label:(NSString *)label {
    if ((self = [super init])) { _handle = h; _label = [label copy]; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_shared_event_handle_release(_handle); _handle = nullptr; } }
- (NSString *)label { return _label; }
@end

@interface XcmSharedEvent : XcmObject {
@public
    Xm2vSharedEvent *_handle;
}
- (instancetype)initWithHandle:(Xm2vSharedEvent *)h;
@end

static void xcmSharedEventNotified(void *context, uint64_t value) {
    NSArray *job = (__bridge_transfer NSArray *)context;
    id<MTLSharedEvent> event = job[0];
    dispatch_queue_t queue = job[1];
    MTLSharedEventNotificationBlock block = job[2];
    dispatch_async(queue, ^{ block(event, value); });
}

@implementation XcmSharedEvent
- (instancetype)initWithHandle:(Xm2vSharedEvent *)h {
    if ((self = [super init])) { _handle = h; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_shared_event_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return nil; }
- (uint64_t)signaledValue { return _handle ? xm2v_shared_event_signaled_value(_handle) : 0; }
- (void)setSignaledValue:(uint64_t)value {
    if (_handle) xm2v_shared_event_set_signaled_value(_handle, value);
}
- (BOOL)waitUntilSignaledValue:(uint64_t)value timeoutMS:(uint64_t)milliseconds {
    return _handle ? (xm2v_shared_event_wait_until(_handle, value, milliseconds) ? YES : NO) : NO;
}
- (void)notifyListener:(MTLSharedEventListener *)listener atValue:(uint64_t)value block:(MTLSharedEventNotificationBlock)block {
    if (!_handle || !block) return;
    dispatch_queue_t queue = listener.dispatchQueue ?: dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0);
    NSArray *job = @[self, queue, [block copy]];
    void *ctx = (__bridge_retained void *)job;
    if (!xm2v_shared_event_notify(_handle, value, xcmSharedEventNotified, ctx)) {
        (void)(__bridge_transfer NSArray *)ctx;
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: shared event notifyListener failed: %{public}s", xm2v_last_error() ?: "?");
    }
}
- (MTLSharedEventHandle *)newSharedEventHandle {
    if (!_handle) return nil;
    Xm2vSharedEventHandle *h = xm2v_shared_event_new_handle(_handle);
    return h ? (MTLSharedEventHandle *)[[XcmSharedEventHandle alloc] initWithHandle:h label:self.label] : nil;
}
@end

@interface XcmFence : XcmObject {
@public
    Xm2vFence *_handle;
    id _device;
}
- (instancetype)initWithHandle:(Xm2vFence *)h device:(id)dev;
@end
@implementation XcmFence
- (instancetype)initWithHandle:(Xm2vFence *)h device:(id)dev {
    if ((self = [super init])) { _handle = h; _device = dev; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_fence_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
@end

@interface XcmHeap : XcmObject {
@public
    id _device;
    NSUInteger _size;
    MTLStorageMode _storageMode;
    MTLCPUCacheMode _cpuCacheMode;
    MTLHazardTrackingMode _hazardTrackingMode;
    MTLHeapType _type;
    MTLPurgeableState _purgeable;
}
- (instancetype)initWithDevice:(id)dev descriptor:(MTLHeapDescriptor *)desc;
@end

@implementation XcmHeap
- (instancetype)initWithDevice:(id)dev descriptor:(MTLHeapDescriptor *)desc {
    if ((self = [super init])) {
        _device = dev;
        _size = desc.size;
        _storageMode = desc.storageMode;
        _cpuCacheMode = desc.cpuCacheMode;
        _hazardTrackingMode = desc.hazardTrackingMode;
        _type = desc.type;
        _purgeable = MTLPurgeableStateNonVolatile;
    }
    return self;
}
- (id<MTLDevice>)device { return _device; }
- (NSUInteger)size { return _size; }
- (NSUInteger)usedSize { return 0; }
- (NSUInteger)currentAllocatedSize { return _size; }
- (MTLStorageMode)storageMode { return _storageMode; }
- (MTLCPUCacheMode)cpuCacheMode { return _cpuCacheMode; }
- (MTLHazardTrackingMode)hazardTrackingMode { return _hazardTrackingMode; }
- (MTLResourceOptions)resourceOptions {
    return ((MTLResourceOptions)_storageMode << MTLResourceStorageModeShift) |
           ((MTLResourceOptions)_cpuCacheMode << MTLResourceCPUCacheModeShift) |
           ((MTLResourceOptions)_hazardTrackingMode << MTLResourceHazardTrackingModeShift);
}
- (MTLHeapType)type { return _type; }
- (NSUInteger)protectionOptions { return 0; }
- (NSUInteger)maxAvailableSizeWithAlignment:(NSUInteger)alignment { (void)alignment; return _size; }
- (MTLPurgeableState)setPurgeableState:(MTLPurgeableState)state {
    MTLPurgeableState prev = _purgeable;
    if (state != MTLPurgeableStateKeepCurrent) _purgeable = state;
    return prev;
}
- (id<MTLBuffer>)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options {
    return [_device newBufferWithLength:length options:options];
}
- (id<MTLBuffer>)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options offset:(NSUInteger)offset {
    (void)offset;
    return [_device newBufferWithLength:length options:options];
}
- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)desc {
    return [_device newTextureWithDescriptor:desc];
}
- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)desc offset:(NSUInteger)offset {
    (void)offset;
    return [_device newTextureWithDescriptor:desc];
}
@end

/* ======================== Forward declaration for CommandBuffer ======================== */

#ifdef XR_RING
@protocol XcmRemoteQueue <NSObject>
- (dispatch_queue_t)remoteNotifications;
@end
#endif

@interface XcmCommandBuffer : XcmObject <XcmIOSurfaceWriter> {
@public
    Xm2vCommandBuffer *_handle;
    id _device;
    id _queue;
    NSMutableArray<MTLCommandBufferHandler> *_scheduledHandlers;
    NSMutableArray<MTLCommandBufferHandler> *_completedHandlers;
    NSMutableArray<XcmTexture *> *_dirtyIOSurfaceTextures;
    NSMutableArray *_retainedResources;
    dispatch_group_t _handlersGroup;
    pthread_t _handlersThread;
    BOOL _committed;
    BOOL _terminalSeen;
#ifdef XR_RING
    std::atomic<bool> _remoteScheduled;
    BOOL _scheduling;
    dispatch_group_t _scheduleJoin;
#endif
    BOOL _iosurfaceFlushed;
    BOOL _writesSeededIOSurface;
    BOOL _retainedReleased;
    NSError *_seededCommitError;
    NSUInteger _protectionOptions;
@private
    NSError *_abandonedRenderError;
    std::atomic<uint64_t> _compositionWitnessID;
}
- (instancetype)initWithHandle:(Xm2vCommandBuffer *)h device:(id)dev queue:(id)q;
- (void)markDirtyIOSurfaceTexture:(XcmTexture *)tex;
- (BOOL)preparePartialIOSurfaceBlitTo:(XcmTexture *)texture origin:(MTLOrigin)origin size:(MTLSize)size;
- (void)retainResource:(id)obj;
- (void)_fireScheduledHandlers;
- (void)_deliverHandlersScheduled:(BOOL)scheduled terminal:(BOOL)terminal;
@end

/* ======================== Encoders ======================== */

@interface XcmComputeEncoder : XcmObject {
@public
    Xm2vComputeEncoder *_handle;
    id _device;
    XcmCommandBuffer *_cmdBuf;
    NSMutableArray *_retained;
    id _boundBuffers[31];
}
- (instancetype)initWithHandle:(Xm2vComputeEncoder *)h device:(id)dev commandBuffer:(XcmCommandBuffer *)cb;
@end

@implementation XcmComputeEncoder
- (instancetype)initWithHandle:(Xm2vComputeEncoder *)h device:(id)dev commandBuffer:(XcmCommandBuffer *)cb {
    if ((self = [super init])) {
        _handle = h;
        _device = dev;
        _cmdBuf = cb;
        _retained = [NSMutableArray array];
    }
    return self;
}
- (void)dealloc {
    if (_handle) { xm2v_compute_encoder_end(_handle); _handle = nullptr; }
}
- (id<MTLDevice>)device { return _device; }
- (void)setComputePipelineState:(id<MTLComputePipelineState>)state {
    if (!_handle || !state || ![(id)state isKindOfClass:[XcmComputePipeline class]]) return;
    [_cmdBuf retainResource:state];
    xm2v_compute_encoder_set_pipeline(_handle, ((XcmComputePipeline *)state)->_handle);
}
- (void)setBuffer:(id<MTLBuffer>)buffer offset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (!_handle) return;
    if (index < 31) _boundBuffers[index] = buffer;
    Xm2vBuffer *bh = nullptr;
    if (buffer && [(id)buffer isKindOfClass:[XcmBuffer class]]) {
        [_cmdBuf retainResource:buffer];
        bh = ((XcmBuffer *)buffer)->_handle;
    }
    xm2v_compute_encoder_set_buffer(_handle, bh, offset, (uint32_t)index);
}
- (void)setBuffers:(const id<MTLBuffer> *)buffers offsets:(const NSUInteger *)offsets withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setBuffer:buffers[i] offset:offsets[i] atIndex:range.location + i];
}
- (void)setBufferOffset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (index < 31 && _boundBuffers[index])
        [self setBuffer:_boundBuffers[index] offset:offset atIndex:index];
}
- (void)setBytes:(const void *)bytes length:(NSUInteger)length atIndex:(NSUInteger)index {
    if (_handle) xm2v_compute_encoder_set_bytes(_handle, bytes, length, (uint32_t)index);
}
- (void)setTexture:(id<MTLTexture>)texture atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vTexture *th = nullptr;
    if (texture && [texture isKindOfClass:[XcmTexture class]]) {
        XcmTexture *xt = (XcmTexture *)texture;
        [_cmdBuf retainResource:xt];
        [xt syncFromIOSurfaceIfNeeded];
        if (xt->_iosurface && (xt->_usage & MTLTextureUsageShaderWrite))
            [_cmdBuf markDirtyIOSurfaceTexture:xt];
        th = xt->_handle;
    }
    xm2v_compute_encoder_set_texture(_handle, th, (uint32_t)index);
}
- (void)setTextures:(const id<MTLTexture> *)textures withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setTexture:textures[i] atIndex:range.location + i];
}
- (void)setSamplerState:(id<MTLSamplerState>)sampler atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vSampler *sh = nullptr;
    if (sampler && [(id)sampler isKindOfClass:[XcmSampler class]]) {
        [_cmdBuf retainResource:sampler];
        sh = ((XcmSampler *)sampler)->_handle;
    }
    xm2v_compute_encoder_set_sampler(_handle, sh, (uint32_t)index);
}
- (void)setSamplerStates:(const id<MTLSamplerState> *)samplers withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setSamplerState:samplers[i] atIndex:range.location + i];
}
- (void)setThreadgroupMemoryLength:(NSUInteger)length atIndex:(NSUInteger)index {
    if (_handle) xm2v_compute_encoder_set_threadgroup_memory_length(_handle, (uint32_t)length, (uint32_t)index);
}
- (void)useResource:(id<MTLResource>)resource usage:(MTLResourceUsage)usage {
    if (!_handle || !resource) return;
    [_cmdBuf retainResource:resource];
    if ([resource isKindOfClass:[XcmBuffer class]]) {
        xm2v_compute_encoder_use_buffer(_handle, ((XcmBuffer *)resource)->_handle, (uint64_t)usage);
    } else if ([resource isKindOfClass:[XcmTexture class]]) {
        XcmTexture *xt = (XcmTexture *)resource;
        if (usage & (MTLResourceUsageRead | MTLResourceUsageSample)) [xt syncFromIOSurfaceIfNeeded];
        if ((usage & MTLResourceUsageWrite) && xt->_iosurface) [_cmdBuf markDirtyIOSurfaceTexture:xt];
        xm2v_compute_encoder_use_texture(_handle, xt->_handle, (uint64_t)usage);
    }
}
- (void)useResources:(const id<MTLResource> *)resources count:(NSUInteger)count usage:(MTLResourceUsage)usage {
    for (NSUInteger i = 0; i < count; i++)
        [self useResource:resources[i] usage:usage];
}
- (void)useHeap:(id<MTLHeap>)heap { (void)heap; }
- (void)useHeaps:(const id<MTLHeap> *)heaps count:(NSUInteger)count { (void)heaps; (void)count; }
- (void)dispatchThreadgroupsWithIndirectBuffer:(id<MTLBuffer>)indirectBuffer indirectBufferOffset:(NSUInteger)indirectBufferOffset
                         threadsPerThreadgroup:(MTLSize)threadsPerThreadgroup {
    if (!_handle || ![(id)indirectBuffer isKindOfClass:[XcmBuffer class]]) return;
    [_cmdBuf retainResource:indirectBuffer];
    if (!xm2v_compute_encoder_dispatch_threadgroups_indirect(_handle, ((XcmBuffer *)indirectBuffer)->_handle, indirectBufferOffset,
            threadsPerThreadgroup.width, threadsPerThreadgroup.height, threadsPerThreadgroup.depth))
        fprintf(stderr, "XCM dispatchThreadgroups(indirect) FAILED: %s\n", xm2v_last_error());
}
- (void)dispatchThreadgroups:(MTLSize)threadgroupsPerGrid threadsPerThreadgroup:(MTLSize)threadsPerThreadgroup {
    if (_handle) {
        xm2v_compute_encoder_dispatch_threadgroups(_handle,
            threadgroupsPerGrid.width, threadgroupsPerGrid.height, threadgroupsPerGrid.depth,
            threadsPerThreadgroup.width, threadsPerThreadgroup.height, threadsPerThreadgroup.depth);
    }
}
- (void)dispatchThreads:(MTLSize)threadsPerGrid threadsPerThreadgroup:(MTLSize)threadsPerThreadgroup {
    if (_handle) {
        xm2v_compute_encoder_dispatch_threads(_handle,
            threadsPerGrid.width, threadsPerGrid.height, threadsPerGrid.depth,
            threadsPerThreadgroup.width, threadsPerThreadgroup.height, threadsPerThreadgroup.depth);
    }
}
- (void)updateFence:(id<MTLFence>)fence {
    if (!_handle || !fence || ![(id)fence isKindOfClass:[XcmFence class]]) return;
    [_cmdBuf retainResource:fence];
    xm2v_compute_encoder_update_fence(_handle, ((XcmFence *)fence)->_handle);
}
- (void)waitForFence:(id<MTLFence>)fence {
    if (!_handle || !fence || ![(id)fence isKindOfClass:[XcmFence class]]) return;
    [_cmdBuf retainResource:fence];
    xm2v_compute_encoder_wait_fence(_handle, ((XcmFence *)fence)->_handle);
}
- (void)endEncoding {
    if (_handle) { xm2v_compute_encoder_end(_handle); _handle = nullptr; }
    [_retained removeAllObjects];
}
- (void)pushDebugGroup:(NSString *)string { (void)string; }
- (void)popDebugGroup {}
- (void)insertDebugSignpost:(NSString *)string { (void)string; }
@end

struct XcmWitnessTexture {
    uint64_t object = 0;
    uint32_t sid = 0, seed = 0, format = 0;
    size_t width = 0, height = 0, samples = 0, plane = 0;
    // none=0, own image=1, seeded=2, IOSurface mirror=3, other Metal texture=4
    unsigned storage = 0;
};

static XcmWitnessTexture xcmCompositionTexture(id<MTLTexture> texture) {
    if (!texture) return {};
    if (![texture isKindOfClass:[XcmTexture class]]) {
        XcmWitnessTexture out{};
        out.storage = 4;
        return out;
    }
    auto *value = (XcmTexture *)texture;
    const auto surface = value->_iosurface;
    return {xcmCompositionID(value->_compositionWitnessID), surface ? IOSurfaceGetID(surface) : 0,
            surface ? IOSurfaceGetSeed(surface) : 0, uint32_t(value->_pixelFormat),
            value->_width, value->_height, value->_sampleCount, value->_iosurfacePlane,
            surface ? (value->_seededIOSurfaceBacking ? 2u : 3u) : 1u};
}

struct XcmWitnessAttachment {
    XcmWitnessTexture texture, resolve;
    uint64_t initialStore = 0, finalStore = 0, load = 0;
    size_t level = 0, slice = 0, resolveLevel = 0, resolveSlice = 0;
    unsigned lateStores = 0;
    int writebackClaim = -1;
    double clearAlpha = 0;
    void late(uint64_t action) { finalStore = action; ++lateStores; }
};

struct XcmWitnessPass {
    uint64_t epoch = 0, pass = 0, cb = 0, began = 0, generation = 0;
    size_t width = 0, height = 0, layers = 0, defaultSamples = 0;
    XcmWitnessAttachment color[8], depth, stencil;
    MTLViewport viewport[XM2V_MAX_VIEWPORTS] = {};
    MTLScissorRect scissor[XM2V_MAX_VIEWPORTS] = {};
    unsigned viewportCount = 0, scissorCount = 0, viewportUpdates = 0, scissorUpdates = 0;
    XcmWitnessTexture sampled[16], residency[8];
    uint16_t sampledSet = 0;
    unsigned residencyCount = 0, draws = 0, rejectedDraws = 0;
    bool sampleOverflow = false, resourceOverflow = false, implicitEnd = false;
    __unsafe_unretained XcmRenderPipeline *lastDrawPipeline = nil;

    void viewports(const MTLViewport *values, unsigned count) {
        memcpy(viewport, values, count * sizeof(*values));
        viewportCount = count;
        ++viewportUpdates;
    }
    void scissors(const MTLScissorRect *values, unsigned count) {
        memcpy(scissor, values, count * sizeof(*values));
        scissorCount = count;
        ++scissorUpdates;
    }
    void fragment(NSUInteger index, id<MTLTexture> texture) {
        if (index >= 16) { sampleOverflow = true; return; }
        sampled[index] = xcmCompositionTexture(texture);
        sampledSet |= uint16_t(1u << index);
    }
    void resource(id<MTLTexture> texture) {
        const auto key = xcmCompositionTexture(texture);
        for (unsigned i = 0; i < residencyCount; ++i)
            if (residency[i].object == key.object) return;
        if (residencyCount == 8) { resourceOverflow = true; return; }
        residency[residencyCount++] = key;
    }
    void draw(bool accepted, XcmRenderPipeline *pipeline) {
        if (accepted) {
            ++draws;
            lastDrawPipeline = pipeline;
        } else ++rejectedDraws;
    }

    static void reportAttachment(uint64_t pass, const char *kind, unsigned index,
                                 const XcmWitnessAttachment &a) {
        const auto &t = a.texture;
        const auto &r = a.resolve;
        if (!t.storage && !r.storage) return;
        os_log(OS_LOG_DEFAULT,
          "YUDI_COMP_ATTACHMENT pass=%llu kind=%{public}s slot=%u tex=%llu sid=%u seed_observed=%u "
          "fmt=%#x plane=%lu storage=%u extent=%lux%lu samples=%lu level=%lu slice=%lu "
          "load=%llu store_initial=%llu store_final=%llu late=%u clear_alpha=%f writeback_claim=%d "
          "resolve_requested_storage=%u resolve_tex=%llu resolve_sid=%u resolve_seed=%u "
          "resolve_fmt=%#x resolve_samples=%lu resolve_level=%lu resolve_slice=%lu",
          XcmWitnessInt(pass), kind, index, XcmWitnessInt(t.object), t.sid, t.seed, t.format,
          t.plane, t.storage, t.width, t.height, t.samples, a.level, a.slice, XcmWitnessInt(a.load),
          XcmWitnessInt(a.initialStore), XcmWitnessInt(a.finalStore), a.lateStores, a.clearAlpha,
          a.writebackClaim,
          r.storage, XcmWitnessInt(r.object), r.sid, r.seed, r.format, r.samples, a.resolveLevel, a.resolveSlice);
    }
    static void reportInput(uint64_t pass, const char *kind, unsigned index, const XcmWitnessTexture &t) {
        os_log(OS_LOG_DEFAULT,
          "YUDI_COMP_INPUT pass=%llu kind=%{public}s slot=%u tex=%llu sid=%u seed_observed=%u "
          "fmt=%#x plane=%lu storage=%u extent=%lux%lu samples=%lu",
          XcmWitnessInt(pass), kind, index, XcmWitnessInt(t.object), t.sid, t.seed, t.format,
          t.plane, t.storage, t.width, t.height, t.samples);
    }
    void report(const char *action, bool accepted) {
        XcmRenderPipeline *pso = lastDrawPipeline;
        os_log(OS_LOG_DEFAULT,
          "YUDI_COMP_PASS epoch=%llu pass=%llu cb=%llu op=%{public}s ok=%d begin=%llu end=%llu "
          "generation_observed=%llu target=%lux%lu layers=%lu default_samples=%lu "
          "viewport_count=%u scissor_count=%u viewport_updates=%u scissor_updates=%u "
          "draws=%u draw_errors=%u input_overflow=%d residency_overflow=%d fragment=%{public}s "
          "pso_samples=%lu blend=%d color_mask=%#llx blend_factors=%llu,%llu,%llu,%llu,%llu,%llu",
          XcmWitnessInt(epoch), XcmWitnessInt(pass), XcmWitnessInt(cb), action, accepted,
          XcmWitnessInt(began), XcmWitnessInt(mach_absolute_time()), XcmWitnessInt(generation),
          width, height, layers, defaultSamples, viewportCount, scissorCount, viewportUpdates,
          scissorUpdates, draws, rejectedDraws, sampleOverflow, resourceOverflow,
          pso && pso->_fName ? pso->_fName.UTF8String : "-",
          pso ? pso->_witnessRasterSamples : 0, pso ? (int)pso->_blendEnabled : -1,
          pso ? XcmWitnessInt(pso->_writeMask) : 0ull,
          pso ? pso->_witnessBlend[0] : 0ull, pso ? pso->_witnessBlend[1] : 0ull,
          pso ? pso->_witnessBlend[2] : 0ull, pso ? pso->_witnessBlend[3] : 0ull,
          pso ? pso->_witnessBlend[4] : 0ull, pso ? pso->_witnessBlend[5] : 0ull);
        for (unsigned i = 0; i < 8; ++i) reportAttachment(pass, "color", i, color[i]);
        reportAttachment(pass, "depth", 0, depth);
        reportAttachment(pass, "stencil", 0, stencil);
        for (unsigned i = 0; i < viewportCount; ++i) {
            const auto &v = viewport[i];
            os_log(OS_LOG_DEFAULT, "YUDI_COMP_GEOMETRY pass=%llu viewport=%u x=%f y=%f w=%f h=%f z=%f,%f",
                XcmWitnessInt(pass), i, v.originX, v.originY, v.width, v.height, v.znear, v.zfar);
        }
        for (unsigned i = 0; i < scissorCount; ++i) {
            const auto &v = scissor[i];
            os_log(OS_LOG_DEFAULT, "YUDI_COMP_GEOMETRY pass=%llu scissor=%u x=%lu y=%lu w=%lu h=%lu",
                XcmWitnessInt(pass), i, v.x, v.y, v.width, v.height);
        }
        for (unsigned i = 0; i < 16; ++i)
            if (sampledSet & (1u << i)) reportInput(pass, "fragment", i, sampled[i]);
        for (unsigned i = 0; i < residencyCount; ++i) reportInput(pass, "fragment-residency", i, residency[i]);
    }
};

static XcmWitnessAttachment xcmCompositionAttachment(MTLRenderPassAttachmentDescriptor *a) {
    if (!a) return {};
    XcmWitnessAttachment out{};
    out.texture = xcmCompositionTexture(a.texture);
    out.resolve = xcmCompositionTexture(a.resolveTexture);
    out.load = a.loadAction;
    out.initialStore = out.finalStore = a.storeAction;
    out.level = a.level;
    out.slice = a.slice;
    out.resolveLevel = a.resolveLevel;
    out.resolveSlice = a.resolveSlice;
    return out;
}

static std::unique_ptr<XcmWitnessPass> xcmCompositionBegin(MTLRenderPassDescriptor *desc,
    std::atomic<uint64_t> &cb, size_t width, size_t height, size_t layers, size_t samples) {
    const auto epoch = xcmCompositionEpoch();
    if (!epoch) return {};
    // Keep a reserve for composited/display surfaces if a shader creates many intermediates.
    static yudi::composition::Budget surfacePasses, otherPasses;
    bool surfaceOutput = false;
    for (unsigned i = 0; i < 8; ++i) {
        id texture = desc.colorAttachments[i].texture;
        if ([texture isKindOfClass:[XcmTexture class]] && ((XcmTexture *)texture)->_iosurface) {
            surfaceOutput = true;
            break;
        }
    }
    if (!(surfaceOutput ? surfacePasses : otherPasses).take(epoch, surfaceOutput ? 40 : 56)) return {};
    auto out = std::unique_ptr<XcmWitnessPass>(new (std::nothrow) XcmWitnessPass{});
    if (!out) return {};
    static std::atomic<uint64_t> sequence{0};
    out->epoch = epoch;
    out->pass = sequence.fetch_add(1, std::memory_order_relaxed) + 1;
    out->cb = xcmCompositionID(cb);
    out->began = mach_absolute_time();
    out->generation = xcmIOSurfaceRecoveryGeneration();
    out->width = width;
    out->height = height;
    out->layers = layers;
    out->defaultSamples = samples;
    for (unsigned i = 0; i < 8; ++i) {
        auto *color = desc.colorAttachments[i];
        out->color[i] = xcmCompositionAttachment(color);
        out->color[i].clearAlpha = color.clearColor.alpha;
    }
    out->depth = xcmCompositionAttachment(desc.depthAttachment);
    out->stencil = xcmCompositionAttachment(desc.stencilAttachment);
    return out;
}


// Count only calls elided before xr_lock. Never suppress a draw, a changed
// offset, or a texture bind (which can refresh an IOSurface).
static inline void xcmOmitRenderState(unsigned kind) {
#ifdef XR_RING
    static std::atomic<uint64_t> skipped[5]{};
    const auto count = skipped[kind].fetch_add(1, std::memory_order_relaxed) + 1;
    if (count == 1 || !(count & 511))
        os_log(OS_LOG_DEFAULT, "YUDI_STATE_OMIT kind=%u total=%llu", kind, (unsigned long long)count);
#else
    (void)kind;
#endif
}

@interface XcmRenderEncoder : XcmObject {
@public
    Xm2vRenderEncoder *_handle;
    id _device;
    XcmCommandBuffer *_cmdBuf;
    NSMutableArray *_retained;
    // Same 31 buffer slots as the compute encoder and M2V's argument table.
    // These refer to the current binding. The command buffer separately keeps
    // every previously used resource alive through completion.
    XcmBuffer *_vbufs[31], *_fbufs[31];
    NSUInteger _fragmentOffsets[31];
    // The command buffer retains each encoded sampler until completion.
    Xm2vSampler *_plainSamplers[16];
    BOOL _pipelineSent;
    BOOL _hasPipeline;
    XcmRenderPipeline *_curPso;
    uint32_t _tVbufMask, _tFbufMask, _tFtexMask, _tFsampMask;
    NSUInteger _tFbytesLen;
    uint32_t _tFbytesSlot;
    uint8_t _tFbytesHead[16];
    BOOL _tHasVp, _tHasScissor;
    MTLViewport _tVp;
    MTLScissorRect _tScissor;
@package
    std::unique_ptr<XcmWitnessPass> _compositionWitness;
@private
    XcmTexture *_colorIOSurfaceTextures[8];
    XcmColorStoreState _colorStores[8];
}
- (instancetype)initWithHandle:(Xm2vRenderEncoder *)h device:(id)dev commandBuffer:(XcmCommandBuffer *)cb;
- (void)trackColorIOSurface:(XcmTexture *)texture atIndex:(NSUInteger)index store:(MTLStoreAction)action;
@end

static void xcmReportColorStore(XcmCommandBuffer *cb, XcmTexture *texture, NSUInteger index,
                                const XcmColorStoreState &store, bool ended, bool publish) {
    static const bool enabled = [] {
        const char *value = getenv("YUDI_COLOR_STORE_WITNESS");
        const char *process = getprogname();
        return value && !strcmp(value, "1") && process &&
            (!strcmp(process, "WindowServer") || !strcmp(process, "Safari") ||
             !strcmp(process, "Dock") || !strcmp(process, "com.apple.WebKit.GPU"));
    }();
    static std::atomic<unsigned> reports{0};
    if (!enabled || reports.load(std::memory_order_relaxed) >= 16 ||
        reports.fetch_add(1, std::memory_order_relaxed) >= 16)
        return;
    IOSurfaceRef surface = texture->_iosurface;
    os_log(OS_LOG_DEFAULT,
           "YUDI_COLOR_STORE cb=%{public}p index=%lu sid=%u seed=%u fmt=%#x size=%lux%lu "
           "initial=%llu final=%llu seeded=%d ended=%d writeback=%d",
           (__bridge void *)cb, (unsigned long)index, IOSurfaceGetID(surface), IOSurfaceGetSeed(surface),
           IOSurfaceGetPixelFormat(surface), (unsigned long)texture->_width, (unsigned long)texture->_height,
           (unsigned long long)store.initial, (unsigned long long)store.final,
           texture->_seededIOSurfaceBacking != nil, ended, publish);
}

@implementation XcmRenderEncoder
- (instancetype)initWithHandle:(Xm2vRenderEncoder *)h device:(id)dev commandBuffer:(XcmCommandBuffer *)cb {
    if ((self = [super init])) { _handle = h; _device = dev; _cmdBuf = cb; _retained = [NSMutableArray array]; }
    return self;
}
- (void)dealloc {
    if (_handle) {
        if (_compositionWitness) _compositionWitness->implicitEnd = true;
        [self endEncoding];
    }
}
- (void)trackColorIOSurface:(XcmTexture *)texture atIndex:(NSUInteger)index store:(MTLStoreAction)action {
    _colorIOSurfaceTextures[index] = texture;
    _colorStores[index].begin(action);
}
- (id<MTLDevice>)device { return _device; }
- (void)setRenderPipelineState:(id<MTLRenderPipelineState>)pipelineState {
    if (!_handle) return;
    if (!pipelineState || ![pipelineState isKindOfClass:[XcmRenderPipeline class]] || !((XcmRenderPipeline *)pipelineState)->_handle) {
        _hasPipeline = NO;
        _curPso = nil;
        return;
    }
    if (_hasPipeline && _pipelineSent && _curPso == (id)pipelineState) {
        xcmOmitRenderState(0);
        return;
    }
    _hasPipeline = YES;
    _curPso = (XcmRenderPipeline *)pipelineState;
    [_cmdBuf retainResource:pipelineState];
    bool ok = xm2v_render_encoder_set_pipeline(_handle, _curPso->_handle);
    _pipelineSent = ok;
    if (!ok) fprintf(stderr, "XCM setRenderPipelineState FAILED: %s\n", xm2v_last_error());
}
- (void)setDepthStencilState:(id<MTLDepthStencilState>)depthStencilState {
    if (!_handle) return;
    Xm2vDepthStencil *h = nullptr;
    if (depthStencilState && [(id)depthStencilState isKindOfClass:[XcmDepthStencil class]]) {
        [_cmdBuf retainResource:depthStencilState];
        h = ((XcmDepthStencil *)depthStencilState)->_handle;
    }
    if (xcmTraceOn()) fprintf(stderr, "XCM setDepthStencil(%p)\n", (void *)h);
    xm2v_render_encoder_set_depth_stencil(_handle, h);
}
- (void)setViewport:(MTLViewport)vp {
    if (_handle) {
        if (_tHasVp && !memcmp(&_tVp, &vp, sizeof(MTLViewport))) {
            xcmOmitRenderState(1);
            return;
        }
        const bool accepted = xm2v_render_encoder_set_viewport(_handle, vp.originX, vp.originY, vp.width, vp.height, vp.znear, vp.zfar);
        _tHasVp = accepted;
        _tVp = vp;
        if (_compositionWitness && accepted) _compositionWitness->viewports(&vp, 1);
    }
}
- (void)setScissorRect:(MTLScissorRect)r {
    if (_handle) {
        if (_tHasScissor && !memcmp(&_tScissor, &r, sizeof(MTLScissorRect))) {
            xcmOmitRenderState(2);
            return;
        }
        const bool accepted = xm2v_render_encoder_set_scissor(_handle, r.x, r.y, r.width, r.height);
        _tHasScissor = accepted;
        _tScissor = r;
        if (_compositionWitness && accepted) _compositionWitness->scissors(&r, 1);
    }
}
- (void)setCullMode:(MTLCullMode)cullMode {
    if (!_handle) return;
    if (xcmTraceOn()) fprintf(stderr, "XCM setCullMode(%lu)\n", (unsigned long)cullMode);
    xm2v_render_encoder_set_cull_mode(_handle, (uint64_t)cullMode);
}
- (void)setFrontFacingWinding:(MTLWinding)winding {
    if (_handle) xm2v_render_encoder_set_front_facing_winding(_handle, (uint64_t)winding);
}
- (void)setVertexBuffer:(id<MTLBuffer>)buffer offset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (!_handle) return;
    XcmBuffer *bound = index < 31 ? _vbufs[index] : nil;
    if ((id)buffer != bound) {
        bound = [(id)buffer isKindOfClass:[XcmBuffer class]] ? (XcmBuffer *)buffer : nil;
        if (bound) [_cmdBuf retainResource:bound];
        if (index < 31) _vbufs[index] = bound;
    }
    Xm2vBuffer *bh = bound ? bound->_handle : nullptr;
    if (xcmTraceOn() && index < 32) { if (bh) _tVbufMask |= (1u << index); else _tVbufMask &= ~(1u << index); }
    xm2v_render_encoder_set_vertex_buffer(_handle, bh, offset, (uint32_t)index);
}
- (void)setVertexBytes:(const void *)bytes length:(NSUInteger)length atIndex:(NSUInteger)index {
    if (xcmTraceOn() && index < 32) _tVbufMask |= (1u << index);
    if (_handle && xm2v_render_encoder_set_vertex_bytes(_handle, bytes, length, (uint32_t)index)
        && index < 31) _vbufs[index] = nil;
}
- (void)setVertexTexture:(id<MTLTexture>)texture atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vTexture *th = nullptr;
    if (texture && [texture isKindOfClass:[XcmTexture class]]) {
        [_cmdBuf retainResource:texture];
        [(XcmTexture *)texture syncFromIOSurfaceIfNeeded];
        th = ((XcmTexture *)texture)->_handle;
    }
    xm2v_render_encoder_set_vertex_texture(_handle, th, (uint32_t)index);
}
- (void)setVertexSamplerState:(id<MTLSamplerState>)sampler atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vSampler *sh = nullptr;
    if (sampler && [(id)sampler isKindOfClass:[XcmSampler class]]) {
        [_cmdBuf retainResource:sampler];
        sh = ((XcmSampler *)sampler)->_handle;
    }
    xm2v_render_encoder_set_vertex_sampler(_handle, sh, (uint32_t)index);
}
- (void)setFragmentBuffer:(id<MTLBuffer>)buffer offset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (!_handle) return;
    XcmBuffer *bound = index < 31 ? _fbufs[index] : nil;
    if (bound && (id)buffer == bound && offset == _fragmentOffsets[index] && offset < bound->_length) {
        xcmOmitRenderState(3);
        return;
    }
    if ((id)buffer != bound) {
        bound = [(id)buffer isKindOfClass:[XcmBuffer class]] ? (XcmBuffer *)buffer : nil;
        if (bound) [_cmdBuf retainResource:bound];
        if (index < 31) _fbufs[index] = bound;
    }
    Xm2vBuffer *bh = bound ? bound->_handle : nullptr;
    if (xcmTraceOn() && index < 32) { if (bh) _tFbufMask |= (1u << index); else _tFbufMask &= ~(1u << index); }
    const bool ok = xm2v_render_encoder_set_fragment_buffer(_handle, bh, offset, (uint32_t)index);
    if (index < 31) _fragmentOffsets[index] = ok && bh ? offset : NSUIntegerMax;
    if (!ok)
        fprintf(stderr, "XCM setFragmentBuffer(%lu) FAILED: %s\n", (unsigned long)index, xm2v_last_error());
}
- (void)setFragmentBytes:(const void *)bytes length:(NSUInteger)length atIndex:(NSUInteger)index {
    if (xcmTraceOn()) {
        if (index < 32) _tFbufMask |= (1u << index);
        _tFbytesSlot = (uint32_t)index;
        _tFbytesLen = length;
        memset(_tFbytesHead, 0, sizeof(_tFbytesHead));
        if (bytes && length) memcpy(_tFbytesHead, bytes, length < 16 ? length : 16);
    }
    if (_handle && xm2v_render_encoder_set_fragment_bytes(_handle, bytes, length, (uint32_t)index)
        && index < 31) _fbufs[index] = nil;
}
- (void)setFragmentTexture:(id<MTLTexture>)texture atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vTexture *th = nullptr;
    if (texture && [texture isKindOfClass:[XcmTexture class]]) {
        [_cmdBuf retainResource:texture];
#ifdef XCM_WINDOW_HANDOFF
        if (XcmTexture *sample = xcmWindowFragment((XcmTexture *)texture)) {
            if (sample != (XcmTexture *)texture) [_cmdBuf retainResource:sample];
            th = sample->_handle;
        } else
#endif
        {
            [(XcmTexture *)texture syncFromIOSurfaceIfNeeded];
            th = ((XcmTexture *)texture)->_handle;
        }
    }
    if (xcmTraceOn() && index < 32) { if (th) _tFtexMask |= (1u << index); else _tFtexMask &= ~(1u << index); }
    const bool accepted = xm2v_render_encoder_set_fragment_texture(_handle, th, (uint32_t)index);
    if (_compositionWitness && accepted) _compositionWitness->fragment(index, th ? texture : nil);
    if (!accepted)
        fprintf(stderr, "XCM setFragmentTexture(%lu) FAILED: %s\n", (unsigned long)index, xm2v_last_error());
}
- (void)setFragmentTextures:(const id<MTLTexture> *)textures withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setFragmentTexture:textures[i] atIndex:range.location + i];
}
- (void)setFragmentSamplerState:(id<MTLSamplerState>)sampler atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vSampler *sh = nullptr;
    if (sampler && [(id)sampler isKindOfClass:[XcmSampler class]]) {
        [_cmdBuf retainResource:sampler];
        sh = ((XcmSampler *)sampler)->_handle;
    }
    if (xcmTraceOn() && index < 32) { if (sh) _tFsampMask |= (1u << index); else _tFsampMask &= ~(1u << index); }
    if (sh && index < 16 && sh == _plainSamplers[index]) {
        xcmOmitRenderState(4);
        return;
    }
    const bool ok = xm2v_render_encoder_set_fragment_sampler(_handle, sh, (uint32_t)index);
    if (index < 16) _plainSamplers[index] = ok ? sh : nullptr;
}
- (void)setFragmentSamplerStates:(const id<MTLSamplerState> *)samplers withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++)
        [self setFragmentSamplerState:samplers[i] atIndex:range.location + i];
}
- (void)setFragmentTexture:(id<MTLTexture>)texture atTextureIndex:(NSUInteger)texIdx
              samplerState:(id<MTLSamplerState>)sampler atSamplerIndex:(NSUInteger)sampIdx {
    [self setFragmentTexture:texture atIndex:texIdx];
    [self setFragmentSamplerState:sampler atIndex:sampIdx];
}
- (void)setFragmentSamplerState:(id<MTLSamplerState>)sampler lodMinClamp:(float)lodMin lodMaxClamp:(float)lodMax atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vSampler *sh = nullptr;
    if (sampler && [(id)sampler isKindOfClass:[XcmSampler class]]) {
        [_cmdBuf retainResource:sampler];
        sh = ((XcmSampler *)sampler)->_handle;
    }
    if (xcmTraceOn() && index < 32) { if (sh) _tFsampMask |= (1u << index); else _tFsampMask &= ~(1u << index); }
    if (index < 16) _plainSamplers[index] = nullptr;
    xm2v_render_encoder_set_fragment_sampler_lod(_handle, sh, lodMin, lodMax, (uint32_t)index);
}
- (void)setVertexSamplerState:(id<MTLSamplerState>)sampler lodMinClamp:(float)lodMin lodMaxClamp:(float)lodMax atIndex:(NSUInteger)index {
    if (!_handle) return;
    Xm2vSampler *sh = nullptr;
    if (sampler && [(id)sampler isKindOfClass:[XcmSampler class]]) {
        [_cmdBuf retainResource:sampler];
        sh = ((XcmSampler *)sampler)->_handle;
    }
    xm2v_render_encoder_set_vertex_sampler_lod(_handle, sh, lodMin, lodMax, (uint32_t)index);
}
- (void)setFragmentTexture:(id<MTLTexture>)texture atTextureIndex:(NSUInteger)texIdx
              samplerState:(id<MTLSamplerState>)sampler lodMinClamp:(float)lodMin lodMaxClamp:(float)lodMax
            atSamplerIndex:(NSUInteger)sampIdx {
    [self setFragmentTexture:texture atIndex:texIdx];
    [self setFragmentSamplerState:sampler lodMinClamp:lodMin lodMaxClamp:lodMax atIndex:sampIdx];
}
- (void)setVertexTexture:(id<MTLTexture>)texture atTextureIndex:(NSUInteger)texIdx
            samplerState:(id<MTLSamplerState>)sampler atSamplerIndex:(NSUInteger)sampIdx {
    [self setVertexTexture:texture atIndex:texIdx];
    [self setVertexSamplerState:sampler atIndex:sampIdx];
}
- (void)setVertexTexture:(id<MTLTexture>)texture atTextureIndex:(NSUInteger)texIdx
            samplerState:(id<MTLSamplerState>)sampler lodMinClamp:(float)lodMin lodMaxClamp:(float)lodMax
          atSamplerIndex:(NSUInteger)sampIdx {
    [self setVertexTexture:texture atIndex:texIdx];
    [self setVertexSamplerState:sampler lodMinClamp:lodMin lodMaxClamp:lodMax atIndex:sampIdx];
}
- (void)setVertexBufferOffset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (!_handle || index >= 31 || !_vbufs[index]) return;
    xm2v_render_encoder_set_vertex_buffer(_handle, _vbufs[index]->_handle, offset, (uint32_t)index);
}
- (void)setFragmentBufferOffset:(NSUInteger)offset atIndex:(NSUInteger)index {
    if (!_handle || index >= 31 || !_fbufs[index]) return;
    if (offset == _fragmentOffsets[index] && offset < _fbufs[index]->_length) {
        xcmOmitRenderState(3);
        return;
    }
    const bool ok = xm2v_render_encoder_set_fragment_buffer(_handle, _fbufs[index]->_handle, offset, (uint32_t)index);
    _fragmentOffsets[index] = ok && _fbufs[index]->_handle ? offset : NSUIntegerMax;
    if (!ok)
        fprintf(stderr, "XCM setFragmentBuffer(%lu) FAILED: %s\n", (unsigned long)index, xm2v_last_error());
}
- (void)setVertexBuffers:(const id<MTLBuffer> *)buffers offsets:(const NSUInteger *)offsets withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++) [self setVertexBuffer:buffers[i] offset:offsets[i] atIndex:range.location + i];
}
- (void)setFragmentBuffers:(const id<MTLBuffer> *)buffers offsets:(const NSUInteger *)offsets withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++) [self setFragmentBuffer:buffers[i] offset:offsets[i] atIndex:range.location + i];
}
- (void)setVertexTextures:(const id<MTLTexture> *)textures withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++) [self setVertexTexture:textures[i] atIndex:range.location + i];
}
- (void)setVertexSamplerStates:(const id<MTLSamplerState> *)samplers withRange:(NSRange)range {
    for (NSUInteger i = 0; i < range.length; i++) [self setVertexSamplerState:samplers[i] atIndex:range.location + i];
}
- (void)setViewports:(const MTLViewport *)viewports count:(NSUInteger)count {
    if (!_handle || !viewports || count == 0 || count > XM2V_MAX_VIEWPORTS) return;
    if (count == 1) {
        [self setViewport:viewports[0]];
        return;
    }
    Xm2vViewport converted[XM2V_MAX_VIEWPORTS];
    for (NSUInteger index = 0; index < count; ++index) {
        const auto &viewport = viewports[index];
        converted[index] = {viewport.originX, viewport.originY, viewport.width,
                            viewport.height, viewport.znear, viewport.zfar};
    }
    _tHasVp = NO; // A multi-rectangle call replaces the scalar state.
    if (!xm2v_render_encoder_set_viewports(_handle, converted, count)) {
        fprintf(stderr, "XCM setViewports FAILED: %s\n", xm2v_last_error());
        return;
    }
    if (_compositionWitness) _compositionWitness->viewports(viewports, (unsigned)count);
    static const bool windowServer = strcmp(getprogname(), "WindowServer") == 0;
    static std::atomic<bool> logged{false};
    if (windowServer && !logged.load(std::memory_order_relaxed) &&
        !logged.exchange(true, std::memory_order_relaxed))
        os_log(OS_LOG_DEFAULT, "YUDI_RENDER_ARRAY op=viewports count=%lu", (unsigned long)count);
}
- (void)setScissorRects:(const MTLScissorRect *)rects count:(NSUInteger)count {
    if (!_handle || !rects || count == 0 || count > XM2V_MAX_VIEWPORTS) return;
    if (count == 1) {
        [self setScissorRect:rects[0]];
        return;
    }
    Xm2vScissorRect converted[XM2V_MAX_VIEWPORTS];
    for (NSUInteger index = 0; index < count; ++index) {
        const auto &rect = rects[index];
        converted[index] = {rect.x, rect.y, rect.width, rect.height};
    }
    _tHasScissor = NO; // A multi-rectangle call replaces the scalar state.
    if (!xm2v_render_encoder_set_scissor_rects(_handle, converted, count)) {
        fprintf(stderr, "XCM setScissorRects FAILED: %s\n", xm2v_last_error());
        return;
    }
    if (_compositionWitness) _compositionWitness->scissors(rects, (unsigned)count);
    static const bool windowServer = strcmp(getprogname(), "WindowServer") == 0;
    static std::atomic<bool> logged{false};
    if (windowServer && !logged.load(std::memory_order_relaxed) &&
        !logged.exchange(true, std::memory_order_relaxed))
        os_log(OS_LOG_DEFAULT, "YUDI_RENDER_ARRAY op=scissors count=%lu", (unsigned long)count);
}
// State the CPU backend keeps at its defaults (fill, clip, bias, blend constant, stencil reference) and residency hints.
- (void)drawPrimitives:(MTLPrimitiveType)primitiveType indirectBuffer:(id<MTLBuffer>)indirectBuffer
  indirectBufferOffset:(NSUInteger)indirectBufferOffset {
    if (!_handle || !_hasPipeline || ![(id)indirectBuffer isKindOfClass:[XcmBuffer class]]) return;
    [_cmdBuf retainResource:indirectBuffer];
    if (!xm2v_render_encoder_draw_primitives_indirect(_handle, (uint64_t)primitiveType, ((XcmBuffer *)indirectBuffer)->_handle,
                                                      indirectBufferOffset))
        fprintf(stderr, "XCM drawPrimitives(indirect) FAILED: %s\n", xm2v_last_error());
}
- (void)drawIndexedPrimitives:(MTLPrimitiveType)primitiveType indexType:(MTLIndexType)indexType
                  indexBuffer:(id<MTLBuffer>)indexBuffer indexBufferOffset:(NSUInteger)indexBufferOffset
               indirectBuffer:(id<MTLBuffer>)indirectBuffer indirectBufferOffset:(NSUInteger)indirectBufferOffset {
    if (!_handle || !_hasPipeline || ![(id)indexBuffer isKindOfClass:[XcmBuffer class]] ||
        ![(id)indirectBuffer isKindOfClass:[XcmBuffer class]]) return;
    [_cmdBuf retainResource:indexBuffer]; [_cmdBuf retainResource:indirectBuffer];
    if (!xm2v_render_encoder_draw_indexed_primitives_indirect(_handle, (uint64_t)primitiveType, (uint64_t)indexType,
            ((XcmBuffer *)indexBuffer)->_handle, indexBufferOffset, ((XcmBuffer *)indirectBuffer)->_handle, indirectBufferOffset))
        fprintf(stderr, "XCM drawIndexedPrimitives(indirect) FAILED: %s\n", xm2v_last_error());
}
- (void)setTriangleFillMode:(MTLTriangleFillMode)mode {
    if (_handle && !xm2v_render_encoder_set_triangle_fill_mode(_handle, (uint64_t)mode))
        fprintf(stderr, "XCM setTriangleFillMode(%lu) FAILED: %s\n", (unsigned long)mode, xm2v_last_error());
}
- (void)setDepthClipMode:(MTLDepthClipMode)mode {
    if (_handle && !xm2v_render_encoder_set_depth_clip_mode(_handle, (uint64_t)mode))
        fprintf(stderr, "XCM setDepthClipMode(%lu) FAILED: %s\n", (unsigned long)mode, xm2v_last_error());
}
- (void)setDepthBias:(float)b slopeScale:(float)s clamp:(float)c {
    if (_handle && !xm2v_render_encoder_set_depth_bias(_handle, b, s, c))
        fprintf(stderr, "XCM setDepthBias FAILED: %s\n", xm2v_last_error());
}
- (void)setBlendColorRed:(float)r green:(float)g blue:(float)b alpha:(float)a {
    if (_handle) xm2v_render_encoder_set_blend_color(_handle, r, g, b, a);
}
- (void)setColorStoreAction:(MTLStoreAction)action atIndex:(NSUInteger)index {
    if (!_handle || index > UINT32_MAX) return;
    const bool accepted = xm2v_render_encoder_set_color_store_action(_handle, (uint64_t)action, (uint32_t)index);
    if (_compositionWitness && accepted && index < 8) _compositionWitness->color[index].late(action);
    if (!accepted)
        fprintf(stderr, "XCM setColorStoreAction FAILED: %s\n", xm2v_last_error());
    if (index < std::size(_colorStores) && _colorIOSurfaceTextures[index])
        _colorStores[index].update(action, accepted);
}
- (void)setDepthStoreAction:(MTLStoreAction)action {
    if (!_handle) return;
    const bool accepted = xm2v_render_encoder_set_depth_store_action(_handle, (uint64_t)action);
    if (_compositionWitness && accepted) _compositionWitness->depth.late(action);
    if (!accepted)
        fprintf(stderr, "XCM setDepthStoreAction FAILED: %s\n", xm2v_last_error());
}
- (void)setStencilStoreAction:(MTLStoreAction)action {
    if (!_handle) return;
    const bool accepted = xm2v_render_encoder_set_stencil_store_action(_handle, (uint64_t)action);
    if (_compositionWitness && accepted) _compositionWitness->stencil.late(action);
    if (!accepted)
        fprintf(stderr, "XCM setStencilStoreAction FAILED: %s\n", xm2v_last_error());
}
- (void)setStencilReferenceValue:(uint32_t)v {
    if (_handle) xm2v_render_encoder_set_stencil_reference_values(_handle, v, v);
}
- (void)setStencilFrontReferenceValue:(uint32_t)f backReferenceValue:(uint32_t)b {
    if (_handle) xm2v_render_encoder_set_stencil_reference_values(_handle, f, b);
}
- (void)setVisibilityResultMode:(MTLVisibilityResultMode)mode offset:(NSUInteger)offset {
    if (_handle && !xm2v_render_encoder_set_visibility_result_mode(_handle, (uint64_t)mode, offset))
        fprintf(stderr, "XCM setVisibilityResultMode(%lu, %lu) FAILED: %s\n", (unsigned long)mode, (unsigned long)offset, xm2v_last_error());
}
- (void)useResource:(id<MTLResource>)r usage:(MTLResourceUsage)u stages:(MTLRenderStages)st {
    if (!_handle || !r) return;
    [_cmdBuf retainResource:r];
    if ([r isKindOfClass:[XcmBuffer class]]) {
        xm2v_render_encoder_use_buffer(_handle, ((XcmBuffer *)r)->_handle, (uint64_t)u, (uint64_t)st);
    } else if ([r isKindOfClass:[XcmTexture class]]) {
        XcmTexture *xt = (XcmTexture *)r;
        if (u & (MTLResourceUsageRead | MTLResourceUsageSample)) [xt syncFromIOSurfaceIfNeeded];
        if ((u & MTLResourceUsageWrite) && xt->_iosurface) [_cmdBuf markDirtyIOSurfaceTexture:xt];
        const bool accepted = xm2v_render_encoder_use_texture(_handle, xt->_handle, (uint64_t)u, (uint64_t)st);
        if (_compositionWitness && accepted && (st & MTLRenderStageFragment) &&
            (u & (MTLResourceUsageRead | MTLResourceUsageSample)))
            _compositionWitness->resource((id<MTLTexture>)xt);
    }
}
- (void)useResource:(id<MTLResource>)r usage:(MTLResourceUsage)u {
    [self useResource:r usage:u stages:(MTLRenderStageVertex | MTLRenderStageFragment)];
}
- (void)useResources:(const id<MTLResource> *)r count:(NSUInteger)n usage:(MTLResourceUsage)u stages:(MTLRenderStages)st {
    for (NSUInteger i = 0; i < n; i++) [self useResource:r[i] usage:u stages:st];
}
- (void)useResources:(const id<MTLResource> *)r count:(NSUInteger)n usage:(MTLResourceUsage)u {
    [self useResources:r count:n usage:u stages:(MTLRenderStageVertex | MTLRenderStageFragment)];
}
- (void)useHeap:(id<MTLHeap>)h { (void)h; }
- (void)useHeap:(id<MTLHeap>)h stages:(MTLRenderStages)st { (void)h; (void)st; }
- (void)useHeaps:(const id<MTLHeap> *)h count:(NSUInteger)n { (void)h; (void)n; }
- (void)useHeaps:(const id<MTLHeap> *)h count:(NSUInteger)n stages:(MTLRenderStages)st { (void)h; (void)n; (void)st; }
- (void)textureBarrier {
    if (!_handle) return;
    const auto scope = MTLBarrierScopeTextures | MTLBarrierScopeRenderTargets;
    const auto after = MTLRenderStageFragment;
    const auto before = MTLRenderStageVertex | MTLRenderStageFragment;
    const bool accepted = xm2v_render_encoder_memory_barrier_scope(_handle, scope, after, before);
    static std::atomic_flag reported = ATOMIC_FLAG_INIT;
    xcmLogRenderBarrier(reported, "texture", accepted, scope, after, before, _curPso ? _curPso->_fName : nil);
}
- (void)memoryBarrierWithScope:(MTLBarrierScope)scope afterStages:(MTLRenderStages)after beforeStages:(MTLRenderStages)before {
    if (!_handle) return;
    const bool accepted = xm2v_render_encoder_memory_barrier_scope(_handle, scope, after, before);
    static std::atomic_flag reported = ATOMIC_FLAG_INIT;
    xcmLogRenderBarrier(reported, "scope", accepted, scope, after, before, _curPso ? _curPso->_fName : nil);
}
- (void)memoryBarrierWithResources:(const id<MTLResource> *)resources count:(NSUInteger)count afterStages:(MTLRenderStages)after beforeStages:(MTLRenderStages)before {
    if (!_handle || !resources || !count) return;
    std::vector<Xm2vRenderBarrierResource> refs;
    refs.reserve(count);
    for (NSUInteger i = 0; i < count; ++i) {
        id<MTLResource> resource = resources[i];
        if ([resource isKindOfClass:[XcmBuffer class]]) {
            auto *buffer = ((XcmBuffer *)resource)->_handle;
            if (buffer) refs.push_back({buffer, nullptr});
        } else if ([resource isKindOfClass:[XcmTexture class]]) {
            auto *texture = ((XcmTexture *)resource)->_handle;
            if (texture) refs.push_back({nullptr, texture});
        }
    }
    if (refs.empty()) return;
    const bool accepted = xm2v_render_encoder_memory_barrier_resources(_handle, refs.data(), refs.size(), after, before);
    static std::atomic_flag reported = ATOMIC_FLAG_INIT;
    xcmLogRenderBarrier(reported, "resources", accepted, refs.size(), after, before, _curPso ? _curPso->_fName : nil);
}
- (void)_traceDraw:(const char *)kind prim:(MTLPrimitiveType)prim start:(NSUInteger)start count:(NSUInteger)count inst:(NSUInteger)inst {
    if (!xcmTraceOn()) return;
    char fbHex[40] = "-";
    if (_tFbytesLen > 0) {
        size_t n = _tFbytesLen < 16 ? _tFbytesLen : 16;
        char *p = fbHex;
        for (size_t i = 0; i < n; i++) p += snprintf(p, 4, "%02x", _tFbytesHead[i]);
    }
    fprintf(stderr, "XCM %s(prim=%lu start=%lu cnt=%lu inst=%lu pso=%s/%s blend=%d mask=0x%llx vb=0x%x fb=0x%x ft=0x%x fs=0x%x fbytes[%u]=%lu:%s vp=%.0f,%.0f,%.0fx%.0f sc=%lu,%lu,%lux%lu)\n",
            kind, (unsigned long)prim, (unsigned long)start, (unsigned long)count, (unsigned long)inst,
            _curPso && _curPso->_vName ? _curPso->_vName.UTF8String : "?",
            _curPso && _curPso->_fName ? _curPso->_fName.UTF8String : "?",
            _curPso ? (int)_curPso->_blendEnabled : -1,
            _curPso ? (unsigned long long)_curPso->_writeMask : 0ull,
            _tVbufMask, _tFbufMask, _tFtexMask, _tFsampMask,
            _tFbytesSlot, (unsigned long)_tFbytesLen, fbHex,
            _tHasVp ? _tVp.originX : -1.0, _tHasVp ? _tVp.originY : -1.0,
            _tHasVp ? _tVp.width : 0.0, _tHasVp ? _tVp.height : 0.0,
            _tHasScissor ? (unsigned long)_tScissor.x : 0ul,
            _tHasScissor ? (unsigned long)_tScissor.y : 0ul,
            _tHasScissor ? (unsigned long)_tScissor.width : 0ul,
            _tHasScissor ? (unsigned long)_tScissor.height : 0ul);
}
- (void)drawPrimitives:(MTLPrimitiveType)primitiveType vertexStart:(NSUInteger)vertexStart
           vertexCount:(NSUInteger)vertexCount instanceCount:(NSUInteger)instanceCount
          baseInstance:(NSUInteger)baseInstance {
    if (_handle && _hasPipeline) {
        [self _traceDraw:"draw" prim:primitiveType start:vertexStart count:vertexCount inst:instanceCount];
        bool ok = xm2v_render_encoder_draw_primitives(_handle, (uint64_t)primitiveType, vertexStart, vertexCount, instanceCount, baseInstance);
        if (_compositionWitness) _compositionWitness->draw(ok, _curPso);
        if (!ok) fprintf(stderr, "XCM drawPrimitives FAILED: %s\n", xm2v_last_error());
    }
}
- (void)drawPrimitives:(MTLPrimitiveType)primitiveType vertexStart:(NSUInteger)vertexStart vertexCount:(NSUInteger)vertexCount {
    [self drawPrimitives:primitiveType vertexStart:vertexStart vertexCount:vertexCount instanceCount:1 baseInstance:0];
}
- (void)drawIndexedPrimitives:(MTLPrimitiveType)primitiveType indexCount:(NSUInteger)indexCount
                    indexType:(MTLIndexType)indexType indexBuffer:(id<MTLBuffer>)indexBuffer
            indexBufferOffset:(NSUInteger)indexBufferOffset instanceCount:(NSUInteger)instanceCount
                   baseVertex:(NSInteger)baseVertex baseInstance:(NSUInteger)baseInstance {
    if (!_handle || !_hasPipeline || !indexBuffer || ![(id)indexBuffer isKindOfClass:[XcmBuffer class]]) return;
    [self _traceDraw:"drawIdx" prim:primitiveType start:indexBufferOffset count:indexCount inst:instanceCount];
    [_cmdBuf retainResource:indexBuffer];
    bool ok = xm2v_render_encoder_draw_indexed_primitives(_handle, (uint64_t)primitiveType, indexCount, (uint64_t)indexType,
        ((XcmBuffer *)indexBuffer)->_handle, indexBufferOffset, instanceCount, baseVertex, baseInstance);
    if (_compositionWitness) _compositionWitness->draw(ok, _curPso);
    if (!ok) fprintf(stderr, "XCM drawIndexedPrimitives FAILED: %s\n", xm2v_last_error());
}
- (void)drawIndexedPrimitives:(MTLPrimitiveType)primitiveType indexCount:(NSUInteger)indexCount
                    indexType:(MTLIndexType)indexType indexBuffer:(id<MTLBuffer>)indexBuffer
            indexBufferOffset:(NSUInteger)indexBufferOffset {
    [self drawIndexedPrimitives:primitiveType indexCount:indexCount indexType:indexType
                    indexBuffer:indexBuffer indexBufferOffset:indexBufferOffset
                  instanceCount:1 baseVertex:0 baseInstance:0];
}
- (void)drawIndexedPrimitives:(MTLPrimitiveType)primitiveType indexCount:(NSUInteger)indexCount
                    indexType:(MTLIndexType)indexType indexBuffer:(id<MTLBuffer>)indexBuffer
            indexBufferOffset:(NSUInteger)indexBufferOffset instanceCount:(NSUInteger)instanceCount {
    [self drawIndexedPrimitives:primitiveType indexCount:indexCount indexType:indexType
                    indexBuffer:indexBuffer indexBufferOffset:indexBufferOffset
                  instanceCount:instanceCount baseVertex:0 baseInstance:0];
}
- (void)drawPrimitives:(MTLPrimitiveType)primitiveType vertexStart:(NSUInteger)vertexStart
           vertexCount:(NSUInteger)vertexCount instanceCount:(NSUInteger)instanceCount {
    [self drawPrimitives:primitiveType vertexStart:vertexStart vertexCount:vertexCount instanceCount:instanceCount baseInstance:0];
}
- (void)updateFence:(id<MTLFence>)fence afterStages:(MTLRenderStages)stages {
    if (!_handle || !fence || ![(id)fence isKindOfClass:[XcmFence class]]) return;
    [_cmdBuf retainResource:fence];
    xm2v_render_encoder_update_fence(_handle, ((XcmFence *)fence)->_handle, (uint64_t)stages);
}
- (void)waitForFence:(id<MTLFence>)fence beforeStages:(MTLRenderStages)stages {
    if (!_handle || !fence || ![(id)fence isKindOfClass:[XcmFence class]]) return;
    [_cmdBuf retainResource:fence];
    xm2v_render_encoder_wait_fence(_handle, ((XcmFence *)fence)->_handle, (uint64_t)stages);
}
- (void)endEncoding {
    if (_handle) {
        const bool ok = xm2v_render_encoder_end(_handle);
        _handle = nullptr;
        if (!ok) fprintf(stderr, "XCM render endEncoding FAILED: %s\n", xm2v_last_error());
        for (NSUInteger index = 0; index < std::size(_colorStores); ++index) {
            XcmTexture *texture = _colorIOSurfaceTextures[index];
            if (!texture) continue;
            const XcmColorStoreState &store = _colorStores[index];
            const bool publish = store.admitsWriteback(ok, MTLStoreActionDontCare);
            if (_compositionWitness) _compositionWitness->color[index].writebackClaim = publish;
            if (publish)
                [_cmdBuf markDirtyIOSurfaceTexture:texture];
            if (store.transitioned)
                xcmReportColorStore(_cmdBuf, texture, index, store, ok, publish);
            _colorIOSurfaceTextures[index] = nil;
        }
        if (_compositionWitness)
            _compositionWitness->report(_compositionWitness->implicitEnd ? "implicit-end" : "end", ok);
    }
    [_retained removeAllObjects];
}
- (void)pushDebugGroup:(NSString *)string { (void)string; }
- (void)popDebugGroup {}
- (void)insertDebugSignpost:(NSString *)string { (void)string; }
@end

@interface XcmBlitEncoder : XcmObject {
@public
    Xm2vBlitEncoder *_handle;
    id _device;
    XcmCommandBuffer *_cmdBuf;
    NSMutableArray *_retained;
}
- (instancetype)initWithHandle:(Xm2vBlitEncoder *)h device:(id)dev commandBuffer:(XcmCommandBuffer *)cb;
@end

@implementation XcmBlitEncoder
- (instancetype)initWithHandle:(Xm2vBlitEncoder *)h device:(id)dev commandBuffer:(XcmCommandBuffer *)cb {
    if ((self = [super init])) { _handle = h; _device = dev; _cmdBuf = cb; _retained = [NSMutableArray array]; }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_blit_encoder_end(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
- (void)copyFromBuffer:(id<MTLBuffer>)src sourceOffset:(NSUInteger)srcOff
              toBuffer:(id<MTLBuffer>)dst destinationOffset:(NSUInteger)dstOff size:(NSUInteger)size {
    if (!_handle || !src || !dst || ![(id)src isKindOfClass:[XcmBuffer class]] || ![(id)dst isKindOfClass:[XcmBuffer class]]) return;
    [_cmdBuf retainResource:src]; [_cmdBuf retainResource:dst];
    xm2v_blit_encoder_copy_buffer_to_buffer(_handle, ((XcmBuffer *)src)->_handle, srcOff, ((XcmBuffer *)dst)->_handle, dstOff, size);
}
- (void)copyFromBuffer:(id<MTLBuffer>)src sourceOffset:(NSUInteger)srcOff
     sourceBytesPerRow:(NSUInteger)bpr sourceBytesPerImage:(NSUInteger)bpi
            sourceSize:(MTLSize)sz toTexture:(id<MTLTexture>)dst
      destinationSlice:(NSUInteger)slice destinationLevel:(NSUInteger)level destinationOrigin:(MTLOrigin)origin {
    if (!_handle || !src || !dst || ![(id)src isKindOfClass:[XcmBuffer class]] || ![(id)dst isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:src]; [_cmdBuf retainResource:dst];
    XcmTexture *target = (XcmTexture *)dst;
    const bool writesIOSurface = target->_iosurface && slice == 0 && level == 0;
    if (writesIOSurface && ![_cmdBuf preparePartialIOSurfaceBlitTo:target origin:origin size:sz]) return;
    const bool copied = xm2v_blit_encoder_copy_buffer_to_texture(_handle, ((XcmBuffer *)src)->_handle, srcOff, bpr, bpi,
        sz.width, sz.height, sz.depth, target->_handle, slice, level, origin.x, origin.y, origin.z);
    if (copied && writesIOSurface) [_cmdBuf markDirtyIOSurfaceTexture:target];
}
- (void)copyFromTexture:(id<MTLTexture>)src sourceSlice:(NSUInteger)slice sourceLevel:(NSUInteger)level
           sourceOrigin:(MTLOrigin)origin sourceSize:(MTLSize)sz toBuffer:(id<MTLBuffer>)dst
      destinationOffset:(NSUInteger)dstOff destinationBytesPerRow:(NSUInteger)bpr destinationBytesPerImage:(NSUInteger)bpi {
    if (!_handle || !src || !dst || ![(id)src isKindOfClass:[XcmTexture class]] || ![(id)dst isKindOfClass:[XcmBuffer class]]) return;
    [_cmdBuf retainResource:src]; [_cmdBuf retainResource:dst];
    if (![(XcmTexture *)src prepareIOSurfaceRead]) return;
    xm2v_blit_encoder_copy_texture_to_buffer(_handle, ((XcmTexture *)src)->_handle, slice, level,
        origin.x, origin.y, origin.z, sz.width, sz.height, sz.depth, ((XcmBuffer *)dst)->_handle, dstOff, bpr, bpi);
}
- (void)copyFromTexture:(id<MTLTexture>)src sourceSlice:(NSUInteger)ss sourceLevel:(NSUInteger)sl
           sourceOrigin:(MTLOrigin)so sourceSize:(MTLSize)sz toTexture:(id<MTLTexture>)dst
       destinationSlice:(NSUInteger)ds destinationLevel:(NSUInteger)dl destinationOrigin:(MTLOrigin)do_ {
    if (!_handle || !src || !dst || ![(id)src isKindOfClass:[XcmTexture class]] || ![(id)dst isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:src]; [_cmdBuf retainResource:dst];
    if (![(XcmTexture *)src prepareIOSurfaceRead]) return;
    XcmTexture *target = (XcmTexture *)dst;
    const bool writesIOSurface = target->_iosurface && ds == 0 && dl == 0;
    if (writesIOSurface && ![_cmdBuf preparePartialIOSurfaceBlitTo:target origin:do_ size:sz]) return;
    const bool copied = xm2v_blit_encoder_copy_texture_to_texture(_handle, ((XcmTexture *)src)->_handle, ss, sl,
        so.x, so.y, so.z, sz.width, sz.height, sz.depth, target->_handle, ds, dl, do_.x, do_.y, do_.z);
    if (copied && writesIOSurface) [_cmdBuf markDirtyIOSurfaceTexture:target];
}
- (void)fillBuffer:(id<MTLBuffer>)buffer range:(NSRange)range value:(uint8_t)value {
    if (!_handle || !buffer || ![(id)buffer isKindOfClass:[XcmBuffer class]]) return;
    [_cmdBuf retainResource:buffer];
    xm2v_blit_encoder_fill_buffer(_handle, ((XcmBuffer *)buffer)->_handle, range.location, range.length, value);
}
- (void)copyFromTexture:(id<MTLTexture>)src toTexture:(id<MTLTexture>)dst {
    if (!_handle || ![(id)src isKindOfClass:[XcmTexture class]] || ![(id)dst isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:src]; [_cmdBuf retainResource:dst];
    if (![(XcmTexture *)src prepareIOSurfaceRead]) return;
    XcmTexture *target = (XcmTexture *)dst;
    const bool writesIOSurface = target->_iosurface;
    const bool copied = xm2v_blit_encoder_copy_texture(_handle, ((XcmTexture *)src)->_handle, ((XcmTexture *)dst)->_handle);
    if (copied && writesIOSurface) [_cmdBuf markDirtyIOSurfaceTexture:target];
}
- (void)copyFromTexture:(id<MTLTexture>)src sourceSlice:(NSUInteger)ss sourceLevel:(NSUInteger)sl
              toTexture:(id<MTLTexture>)dst destinationSlice:(NSUInteger)ds destinationLevel:(NSUInteger)dl
             sliceCount:(NSUInteger)sliceCount levelCount:(NSUInteger)levelCount {
    if (!_handle || ![(id)src isKindOfClass:[XcmTexture class]] || ![(id)dst isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:src]; [_cmdBuf retainResource:dst];
    if (![(XcmTexture *)src prepareIOSurfaceRead]) return;
    XcmTexture *target = (XcmTexture *)dst;
    const bool writesIOSurface = target->_iosurface && ds == 0 && dl == 0;
    const bool copied = xm2v_blit_encoder_copy_texture_slices(_handle, ((XcmTexture *)src)->_handle, ss, sl, ((XcmTexture *)dst)->_handle, ds, dl,
        sliceCount, levelCount);
    if (copied && writesIOSurface) [_cmdBuf markDirtyIOSurfaceTexture:target];
}
- (void)optimizeContentsForGPUAccess:(id<MTLTexture>)texture {
    if (!_handle || !texture || ![(id)texture isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:texture];
    xm2v_blit_encoder_optimize_contents(_handle, ((XcmTexture *)texture)->_handle, true);
}
- (void)optimizeContentsForGPUAccess:(id<MTLTexture>)texture slice:(NSUInteger)slice level:(NSUInteger)level {
    if (!_handle || !texture || ![(id)texture isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:texture];
    xm2v_blit_encoder_optimize_contents_slice_level(_handle, ((XcmTexture *)texture)->_handle, slice, level, true);
}
- (void)optimizeContentsForCPUAccess:(id<MTLTexture>)texture {
    if (!_handle || !texture || ![(id)texture isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:texture];
    xm2v_blit_encoder_optimize_contents(_handle, ((XcmTexture *)texture)->_handle, false);
}
- (void)optimizeContentsForCPUAccess:(id<MTLTexture>)texture slice:(NSUInteger)slice level:(NSUInteger)level {
    if (!_handle || !texture || ![(id)texture isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:texture];
    xm2v_blit_encoder_optimize_contents_slice_level(_handle, ((XcmTexture *)texture)->_handle, slice, level, false);
}
- (void)synchronizeTexture:(id<MTLTexture>)texture slice:(NSUInteger)slice level:(NSUInteger)level {
    if (!_handle || !texture || ![(id)texture isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:texture];
    xm2v_blit_encoder_synchronize_texture_slice_level(_handle, ((XcmTexture *)texture)->_handle, slice, level);
}
- (void)generateMipmapsForTexture:(id<MTLTexture>)texture {
    if (!_handle || !texture || ![(id)texture isKindOfClass:[XcmTexture class]]) return;
    [_cmdBuf retainResource:texture];
    xm2v_blit_encoder_generate_mipmaps(_handle, ((XcmTexture *)texture)->_handle);
}
- (void)synchronizeResource:(id<MTLResource>)resource {
    if (!_handle || !resource) return;
    [_cmdBuf retainResource:resource];
    if ([resource isKindOfClass:[XcmBuffer class]])
        xm2v_blit_encoder_synchronize_buffer(_handle, ((XcmBuffer *)resource)->_handle);
    else if ([resource isKindOfClass:[XcmTexture class]])
        xm2v_blit_encoder_synchronize_texture(_handle, ((XcmTexture *)resource)->_handle);
}
- (void)updateFence:(id<MTLFence>)fence {
    if (!_handle || !fence || ![(id)fence isKindOfClass:[XcmFence class]]) return;
    [_cmdBuf retainResource:fence];
    xm2v_blit_encoder_update_fence(_handle, ((XcmFence *)fence)->_handle);
}
- (void)waitForFence:(id<MTLFence>)fence {
    if (!_handle || !fence || ![(id)fence isKindOfClass:[XcmFence class]]) return;
    [_cmdBuf retainResource:fence];
    xm2v_blit_encoder_wait_fence(_handle, ((XcmFence *)fence)->_handle);
}
- (void)endEncoding {
    if (_handle) { xm2v_blit_encoder_end(_handle); _handle = nullptr; }
    [_retained removeAllObjects];
}
- (void)pushDebugGroup:(NSString *)string { (void)string; }
- (void)popDebugGroup {}
- (void)insertDebugSignpost:(NSString *)string { (void)string; }
@end

/* ======================== CommandBuffer & Queue ======================== */

static void xcmRunCommandCallback(void *context) {
    @autoreleasepool {
        dispatch_block_t callback = (__bridge dispatch_block_t)context;
        callback();
    }
}

static void xcmReleaseCommandCallback(void *context) {
    (void)(__bridge_transfer dispatch_block_t)context;
}

static dispatch_queue_t xcmCommandBufferWaitQueue() {
    static dispatch_queue_t queue;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ queue = dispatch_queue_create("xcm.cb.wait", DISPATCH_QUEUE_CONCURRENT); });
    return queue;
}

#ifdef XR_RING
extern "C" bool xr_commit_notify(Xm2vCommandBuffer *, bool,
                                 void (*)(void *, uint32_t), void *);
typedef void (^XcmRemoteUpdate)(uint32_t);

// The transport flusher has to keep consuming replies even while a user
// block calls waitUntilCompleted. It only enqueues onto dispatch queues.
static void xcmEnqueueRemote(void *context, uint32_t status) {
    @autoreleasepool {
        XcmRemoteUpdate update = (__bridge XcmRemoteUpdate)context;
        update(status);
        if (status >= MTLCommandBufferStatusCompleted) CFRelease(context);
    }
}
#endif

static bool xcmIsAbandonedRenderError(const char *error) {
    // The pinned runtime formats its typed EncoderAbandoned refusal this way.
    return error && strcmp(error, "render_command_encoder: Invalid(Invalid { call: "
                                  "\"render_command_encoder\", problem: EncoderAbandoned })") == 0;
}

@implementation XcmCommandBuffer
- (instancetype)initWithHandle:(Xm2vCommandBuffer *)h device:(id)dev queue:(id)q {
    if ((self = [super init])) {
        _handle = h;
        _device = dev;
        _queue = q;
#ifdef XR_RING
        _remoteScheduled.store(false, std::memory_order_relaxed);
#endif
        _scheduledHandlers = [NSMutableArray array];
        _completedHandlers = [NSMutableArray array];
        _dirtyIOSurfaceTextures = [NSMutableArray array];
        _compositionWitnessID.store(0, std::memory_order_relaxed);
        _retainedResources = [NSMutableArray array];
        _handlersGroup = dispatch_group_create();
    }
    return self;
}
- (void)dealloc { if (_handle) { xm2v_command_buffer_release(_handle); _handle = nullptr; } }
- (void)retainResource:(id)obj {
    if (!obj) return;
    @synchronized(self) {
        if (!_retainedReleased) [_retainedResources addObject:obj];
    }
}
- (BOOL)preparePartialIOSurfaceBlitTo:(XcmTexture *)texture origin:(MTLOrigin)origin size:(MTLSize)size {
    if (![texture hasPartialIOSurfaceBlitAtOrigin:origin size:size]) return YES;
    @synchronized(self) {
        if ([_dirtyIOSurfaceTextures containsObject:texture]) return YES;
    }
    [texture syncFromIOSurfaceIfNeeded];
    @synchronized(texture) {
        return [texture isIOSurfaceFreshAtSeed:IOSurfaceGetSeed(texture->_iosurface)
                                    generation:xcmIOSurfaceRecoveryGeneration()];
    }
}
- (void)markDirtyIOSurfaceTexture:(XcmTexture *)tex {
    if (!tex || !tex->_iosurface) return;
    @synchronized(self) {
        if (tex->_seededIOSurfaceBacking) {
            _writesSeededIOSurface = YES;
        } else if (!_iosurfaceFlushed && ![_dirtyIOSurfaceTextures containsObject:tex]) {
            [_dirtyIOSurfaceTextures addObject:tex];
        }
    }
}
- (id<MTLDevice>)device { return _device; }
- (id<MTLCommandQueue>)commandQueue { return _queue; }
- (BOOL)retainedReferences { return YES; }
- (NSUInteger)protectionOptions { return _protectionOptions; }
- (void)setProtectionOptions:(NSUInteger)opts { _protectionOptions = opts; }
- (CFTimeInterval)GPUStartTime { return 0.0; }
- (CFTimeInterval)GPUEndTime { return 0.0; }
- (CFTimeInterval)kernelStartTime { return 0.0; }
- (CFTimeInterval)kernelEndTime { return 0.0; }
- (MTLCommandBufferStatus)status {
    @synchronized(self) {
        if (_seededCommitError || _abandonedRenderError) return MTLCommandBufferStatusError;
    }
    return _handle ? (MTLCommandBufferStatus)xm2v_command_buffer_status(_handle) : MTLCommandBufferStatusError;
}
- (NSError *)error {
    @synchronized(self) {
        if (_seededCommitError) return _seededCommitError;
        if (_abandonedRenderError) return _abandonedRenderError;
    }
    if (self.status == MTLCommandBufferStatusError) {
        const NSInteger nativeCode = _handle ? (NSInteger)xm2v_command_buffer_error_code(_handle) : 0;
        const NSInteger code = nativeCode != 0 ? nativeCode : MTLCommandBufferErrorInternal;
        char buf[512] = {};
        if (_handle && xm2v_command_buffer_error(_handle, buf, sizeof(buf)) > 0) {
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: command buffer error (cb=%p): %{public}s", (__bridge void *)self, buf);
            return xcmError(MTLCommandBufferErrorDomain, code, buf);
        }
        return xcmError(MTLCommandBufferErrorDomain, code, "Command buffer failed");
    }
    return nil;
}
- (void)enqueue {}
- (void)addScheduledHandler:(MTLCommandBufferHandler)block {
    if (!block) return;
    @synchronized(self) {
        if (!_committed) [_scheduledHandlers addObject:[block copy]];
    }
}
- (void)addCompletedHandler:(MTLCommandBufferHandler)block {
    if (!block) return;
    @synchronized(self) {
        if (_completedHandlers) [_completedHandlers addObject:[block copy]];
    }
}
- (void)_applyIOSurfaceWriteback:(XcmIOSurfaceWriteback)action {
    if (action == XcmIOSurfaceWriteback::Pending) return;
    @synchronized(self) {
        if (!_iosurfaceFlushed) {
            _iosurfaceFlushed = YES;
            const auto cb = _compositionWitnessID.load(std::memory_order_relaxed);
            if (cb && xcmCompositionEpoch()) {
                os_log(OS_LOG_DEFAULT, "YUDI_COMP_CB cb=%llu writeback=%d generation_observed=%llu "
                       "mirrors=%lu seeded=%d t=%llu",
                       XcmWitnessInt(cb), (int)action, XcmWitnessInt(xcmIOSurfaceRecoveryGeneration()),
                       (unsigned long)_dirtyIOSurfaceTextures.count, _writesSeededIOSurface,
                       XcmWitnessInt(mach_absolute_time()));
            }
            if (action == XcmIOSurfaceWriteback::Publish) {
                for (XcmTexture *tex in _dirtyIOSurfaceTextures) [tex syncToIOSurface];
            }
            [_dirtyIOSurfaceTextures removeAllObjects];
        }
    }
}
- (void)_finishCommandBuffer:(BOOL)waitSucceeded status:(MTLCommandBufferStatus)status {
    const auto action = xcmIOSurfaceWritebackAction(
        waitSucceeded, status == MTLCommandBufferStatusCompleted,
        status == MTLCommandBufferStatusError);
    if (action == XcmIOSurfaceWriteback::Pending) return;
    [self _applyIOSurfaceWriteback:action];
    BOOL scheduled = status == MTLCommandBufferStatusCompleted;
#ifdef XR_RING
    // A public wait may see an error after Scheduled but before dispatch
    // runs the scheduled block. Preserve that observed transition.
    scheduled |= _remoteScheduled.load(std::memory_order_acquire);
#endif
    [self _deliverHandlersScheduled:scheduled terminal:YES];
}
- (void)_fireScheduledHandlers {
    [self _deliverHandlersScheduled:YES terminal:NO];
}
// Successful completion also proves scheduling. Let one thread drain both
// lists, even if a handler reenters or another observer sees completion first.
- (void)_deliverHandlersScheduled:(BOOL)scheduled terminal:(BOOL)terminal {
    NSArray<MTLCommandBufferHandler> *pending __attribute__((objc_precise_lifetime)) = nil;
    @synchronized(self) {
        if (_terminalSeen) return;
        if (terminal) _terminalSeen = YES;
        if (_handlersThread != nullptr || (!terminal && !_scheduledHandlers.count)) return;
        pending = _scheduledHandlers;
        _scheduledHandlers = nil;
#ifdef XR_RING
        _scheduling = scheduled && pending.count;
#endif
        _handlersThread = pthread_self();
        dispatch_group_enter(_handlersGroup);
    }
    // A failure before submission does not imply scheduling succeeded.
    if (scheduled) {
        for (MTLCommandBufferHandler h in pending) h((id<MTLCommandBuffer>)self);
    }
    NSArray<MTLCommandBufferHandler> *comp = nil;
    @synchronized(self) {
#ifdef XR_RING
        _scheduling = NO;
        if (_scheduleJoin) {
            dispatch_group_leave(_scheduleJoin);
            _scheduleJoin = nullptr;
        }
#endif
        if (!_terminalSeen) {
            _handlersThread = nullptr;
            dispatch_group_leave(_handlersGroup);
            return;
        }
        comp = _completedHandlers;
        _completedHandlers = nil;
    }
    for (MTLCommandBufferHandler h in comp) h((id<MTLCommandBuffer>)self);
    @synchronized(self) {
        _handlersThread = nullptr;
        dispatch_group_leave(_handlersGroup);
    }
    [self _releaseRetainedResourcesOnce];
}
- (void)_waitForIOSurfaceWriteback {
    // A texture reader needs the pixels, not completion of arbitrary user
    // blocks. The normal completion path still owns callbacks and resources.
    if (!_handle) return;
    const bool done = xm2v_command_buffer_wait_until_completed(_handle, 0);
    const auto status = [self status];
    [self _applyIOSurfaceWriteback:xcmIOSurfaceWritebackAction(
        done, status == MTLCommandBufferStatusCompleted, status == MTLCommandBufferStatusError)];
}
- (void)_releaseRetainedResourcesOnce {
    NSArray *toRelease __attribute__((objc_precise_lifetime)) = nil;
    @synchronized(self) {
        if (_retainedReleased) return;
        _retainedReleased = YES;
        // No more appenders after _retainedReleased. Transfer the array
        // itself so final releases still happen outside the monitor.
        toRelease = _retainedResources;
        _retainedResources = nil;
    }
    if (!toRelease.count || !_handle ||
        (MTLCommandBufferStatus)xm2v_command_buffer_status(_handle) != MTLCommandBufferStatusError) return;
    for (id resource in toRelease) {
        XcmBuffer *backing = nil;
        if ([resource isKindOfClass:[XcmBuffer class]]) {
            backing = (XcmBuffer *)resource;
        } else if ([resource isKindOfClass:[XcmTexture class]]) {
            backing = ((XcmTexture *)resource)->_buffer;
        }
        if (backing && backing->_fallbackAliased) {
            xm2v_command_buffer_keep_failed_external_backing(
                _handle, (__bridge_retained void *)backing, [](void *context) {
                    CFRelease(context);
                });
        }
    }
}
- (void)commit {
    BOOL needsWait = NO;
    bool pushed = false;
    BOOL writesSeededIOSurface = NO;
    BOOL abandonedRender = NO;
    NSUInteger nSched = 0, nComp = 0, nDirty = 0, nRet = 0;
    NSArray *retSnapshot = nil;
    NSArray<XcmTexture *> *dirtySnapshot = nil;
    @synchronized(self) {
        if (_committed) return;
        _committed = YES;
        abandonedRender = _abandonedRenderError != nil;
        if (!abandonedRender) {
            nSched = _scheduledHandlers.count;
            nComp = _completedHandlers.count;
            nDirty = _dirtyIOSurfaceTextures.count;
            if (nDirty) dirtySnapshot = [_dirtyIOSurfaceTextures copy];
            nRet = _retainedResources.count;
            if (nRet) retSnapshot = [_retainedResources copy];
            writesSeededIOSurface = _writesSeededIOSurface;
            needsWait = (nSched || nComp || nDirty || nRet || writesSeededIOSurface);
        }
    }
    if (abandonedRender) {
        static std::atomic<unsigned> reports{0};
        if (reports.load(std::memory_order_relaxed) < 8 &&
            reports.fetch_add(1, std::memory_order_relaxed) < 8) {
            os_log_error(OS_LOG_DEFAULT, "YUDI_RENDER_ABANDONED cb=%p native_submit=0",
                         (__bridge void *)self);
        }
        dispatch_async(xcmCommandBufferWaitQueue(), ^{
            [self _finishCommandBuffer:NO status:MTLCommandBufferStatusError];
        });
        return;
    }
    // A native callback can release the caller's last reference before commit returns.
    XcmCommandBuffer *commitOwner __attribute__((objc_precise_lifetime)) = self;
    for (id res in retSnapshot) {
        if ([res isKindOfClass:[XcmBuffer class]]) {
            [(XcmBuffer *)res syncFromFallbackHostMemory];
        } else if ([res isKindOfClass:[XcmTexture class]]) {
            XcmBuffer *b = ((XcmTexture *)res)->_buffer;
            if (b) [b syncFromFallbackHostMemory];
        }
    }
    if (xcmTraceOn()) fprintf(stderr, "XCM commit cb=%p sched=%lu comp=%lu dirty=%lu ret=%lu\n",
                              (__bridge void *)self, (unsigned long)nSched,
                              (unsigned long)nComp, (unsigned long)nDirty, (unsigned long)nRet);
    if (_handle) {
#ifndef XR_RING
        if (nSched) {
            __weak XcmCommandBuffer *buffer = commitOwner;
            dispatch_block_t callback = ^{ [buffer _fireScheduledHandlers]; };
            if (!xm2v_command_buffer_add_scheduled_handler(
                    _handle, xcmRunCommandCallback, (__bridge_retained void *)callback,
                    xcmReleaseCommandCallback)) {
                os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: addScheduledHandler failed: %{public}s",
                             xm2v_last_error() ?: "?");
            }
        }
#endif
        // A pending IOSurface write must still be published before presentation.
        // For other work let the runtime finish it in queue order. An eager wait
        // would force a grouped submission and occupy a second worker per buffer.
        __block XcmCommandBuffer *owner = nil;
#ifndef XR_RING
        bool nativeCompletion = false;
        if (needsWait && !nDirty && !writesSeededIOSurface) {
            owner = commitOwner;
            dispatch_block_t completion = ^{
                MTLCommandBufferStatus status = [owner status];
                [owner _finishCommandBuffer:(status == MTLCommandBufferStatusCompleted) status:status];
            };
            nativeCompletion = xm2v_command_buffer_add_completed_handler(
                _handle, xcmRunCommandCallback, (__bridge_retained void *)completion,
                xcmReleaseCommandCallback);
        }
#endif
#ifdef XR_RING
        if (needsWait) {
            // Preserve the native FIFO for each command queue. Independent
            // queues can still satisfy one another's waits.
            dispatch_queue_t queue = [(id<XcmRemoteQueue>)_queue remoteNotifications];
            XcmRemoteUpdate update = ^(uint32_t value) {
                if (value == MTLCommandBufferStatusScheduled)
                    commitOwner->_remoteScheduled.store(true, std::memory_order_release);
                dispatch_async(queue, ^{
                    MTLCommandBufferStatus status = (MTLCommandBufferStatus)value;
                    if (status == MTLCommandBufferStatusScheduled)
                        [commitOwner _fireScheduledHandlers];
                    else
                        [commitOwner _finishCommandBuffer:(status == MTLCommandBufferStatusCompleted)
                                                   status:status];
                });
            };
            void *context = (__bridge_retained void *)update;
            // Neither a fast native callback nor a user block should observe
            // the wrapper before the writer table has been updated.
            @synchronized(self) {
                pushed = xr_commit_notify(_handle, nSched != 0, xcmEnqueueRemote, context);
                if (pushed) {
                    for (XcmTexture *texture in dirtySnapshot)
                        xcmRecordIOSurfaceWriter(texture->_iosurface, self);
                }
            }
            if (!pushed) CFRelease(context); // older renderer, no submit
        }
#endif
        bool ok = pushed || xm2v_command_buffer_commit(_handle);
        if (ok && !pushed) {
            for (XcmTexture *texture in dirtySnapshot)
                xcmRecordIOSurfaceWriter(texture->_iosurface, self);
#ifdef XR_RING
            if (nSched && xm2v_command_buffer_wait_until_scheduled(_handle))
                [self _fireScheduledHandlers];
#endif
        } else if (!ok) {
            const char *message = xm2v_last_error();
            fprintf(stderr, "XCM commit FAILED cb=%p err=%s\n", (__bridge void *)self, message ?: "?");
            // Preserve the commit error before a status query can replace the last error.
            NSError *error = xcmError(MTLCommandBufferErrorDomain, MTLCommandBufferErrorInternal,
                                      message ?: "Native command buffer commit failed");
            const auto nativeStatus = (MTLCommandBufferStatus)xm2v_command_buffer_status(_handle);
            if (nativeStatus == MTLCommandBufferStatusNotEnqueued ||
                nativeStatus == MTLCommandBufferStatusEnqueued) {
                // No callback will run. Break the block's retain of its own wrapper.
                owner = nil;
                @synchronized(self) { _seededCommitError = error; }
                dispatch_async(xcmCommandBufferWaitQueue(), ^{
                    [self _finishCommandBuffer:NO status:MTLCommandBufferStatusError];
                });
                return;
            }
        }
#ifndef XR_RING
        if (nativeCompletion) return;
#endif
    }
    /* The display reads IOSurface pixels after commit returns. Complete
     * those writes here so that presentation cannot race the wait queue.
     * Metal callbacks still run on the existing completion queue. */
    const bool waitedForSurface = (nDirty != 0 || writesSeededIOSurface) && _handle;
    const bool surfaceWaitOK = waitedForSurface && xm2v_command_buffer_wait_until_completed(_handle, 500);
    const MTLCommandBufferStatus surfaceStatus = waitedForSurface ? [self status] : MTLCommandBufferStatusError;
    const auto surfaceWriteback = waitedForSurface ?
        xcmIOSurfaceWritebackAction(surfaceWaitOK, surfaceStatus == MTLCommandBufferStatusCompleted,
                                    surfaceStatus == MTLCommandBufferStatusError) :
        XcmIOSurfaceWriteback::Pending;
    // Completed may be observed after the bounded wait has timed out.
    // Keep a pending writeback on the completion queue so it can wait again.
    const bool surfaceTerminal = surfaceWriteback != XcmIOSurfaceWriteback::Pending;
    if (surfaceTerminal)
        [self _applyIOSurfaceWriteback:surfaceWriteback];
#ifdef XR_RING
    // A pushed terminal drives callbacks even if the 500 ms surface
    // boundary expired. Never fall through to the extra completion wait.
    if (pushed) return;
#endif
    if (needsWait) {
        dispatch_async(xcmCommandBufferWaitQueue(), ^{
            bool wok = false;
            MTLCommandBufferStatus status = MTLCommandBufferStatusError;
            if (_handle) {
                wok = surfaceTerminal ? surfaceWaitOK : xm2v_command_buffer_wait_until_completed(_handle, 0);
                status = surfaceTerminal ? surfaceStatus : [self status];
                if (!wok || xcmTraceOn()) {
                    char ebuf[256] = {};
                    if (!wok) xm2v_command_buffer_error(_handle, ebuf, sizeof(ebuf));
                    fprintf(stderr, "XCM cb-done cb=%p wok=%d status=%u err=%s\n",
                            (__bridge void *)self, wok, static_cast<uint32_t>(status),
                            ebuf[0] ? ebuf : (wok ? "ok" : xm2v_last_error()));
                }
            }
            [self _finishCommandBuffer:wok status:status];
        });
    }
}
- (void)commitAndWaitUntilSubmitted {
    [self commit];
#ifdef XR_RING
    [self waitUntilScheduled];
#endif
}
- (void)waitUntilScheduled {
    @synchronized(self) {
        if (_seededCommitError || _abandonedRenderError) return;
    }
#ifdef XR_RING
    if (_handle && xm2v_command_buffer_wait_until_scheduled(_handle))
        [self _fireScheduledHandlers];
    // An explicit wait joins any in-progress scheduled handlers. Wait only
    // for this phase: a completion may itself need the waiting caller.
    dispatch_group_t join;
    @synchronized(self) {
        if (!_scheduling || pthread_equal(_handlersThread, pthread_self())) return;
        if (!_scheduleJoin) {
            _scheduleJoin = dispatch_group_create();
            dispatch_group_enter(_scheduleJoin);
        }
        join = _scheduleJoin;
    }
    dispatch_group_wait(join, DISPATCH_TIME_FOREVER);
#else
    if (_handle) xm2v_command_buffer_wait_until_scheduled(_handle);
#endif
}
- (void)waitUntilCompleted {
    BOOL failedBeforeSubmit;
    @synchronized(self) { failedBeforeSubmit = _seededCommitError || _abandonedRenderError; }
    const bool completed = !failedBeforeSubmit && _handle &&
        xm2v_command_buffer_wait_until_completed(_handle, 0);
    [self _finishCommandBuffer:completed status:[self status]];
    // Only the public wait joins callbacks. A nested wait on the draining
    // thread must let the outer loop finish its batch.
    @synchronized(self) {
        if (!_terminalSeen || !_handlersThread || pthread_equal(_handlersThread, pthread_self())) return;
    }
    dispatch_group_wait(_handlersGroup, DISPATCH_TIME_FOREVER);
}
- (id<MTLComputeCommandEncoder>)computeCommandEncoder {
    if (!_handle) return nil;
    Xm2vComputeEncoder *eh = xm2v_compute_encoder_new(_handle);
    if (xcmTraceOn()) fprintf(stderr, "XCM computeCommandEncoder -> %p\n", (void *)eh);
    return eh ? (id<MTLComputeCommandEncoder>)[[XcmComputeEncoder alloc] initWithHandle:eh device:_device commandBuffer:self] : nil;
}
- (id<MTLComputeCommandEncoder>)computeCommandEncoderWithDispatchType:(MTLDispatchType)dispatchType {
    (void)dispatchType;
    return [self computeCommandEncoder];
}
- (id<MTLRenderCommandEncoder>)_abandonRenderEncoderWithError:(NSError *)error {
    @synchronized(self) {
        if (_committed) return nil;
        if (!_abandonedRenderError) _abandonedRenderError = error;
    }
    return (id<MTLRenderCommandEncoder>)[[XcmRenderEncoder alloc]
        initWithHandle:nullptr device:_device commandBuffer:self];
}
- (id<MTLRenderCommandEncoder>)renderCommandEncoderWithDescriptor:(MTLRenderPassDescriptor *)desc {
    if (!_handle || !desc) return nil;
    static const bool windowServer = getprogname() && strcmp(getprogname(), "WindowServer") == 0;
    if (windowServer) {
        @synchronized(self) {
            if (_abandonedRenderError)
                return (id<MTLRenderCommandEncoder>)[[XcmRenderEncoder alloc]
                    initWithHandle:nullptr device:_device commandBuffer:self];
        }
    }
    Xm2vRenderPassDesc rd = {};
    rd.color_attachment_count = 8;
    if (desc.visibilityResultBuffer && [(id)desc.visibilityResultBuffer isKindOfClass:[XcmBuffer class]]) {
        [self retainResource:desc.visibilityResultBuffer];
        rd.visibility_result_buffer = ((XcmBuffer *)desc.visibilityResultBuffer)->_handle;
    }

    XcmTexture *writebackTextures[8] = {};
    for (int i = 0; i < 8; i++) {
        MTLRenderPassColorAttachmentDescriptor *ca = desc.colorAttachments[i];
        if (ca && ca.texture && [ca.texture isKindOfClass:[XcmTexture class]]) {
            XcmTexture *xt = (XcmTexture *)ca.texture;
            [self retainResource:xt];
            if (ca.loadAction == MTLLoadActionLoad && ![xt prepareIOSurfaceRead]) {
                if (!windowServer) return nil;
                return [self _abandonRenderEncoderWithError:xcmError(MTLCommandBufferErrorDomain,
                    MTLCommandBufferErrorInternal, "IOSurface contents unavailable for attachment Load")];
            }
            if (xt->_iosurface)
                writebackTextures[i] = xt;
            rd.color_attachments[i].texture = xt->_handle;
            rd.color_attachments[i].level = ca.level;
            rd.color_attachments[i].slice = ca.slice;
            rd.color_attachments[i].load_action = (uint64_t)ca.loadAction;
            rd.color_attachments[i].store_action = (uint64_t)ca.storeAction;
            rd.color_attachments[i].clear_r = ca.clearColor.red;
            rd.color_attachments[i].clear_g = ca.clearColor.green;
            rd.color_attachments[i].clear_b = ca.clearColor.blue;
            rd.color_attachments[i].clear_a = ca.clearColor.alpha;
        }
    }
    if (desc.depthAttachment.texture && [desc.depthAttachment.texture isKindOfClass:[XcmTexture class]]) {
        [self retainResource:desc.depthAttachment.texture];
        rd.depth_texture = ((XcmTexture *)desc.depthAttachment.texture)->_handle;
        rd.depth_load_action = (uint64_t)desc.depthAttachment.loadAction;
        rd.depth_store_action = (uint64_t)desc.depthAttachment.storeAction;
        rd.clear_depth = desc.depthAttachment.clearDepth;
    }
    if (desc.stencilAttachment.texture && [desc.stencilAttachment.texture isKindOfClass:[XcmTexture class]]) {
        [self retainResource:desc.stencilAttachment.texture];
        rd.stencil_texture = ((XcmTexture *)desc.stencilAttachment.texture)->_handle;
        rd.stencil_load_action = (uint64_t)desc.stencilAttachment.loadAction;
        rd.stencil_store_action = (uint64_t)desc.stencilAttachment.storeAction;
        rd.clear_stencil = desc.stencilAttachment.clearStencil;
    }
    const NSUInteger width = desc.renderTargetWidth;
    const NSUInteger height = desc.renderTargetHeight;
    const NSUInteger layers = desc.renderTargetArrayLength;
    const NSUInteger samples = desc.defaultRasterSampleCount;
    auto witness = xcmCompositionBegin(desc, _compositionWitnessID, width, height, layers, samples);
    Xm2vRenderEncoder *eh = xm2v_render_encoder_new_with_target(_handle, &rd, width, height, layers, samples);
    if (width || height || layers > 1) {
        static std::atomic<unsigned> reports{0};
        if (windowServer && reports.load(std::memory_order_relaxed) < 12 &&
            reports.fetch_add(1, std::memory_order_relaxed) < 12) {
            os_log(OS_LOG_DEFAULT,
                   "YUDI_RENDER_TARGET width=%lu height=%lu layers=%lu samples=%lu t=%llu ok=%d",
                   (unsigned long)width, (unsigned long)height, (unsigned long)layers,
                   (unsigned long)samples, (unsigned long long)mach_absolute_time(), eh != nullptr);
        }
    }
    if (xcmTraceOn()) {
        MTLRenderPassColorAttachmentDescriptor *ca0 = desc.colorAttachments[0];
        id t0 = ca0 ? ca0.texture : nil;
        fprintf(stderr, "XCM renderEncoder -> %p c0=%p(%lux%lu load=%lu store=%lu clear=%.2f,%.2f,%.2f,%.2f) d=%p s=%p\n",
                (void *)eh, (__bridge void *)t0,
                t0 ? (unsigned long)[t0 width] : 0ul, t0 ? (unsigned long)[t0 height] : 0ul,
                ca0 ? (unsigned long)ca0.loadAction : 0ul, ca0 ? (unsigned long)ca0.storeAction : 0ul,
                ca0 ? ca0.clearColor.red : 0.0, ca0 ? ca0.clearColor.green : 0.0,
                ca0 ? ca0.clearColor.blue : 0.0, ca0 ? ca0.clearColor.alpha : 0.0, (__bridge void *)desc.depthAttachment.texture, (__bridge void *)desc.stencilAttachment.texture);
    }
    if (!eh) {
        if (witness) witness->report("create", false);
        if (!windowServer || !xcmIsAbandonedRenderError(xm2v_last_error())) return nil;
        // A nil encoder here makes SkyLight try to recreate it from SetScissor.
        // Keep the original error when present and abort this command buffer.
        NSError *abandoned = [self error] ?: [NSError errorWithDomain:MTLCommandBufferErrorDomain
            code:MTLCommandBufferErrorInternal
            userInfo:@{NSLocalizedDescriptionKey: @"The render command encoder was abandoned."}];
        return [self _abandonRenderEncoderWithError:abandoned];
    }
    XcmRenderEncoder *encoder = [[XcmRenderEncoder alloc] initWithHandle:eh device:_device commandBuffer:self];
    for (NSUInteger index = 0; index < std::size(writebackTextures); ++index) {
        if (writebackTextures[index])
            [encoder trackColorIOSurface:writebackTextures[index] atIndex:index
                                   store:(MTLStoreAction)rd.color_attachments[index].store_action];
    }
    if (encoder && witness) encoder->_compositionWitness = std::move(witness);
    return (id<MTLRenderCommandEncoder>)encoder;
}
- (id<MTLBlitCommandEncoder>)blitCommandEncoder {
    if (!_handle) return nil;
    Xm2vBlitEncoder *eh = xm2v_blit_encoder_new(_handle);
    return eh ? (id<MTLBlitCommandEncoder>)[[XcmBlitEncoder alloc] initWithHandle:eh device:_device commandBuffer:self] : nil;
}
- (void)encodeSignalEvent:(id<MTLEvent>)event value:(uint64_t)value {
    if (!_handle || !event) return;
    [self retainResource:event];
    if ([event isKindOfClass:[XcmSharedEvent class]]) {
        if (!xm2v_command_buffer_encode_signal_shared_event(_handle, ((XcmSharedEvent *)event)->_handle, value))
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: encodeSignalEvent(shared) failed: %{public}s", xm2v_last_error() ?: "?");
    } else if ([event isKindOfClass:[XcmEvent class]]) {
        if (!xm2v_command_buffer_encode_signal_event(_handle, ((XcmEvent *)event)->_handle, value))
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: encodeSignalEvent failed: %{public}s", xm2v_last_error() ?: "?");
    }
}
- (void)encodeSignalEventScheduled:(id<MTLEvent>)event value:(uint64_t)value {
    if (!_handle || !event) return;
    [self retainResource:event];
    if ([event isKindOfClass:[XcmSharedEvent class]]) {
        xm2v_command_buffer_encode_signal_shared_event_scheduled(_handle, ((XcmSharedEvent *)event)->_handle, value);
    } else if ([event isKindOfClass:[XcmEvent class]]) {
        xm2v_command_buffer_encode_signal_event_scheduled(_handle, ((XcmEvent *)event)->_handle, value);
    }
}
- (void)encodeWaitForEvent:(id<MTLEvent>)event value:(uint64_t)value {
    if (!_handle || !event) return;
    [self retainResource:event];
    if ([event isKindOfClass:[XcmSharedEvent class]]) {
        if (!xm2v_command_buffer_encode_wait_shared_event(_handle, ((XcmSharedEvent *)event)->_handle, value))
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: encodeWaitForEvent(shared) failed: %{public}s", xm2v_last_error() ?: "?");
    } else if ([event isKindOfClass:[XcmEvent class]]) {
        if (!xm2v_command_buffer_encode_wait_event(_handle, ((XcmEvent *)event)->_handle, value))
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: encodeWaitForEvent failed: %{public}s", xm2v_last_error() ?: "?");
    }
}
- (void)pushDebugGroup:(NSString *)string { (void)string; }
- (void)popDebugGroup {}
@end

@interface XcmQueue : XcmObject {
@public
    Xm2vQueue *_handle;
    id _device;
    NSUInteger _gpuPriority;
    NSUInteger _bgGpuPriority;
    dispatch_queue_t _submissionQueue;
    dispatch_queue_t _completionQueue;
#ifdef XR_RING
    dispatch_queue_t _remoteNotifications;
#endif
}
- (instancetype)initWithHandle:(Xm2vQueue *)h device:(id)dev;
@end

@implementation XcmQueue
- (instancetype)initWithHandle:(Xm2vQueue *)h device:(id)dev {
    if ((self = [super init])) {
        _handle = h; _device = dev; _gpuPriority = 1; _bgGpuPriority = 2;
#ifdef XR_RING
        _remoteNotifications = dispatch_queue_create_with_target(
            "xcm.cb.notify", DISPATCH_QUEUE_SERIAL, xcmCommandBufferWaitQueue());
#endif
    }
    return self;
}
#ifdef XR_RING
- (dispatch_queue_t)remoteNotifications { return _remoteNotifications; }
#endif
- (void)dealloc { if (_handle) { xm2v_queue_release(_handle); _handle = nullptr; } }
- (id<MTLDevice>)device { return _device; }
- (void)setSubmissionQueue:(dispatch_queue_t)q { _submissionQueue = q; }
- (void)setCompletionQueue:(dispatch_queue_t)q { _completionQueue = q; }
- (NSUInteger)getGPUPriority { return _gpuPriority; }
- (NSUInteger)getBackgroundGPUPriority { return _bgGpuPriority; }
- (BOOL)setGPUPriority:(NSUInteger)p { _gpuPriority = p; return YES; }
- (BOOL)setGPUPriority:(NSUInteger)p offset:(unsigned short)o { (void)o; _gpuPriority = p; return YES; }
- (BOOL)setBackgroundGPUPriority:(NSUInteger)p { _bgGpuPriority = p; return YES; }
- (BOOL)setBackgroundGPUPriority:(NSUInteger)p offset:(unsigned short)o { (void)o; _bgGpuPriority = p; return YES; }
- (BOOL)_setGPUPriority:(NSUInteger)p backgroundPriority:(NSUInteger)b { _gpuPriority = p; _bgGpuPriority = b; return YES; }
- (id<MTLCommandBuffer>)commandBuffer {
    if (!_handle) return nil;
    Xm2vCommandBuffer *cb = xm2v_command_buffer_new(_handle);
    return cb ? (id<MTLCommandBuffer>)[[XcmCommandBuffer alloc] initWithHandle:cb device:_device queue:self] : nil;
}
- (id<MTLCommandBuffer>)commandBufferWithUnretainedReferences { return [self commandBuffer]; }
- (id<MTLCommandBuffer>)commandBufferWithDescriptor:(MTLCommandBufferDescriptor *)desc {
    (void)desc;
    return [self commandBuffer];
}
@end

/* ======================== Dynamic _MTLDevice Subclass ======================== */

static Xm2vDevice *xcmWallpaperProbeDevice() { return gXm2vDevice; }
static uint64_t xcmIOSurfaceRecoveryGeneration() {
    return xm2v_device_recovery_generation(gXm2vDevice);
}
static uint64_t gRegistryID = 0x584e554350550001ULL;
static id gSingletonDevice = nil;

static NSString *xcmDev_name(id, SEL) {
    char buf[256] = {};
    if (gXm2vDevice && xm2v_device_name(gXm2vDevice, buf, sizeof(buf)) > 0)
        return [NSString stringWithUTF8String:buf];
    return @"XnuMetal";
}
static uint64_t xcmDev_registryID(id, SEL) { return gRegistryID; }
static BOOL xcmDev_isLowPower(id, SEL) { return NO; }
static BOOL xcmDev_isHeadless(id, SEL) { return NO; }
static BOOL xcmDev_isRemovable(id, SEL) { return NO; }
static BOOL xcmDev_hasUnifiedMemory(id, SEL) { return YES; }
static NSUInteger xcmDev_maxBufferLength(id, SEL) {
    return gXm2vDevice ? (NSUInteger)xm2v_device_max_buffer_length(gXm2vDevice) : (256 * 1024 * 1024);
}
static MTLSize xcmDev_maxThreadsPerThreadgroup(id, SEL) {
    uint64_t v[3] = {256, 256, 256};
    if (gXm2vDevice) xm2v_device_max_threads_per_threadgroup(gXm2vDevice, v);
    return MTLSizeMake((NSUInteger)v[0], (NSUInteger)v[1], (NSUInteger)v[2]);
}
static NSUInteger xcmDev_maxTex2D(id, SEL) { return 16384; }
static NSUInteger xcmDev_maxTex3D(id, SEL) { return 2048; }
static NSUInteger xcmDev_maxTexLayers(id, SEL) { return 2048; }
static NSUInteger xcmDev_maxColorAtt(id, SEL) { return 8; }
static NSUInteger xcmDev_maxTGMem(id, SEL) { return 32768; }
static NSUInteger xcmDev_minLinearAlign(id, SEL, MTLPixelFormat) { return 16; }
static NSUInteger xcmDev_minTileAlign(id, SEL, MTLPixelFormat) { return 16; }
static NSUInteger xcmDev_align16(id, SEL) { return 16; }
static NSUInteger xcmDev_rwTexTier(id, SEL) { return MTLReadWriteTextureTier2; }
static BOOL xcmDev_yes(id, SEL) { return YES; }
static BOOL xcmDev_supportsSampleCount(id, SEL, NSUInteger c) {
    return c == 1 || (gXm2vDevice && xm2v_device_supports_texture_sample_count(gXm2vDevice, c));
}
static BOOL xcmDev_supportsFeatureSet(id, SEL, NSUInteger) { return YES; }
static BOOL xcmDev_supportsFamily(id, SEL, MTLGPUFamily family) {
    if (gXm2vDevice && xm2v_device_supports_family(gXm2vDevice, (int64_t)family)) return YES;
    // Report Apple1/Apple2, Mac1/Mac2, Common1..3 so QuartzCore enables framebuffer fetch (programmable blending)
    // and standard macOS/Apple GPU paths that lavapipe + metal2vulkan support.
    switch ((int64_t)family) {
        case 1001: case 1002:             // MTLGPUFamilyApple1..Apple2
        case 2001: case 2002:             // MTLGPUFamilyMac1..Mac2
        case 3001: case 3002: case 3003:  // MTLGPUFamilyCommon1..Common3
            return YES;
        default:
            return NO;
    }
}

static id xcmDev_newCommandQueue(id self, SEL) NS_RETURNS_RETAINED;
static id xcmDev_newCommandQueueMax(id self, SEL, NSUInteger) NS_RETURNS_RETAINED;
static id xcmDev_newBufferLen(id self, SEL, NSUInteger, MTLResourceOptions) NS_RETURNS_RETAINED;
static id xcmDev_newBufferBytes(id self, SEL, const void *, NSUInteger, MTLResourceOptions) NS_RETURNS_RETAINED;
static id xcmDev_newBufferNoCopy(id self, SEL, void *, NSUInteger, MTLResourceOptions, void (^)(void *, NSUInteger)) NS_RETURNS_RETAINED;
static id xcmDev_newTexture(id self, SEL, MTLTextureDescriptor *) NS_RETURNS_RETAINED;
static id xcmDev_newTextureIOSurface(id self, SEL, MTLTextureDescriptor *, IOSurfaceRef, NSUInteger) NS_RETURNS_RETAINED;
static id xcmDev_newTextureIOSurfaceSlice(id self, SEL, MTLTextureDescriptor *, IOSurfaceRef, NSUInteger, NSUInteger) NS_RETURNS_RETAINED;
static id xcmDev_newDefaultLibrary(id self, SEL) NS_RETURNS_RETAINED;
static id xcmDev_newDefaultLibraryWithBundle(id self, SEL, NSBundle *, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newLibraryWithSource(id self, SEL, NSString *, MTLCompileOptions *, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newLibraryWithData(id self, SEL, dispatch_data_t, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newLibraryWithURL(id self, SEL, NSURL *, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newLibraryWithFile(id self, SEL, NSString *, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newLibraryWithStitched(id self, SEL, MTLStitchedLibraryDescriptor *, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newLibraryWithStitchedArchive(id self, SEL, MTLStitchedLibraryDescriptor *, id, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newComputePSO(id self, SEL, id<MTLFunction>, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newComputePSOOpts(id self, SEL, id<MTLFunction>, MTLPipelineOption, MTLComputePipelineReflection **, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newComputePSODesc(id self, SEL, MTLComputePipelineDescriptor *, MTLPipelineOption, MTLComputePipelineReflection **, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newRenderPSO(id self, SEL, MTLRenderPipelineDescriptor *, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newRenderPSOOpts(id self, SEL, MTLRenderPipelineDescriptor *, MTLPipelineOption, MTLRenderPipelineReflection **, NSError **) NS_RETURNS_RETAINED;
static id xcmDev_newSampler(id self, SEL, MTLSamplerDescriptor *) NS_RETURNS_RETAINED;
static id xcmDev_newDepthStencil(id self, SEL, MTLDepthStencilDescriptor *) NS_RETURNS_RETAINED;
static id xcmDev_newEvent(id self, SEL) NS_RETURNS_RETAINED;
static id xcmDev_newSharedEvent(id self, SEL) NS_RETURNS_RETAINED;
static id xcmDev_newSharedEventOpts(id self, SEL, NSUInteger) NS_RETURNS_RETAINED;
static id xcmDev_newSharedEventWithHandle(id self, SEL, MTLSharedEventHandle *) NS_RETURNS_RETAINED;
static id xcmDev_newFence(id self, SEL) NS_RETURNS_RETAINED;
static id xcmDev_newHeap(id self, SEL, MTLHeapDescriptor *) NS_RETURNS_RETAINED;

static id xcmDev_newCommandQueue(id self, SEL) {
    if (!gXm2vDevice) return nil;
    Xm2vQueue *q = xm2v_queue_new(gXm2vDevice);
    return q ? [[XcmQueue alloc] initWithHandle:q device:self] : nil;
}
static id xcmDev_newCommandQueueMax(id self, SEL, NSUInteger) {
    return xcmDev_newCommandQueue(self, nullptr);
}
static id xcmDev_newBufferLen(id self, SEL, NSUInteger length, MTLResourceOptions opts) {
    if (!gXm2vDevice || length == 0) return nil;
    Xm2vBuffer *b = xm2v_buffer_new(gXm2vDevice, length, opts, nullptr);
    if (xcmTraceOn()) fprintf(stderr, "XCM newBufferLen(%lu, 0x%lx) -> %p\n", (unsigned long)length, (unsigned long)opts, (void *)b);
    return b ? [[XcmBuffer alloc] initWithHandle:b device:self options:opts] : nil;
}
static id xcmDev_newBufferBytes(id self, SEL, const void *pointer, NSUInteger length, MTLResourceOptions opts) {
    if (!gXm2vDevice || !pointer || length == 0) return nil;
    Xm2vBuffer *b = xm2v_buffer_new(gXm2vDevice, length, opts, pointer);
    return b ? [[XcmBuffer alloc] initWithHandle:b device:self options:opts] : nil;
}
static void xcmBufferDeallocCallback(void *ptr, uint64_t length, void *ctx) {
    if (!ctx) return;
    void (^block)(void *, NSUInteger) = (__bridge_transfer void (^)(void *, NSUInteger))ctx;
    block(ptr, (NSUInteger)length);
}
static NSDictionary *xcmDev_noCopyStats(id, SEL) {
    return @{
        @"aliased": @(gNoCopyAliased.load(std::memory_order_relaxed)),
        @"fallbackNoDeallocator": @(gNoCopyFallbackNoDeallocator.load(std::memory_order_relaxed)),
        @"fallbackUnaligned": @(gNoCopyFallbackUnaligned.load(std::memory_order_relaxed)),
        @"fallbackReadOnly": @(gNoCopyFallbackReadOnly.load(std::memory_order_relaxed)),
        @"fallbackRemapErr": @(gNoCopyFallbackRemapErr.load(std::memory_order_relaxed)),
        @"commitSyncCopies": @(gNoCopyCommitSyncCopies.load(std::memory_order_relaxed)),
        @"commitSyncBytes": @(gNoCopyCommitSyncBytes.load(std::memory_order_relaxed)),
        @"maxAliasedLen": @(gNoCopyMaxAliasedLen.load(std::memory_order_relaxed)),
        @"maxNoDeallocLen": @(gNoCopyMaxNoDeallocLen.load(std::memory_order_relaxed)),
    };
}
static id xcmDev_newBufferNoCopy(id self, SEL, void *pointer, NSUInteger length, MTLResourceOptions opts, void (^deallocator)(void *, NSUInteger)) {
    // Match real macOS Metal: NULL pointer or 0 length returns nil without invoking deallocator.
    if (!gXm2vDevice || !pointer || length == 0) return nil;
    static int sForceNoCopyFallback = -1;
    if (sForceNoCopyFallback < 0) {
        const char *e = getenv("XNU_CPU_METAL_FORCE_NOCOPY_FALLBACK");
        sForceNoCopyFallback = (e && e[0] && e[0] != '0') ? 1 : 0;
    }
    // Only import caller memory directly via VK_EXT_external_memory_host when the
    // caller supplies a deallocator (transferring exclusive ownership until dealloc).
    // With deallocator == nil, callers such as CoreAnimation can unmap `pointer`
    // while in-flight command buffers are still executing in lavapipe (causing
    // EXC_BAD_ACCESS in util_copy_box).
    void *ctx = (!sForceNoCopyFallback && deallocator) ? (__bridge_retained void *)[deallocator copy] : nullptr;
    Xm2vBuffer *b = (sForceNoCopyFallback || !deallocator) ? nullptr :
        xm2v_buffer_new_no_copy_dealloc(gXm2vDevice, pointer, length, opts,
                                        ctx ? xcmBufferDeallocCallback : nullptr, ctx);
    if (!b) {
        if (ctx) (void)(__bridge_transfer id)ctx;
        size_t pageSz = (size_t)vm_page_size;
        bool callerAligned = (pageSz > 0) &&
                             (((uintptr_t)pointer & (pageSz - 1)) == 0) &&
                             ((length & (pageSz - 1)) == 0);
        b = callerAligned
            ? xm2v_buffer_new_page_aligned(gXm2vDevice, length, opts, pointer)
            : xm2v_buffer_new(gXm2vDevice, length, opts, pointer);
        if (!b) return nil;
        XcmBuffer *buf = [[XcmBuffer alloc] initWithHandle:b device:self options:opts];
        if (!buf) return nil;
        buf->_fallbackPtr = pointer;
        buf->_fallbackLen = length;
        if (deallocator) buf->_fallbackDeallocator = [deallocator copy];

        // True zero-copy physical-page aliasing: only when caller supplies a deallocator
        // (transferring exclusive VA ownership until dealloc). With deallocator == nil,
        // callers such as CoreAnimation can unmap `pointer` concurrently with async
        // buffer release, which would cause VM_FLAGS_OVERWRITE in dealloc to hit
        // EXC_GUARD / GUARD_TYPE_VIRT_MEMORY / DEALLOC_GAP or clobber a reused VA.
        void *gpuPtr = xm2v_buffer_contents(b);
        bool aligned = callerAligned &&
                       (gpuPtr != nullptr) &&
                       (((uintptr_t)gpuPtr & (pageSz - 1)) == 0);
        if (!deallocator) {
            gNoCopyFallbackNoDeallocator.fetch_add(1, std::memory_order_relaxed);
            xcmAtomicMax(gNoCopyMaxNoDeallocLen, (uint64_t)length);
            if (aligned && !xcmRangeIsFullyWritable(pointer, length)) {
                buf->_fallbackReadOnly = YES;
                gNoCopyFallbackReadOnly.fetch_add(1, std::memory_order_relaxed);
            }
            xcmMaybeLogNoCopyStats();
        } else if (!aligned) {
            uint64_t n = gNoCopyFallbackUnaligned.fetch_add(1, std::memory_order_relaxed) + 1;
            if (n <= 5 || (n % 256) == 0) {
                os_log_info(OS_LOG_DEFAULT,
                            "XnuCpuMetal: NoCopy alias skipped (unaligned, count=%llu ptr=%p len=%lu gpu=%p page=%zu)",
                            (unsigned long long)n, pointer, (unsigned long)length, gpuPtr, pageSz);
            }
        } else if (!xcmRangeIsFullyWritable(pointer, length)) {
            buf->_fallbackReadOnly = YES;
            uint64_t n = gNoCopyFallbackReadOnly.fetch_add(1, std::memory_order_relaxed) + 1;
            if (n <= 5 || (n % 256) == 0) {
                os_log_info(OS_LOG_DEFAULT,
                            "XnuCpuMetal: NoCopy alias skipped (read-only mapping, count=%llu ptr=%p len=%lu)",
                            (unsigned long long)n, pointer, (unsigned long)length);
            }
        } else {
            mach_vm_address_t target = (mach_vm_address_t)pointer;
            vm_prot_t curProt = 0, maxProt = 0;
            kern_return_t kr = mach_vm_remap(
                mach_task_self(),
                &target,
                (mach_vm_size_t)length,
                0,
                VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE,
                mach_task_self(),
                (mach_vm_address_t)gpuPtr,
                FALSE,
                &curProt,
                &maxProt,
                VM_INHERIT_NONE);
            if (kr == KERN_SUCCESS && target == (mach_vm_address_t)pointer && (curProt & VM_PROT_WRITE)) {
                buf->_fallbackAliased = YES;
                xcmAtomicMax(gNoCopyMaxAliasedLen, (uint64_t)length);
                uint64_t n = gNoCopyAliased.fetch_add(1, std::memory_order_relaxed) + 1;
                if (n == 1) {
                    os_log_info(OS_LOG_DEFAULT,
                                "XnuCpuMetal: newBufferWithBytesNoCopy using mach_vm_remap physical-page aliasing (page=%zu)",
                                pageSz);
                }
                xcmMaybeLogNoCopyStats();
            } else {
                uint64_t n = gNoCopyFallbackRemapErr.fetch_add(1, std::memory_order_relaxed) + 1;
                if (n <= 10 || (n % 256) == 0) {
                    os_log_info(OS_LOG_DEFAULT,
                                "XnuCpuMetal: NoCopy mach_vm_remap failed (kr=%d curProt=0x%x count=%llu ptr=%p len=%lu gpu=%p), using bounded fallback",
                                kr, curProt, (unsigned long long)n, pointer, (unsigned long)length, gpuPtr);
                }
            }
        }
        return buf;
    }
    return [[XcmBuffer alloc] initWithHandle:b device:self options:opts];
}
static id xcmDev_newTexture(id self, SEL, MTLTextureDescriptor *desc) {
    if (!gXm2vDevice || !desc) return nil;
    Xm2vTextureDesc td = {};
    td.texture_type = (uint64_t)desc.textureType;
    td.pixel_format = (uint64_t)desc.pixelFormat;
    td.width = desc.width;
    td.height = desc.height;
    td.depth = desc.depth;
    td.mipmap_level_count = desc.mipmapLevelCount;
    td.sample_count = desc.sampleCount;
    td.array_length = desc.arrayLength;
    td.resource_options = (uint64_t)desc.resourceOptions;
    td.usage = (uint64_t)desc.usage;
    Xm2vTexture *t = xm2v_texture_new(gXm2vDevice, &td);
    if (!t) {
        const char *err = xm2v_last_error() ?: "?";
        static int sNewTexFailLogs = 0;
        if (sNewTexFailLogs < 20) {
            sNewTexFailLogs++;
            os_log_error(OS_LOG_DEFAULT,
                         "XnuCpuMetal: newTexture failed (fmt=%lu type=%lu %lux%lux%lu mip=%lu samp=%lu arr=%lu usage=0x%lx opts=0x%lx): %{public}s",
                         (unsigned long)desc.pixelFormat, (unsigned long)desc.textureType,
                         (unsigned long)desc.width, (unsigned long)desc.height, (unsigned long)desc.depth,
                         (unsigned long)desc.mipmapLevelCount, (unsigned long)desc.sampleCount,
                         (unsigned long)desc.arrayLength, (unsigned long)desc.usage,
                         (unsigned long)desc.resourceOptions, err);
        }
        fprintf(stderr, "XCM newTexture -> %p fmt=%lu type=%lu %lux%lux%lu mip=%lu usage=0x%lx opts=0x%lx err=%s\n",
                (void *)t, (unsigned long)desc.pixelFormat, (unsigned long)desc.textureType,
                (unsigned long)desc.width, (unsigned long)desc.height, (unsigned long)desc.depth,
                (unsigned long)desc.mipmapLevelCount, (unsigned long)desc.usage, (unsigned long)desc.resourceOptions, err);
    } else if (xcmTraceOn()) {
        fprintf(stderr, "XCM newTexture -> %p fmt=%lu type=%lu %lux%lux%lu mip=%lu usage=0x%lx opts=0x%lx err=ok\n",
                (void *)t, (unsigned long)desc.pixelFormat, (unsigned long)desc.textureType,
                (unsigned long)desc.width, (unsigned long)desc.height, (unsigned long)desc.depth,
                (unsigned long)desc.mipmapLevelCount, (unsigned long)desc.usage, (unsigned long)desc.resourceOptions);
    }
    return t ? [[XcmTexture alloc] initWithHandle:t device:self descriptor:desc] : nil;
}
struct XcmSeededBackingEntry {
    std::mutex creation;
    uint64_t generation = XcmInvalidIOSurfaceGeneration;
    __weak XcmBuffer *backing = nil;
};

static std::mutex gSeededBackingLock;
static std::unordered_map<IOSurfaceID, std::shared_ptr<XcmSeededBackingEntry>> gSeededBackings;

static std::shared_ptr<XcmSeededBackingEntry> xcmSeededBackingEntry(IOSurfaceID surfaceID) {
    std::lock_guard<std::mutex> lock(gSeededBackingLock);
    if (gSeededBackings.size() > 256) {
        for (auto it = gSeededBackings.begin(); it != gSeededBackings.end();) {
            // The map's reference alone means no caller can be creating this backing.
            if (it->second.use_count() == 1 && !it->second->backing)
                it = gSeededBackings.erase(it);
            else
                ++it;
        }
    }
    auto &entry = gSeededBackings[surfaceID];
    if (!entry) entry = std::make_shared<XcmSeededBackingEntry>();
    return entry;
}

static bool xcmUseX420SourceRevision() {
    static const bool enabled = [] {
        const char *value = getenv("XNU_CPU_METAL_X420_SEED_REUSE");
        return value && strcmp(value, "1") == 0;
    }();
    return enabled;
}

static XcmBuffer *xcmSeededBackingForSurface(id device, IOSurfaceRef surface, void *base, size_t length,
                                             bool retainMapping, uint64_t *backingGeneration = nullptr) {
    const IOSurfaceID surfaceID = IOSurfaceGetID(surface);
    if (!surfaceID || !base || !length) return nil;
    const auto entry = xcmSeededBackingEntry(surfaceID);
    std::lock_guard<std::mutex> lock(entry->creation);
    const uint64_t generation = xcmIOSurfaceRecoveryGeneration();
    if (generation == XcmInvalidIOSurfaceGeneration) return nil;
    XcmBuffer *backing = entry->generation == generation ? entry->backing : nil;
    if (!backing) {
        // The backend owns the IOSurface reference even if creation fails.
        const auto create = retainMapping ? xm2v_buffer_new_seeded_retained_host_copy
                                          : xm2v_buffer_new_seeded_host_copy;
        CFRetain(surface);
        const bool versionedX420 = retainMapping && IOSurfaceGetPixelFormat(surface) == kXcmX420IOSurface &&
                                  xcmUseX420SourceRevision();
        Xm2vBuffer *buffer = versionedX420
            ? xm2v_buffer_new_versioned_retained_host_copy(
                gXm2vDevice, base, length, MTLResourceStorageModeShared,
                xcmBeginSeededIOSurfaceAccess, xcmEndSeededIOSurfaceAccess,
                [](void *context) -> uint64_t { return IOSurfaceGetSeed(static_cast<IOSurfaceRef>(context)); },
                xcmReleaseSeededIOSurface, surface)
            : create(gXm2vDevice, base, length, MTLResourceStorageModeShared,
                     xcmBeginSeededIOSurfaceAccess, xcmEndSeededIOSurfaceAccess,
                     xcmReleaseSeededIOSurface, surface);
        if (!buffer) return nil;
        backing = [[XcmBuffer alloc] initWithHandle:buffer device:device options:MTLResourceStorageModeShared];
        if (!backing) {
            xm2v_buffer_release(buffer);
            return nil;
        }
    }
    if (!xcmIOSurfaceSameGeneration(generation, xcmIOSurfaceRecoveryGeneration())) return nil;
    entry->generation = generation;
    entry->backing = backing;
    if (backingGeneration) *backingGeneration = generation;
    return backing;
}

static XcmTexture *xcmNewSeededBGRAIOSurfaceTexture(id device, MTLTextureDescriptor *desc,
                                                   IOSurfaceRef surface, NSUInteger plane) {
    if (!surface || plane != 0 || desc.textureType != MTLTextureType2D ||
        desc.depth != 1 || desc.mipmapLevelCount != 1 || desc.sampleCount != 1 || desc.arrayLength != 1 ||
        desc.storageMode == MTLStorageModeMemoryless ||
        (desc.pixelFormat != MTLPixelFormatBGRA8Unorm && desc.pixelFormat != MTLPixelFormatBGRA8Unorm_sRGB) ||
        !xcmCanUseSeededBGRA(surface)) {
        return nil;
    }

    if (!xcmBeginSeededIOSurfaceAccess(surface, false)) return nil;
    const auto layout = xcmSeededBGRALayout(surface, desc.width, desc.height);
    if (!xcmEndSeededIOSurfaceAccess(surface, false) || !layout.base) return nil;

    MTLTextureDescriptor *copy = [desc copy];
    if (!copy) return nil;
    copy.storageMode = MTLStorageModeShared;
    Xm2vTextureDesc nativeDesc;
    xcmFillTextureDesc(copy, nativeDesc);
#ifdef XR_RING
    const size_t bytes = layout.pitch * desc.height;
    if (!bytes || bytes > (64u << 20)) return nil;
    Xm2vBuffer *mapped = nullptr;
    Xm2vTexture *handle = nullptr;
#ifdef XCM_WINDOW_HANDOFF
    // A one-use, retired allocation is exclusively ours. Adopt it before
    // allocating a local mirror, never by rebinding an existing texture.
    XcmWindowRecord record{};
    if (xcmWindowServerProcess() && xcmWindowReadUsage(desc.usage) &&
        IOSurfaceGetPixelFormat(surface) == kXcmPlainBGRAIOSurface && !IOSurfaceGetPlaneCount(surface))
        mapped = xcmConsumeWindow(gXm2vDevice, surface, desc.pixelFormat,
                                  desc.width, desc.height, layout.pitch, record);
    const bool transferred = mapped != nullptr;
#endif
    if (mapped) {
        handle = xm2v_buffer_new_iosurface_plane(mapped, &nativeDesc, 0, layout.pitch, false);
    } else {
#ifdef XR_XNU_MAP
        handle = xr_new_shared_plane(gXm2vDevice, bytes, &nativeDesc, layout.pitch, &mapped);
#else
        mapped = xm2v_buffer_new(gXm2vDevice, bytes, MTLResourceStorageModeShared, nullptr);
        if (mapped)
            handle = xm2v_buffer_new_iosurface_plane(mapped, &nativeDesc, 0, layout.pitch, false);
#endif
    }
    if (!handle) {
        if (mapped) xm2v_buffer_release(mapped);
        return nil;
    }
    XcmBuffer *backing = [[XcmBuffer alloc] initWithHandle:mapped device:device options:MTLResourceStorageModeShared];
    if (!backing) {
        xm2v_texture_release(handle);
        xm2v_buffer_release(mapped);
        return nil;
    }
#else
    const bool retainMapping = IOSurfaceGetPixelFormat(surface) == kXcmPlainBGRAIOSurface &&
                               IOSurfaceGetPlaneCount(surface) == 0;
    XcmBuffer *backing = xcmSeededBackingForSurface(device, surface, layout.base, layout.length, retainMapping);
    if (!backing) return nil;
    Xm2vTexture *handle = xm2v_buffer_new_iosurface_plane(backing->_handle, &nativeDesc, 0, layout.pitch, false);
    if (!handle) return nil;
#endif

    XcmTexture *texture = [[XcmTexture alloc] initWithHandle:handle device:device descriptor:copy];
    if (!texture) {
        xm2v_texture_release(handle);
        return nil;
    }
    CFRetain(surface);
    texture->_iosurface = surface;
#ifdef XR_RING
    texture->_ringBacking = backing;
    texture->_bufferBytesPerRow = layout.pitch;
#ifdef XCM_WINDOW_HANDOFF
    // If the IOSurface changed during plane creation, keep the allocation
    // but not the old contents. First use takes the normal locked refresh.
    if (transferred && IOSurfaceGetSeed(surface) == record.seed &&
        [texture recordIOSurfaceFreshnessAtSeed:record.seed generation:record.generation]) {
        static std::atomic<uint64_t> roots{0};
        const auto n = roots.fetch_add(1, std::memory_order_relaxed) + 1;
        if (n <= 8 || !(n % 128))
            os_log(OS_LOG_DEFAULT, "YUDI_WINDOW_ROOT count=%{public}llu sid=%{public}u seed=%{public}u bytes=%{public}llu",
                   (unsigned long long)n, record.sid, record.seed,
                   (unsigned long long)(record.row() * record.height));
    }
#endif
    if (xcmTraceOn())
        fprintf(stderr, "XCM ring IOSurface sid=%u width=%lu height=%lu pitch=%zu\n",
                IOSurfaceGetID(surface), (unsigned long)desc.width, (unsigned long)desc.height, layout.pitch);
    return texture;
#else
    texture->_seededIOSurfaceBacking = backing;
    if (xcmIsWindowServerScanoutPlane(surface)) {
        static std::atomic<unsigned> scanoutsLogged{0};
        if (scanoutsLogged.load(std::memory_order_relaxed) < 12 &&
            scanoutsLogged.fetch_add(1, std::memory_order_relaxed) < 12) {
            os_log(OS_LOG_DEFAULT, "YUDI_DISPLAY_PLANE_TEXTURE sid=%u %lux%lu pitch=%zu",
                   IOSurfaceGetID(surface), (unsigned long)desc.width, (unsigned long)desc.height, layout.pitch);
        }
        return texture;
    }
    static std::atomic<bool> logged{false};
    if (!logged.exchange(true, std::memory_order_relaxed)) {
        os_log(OS_LOG_DEFAULT, "YUDI_IOSURFACE_SEEDED_BGRA process=%{public}s %lux%lu pitch=%zu",
               getprogname(), (unsigned long)desc.width, (unsigned long)desc.height, layout.pitch);
    }
    return texture;
#endif
}

static bool xcmCanShareX420(MTLTextureDescriptor *desc, IOSurfaceRef surface, NSUInteger plane) {
    constexpr MTLPixelFormat ycbcr10_420_2p = static_cast<MTLPixelFormat>(505);
    const auto usage = desc.usage & ~MTLTextureUsagePixelFormatView;
    return desc.pixelFormat == ycbcr10_420_2p && usage == MTLTextureUsageShaderRead &&
           plane == 0 && IOSurfaceGetPixelFormat(surface) == kXcmX420IOSurface && IOSurfaceGetPlaneCount(surface) == 2 &&
           desc.textureType == MTLTextureType2D && desc.depth == 1 && desc.arrayLength == 1 &&
           desc.mipmapLevelCount == 1 && desc.sampleCount == 1 && desc.storageMode != MTLStorageModeMemoryless &&
           desc.width == IOSurfaceGetWidth(surface) && desc.height == IOSurfaceGetHeight(surface);
}

static XcmTexture *xcmNewYCbCrIOSurfaceTexture(id device, MTLTextureDescriptor *desc, IOSurfaceRef surface,
                                              NSUInteger plane, bool shareBacking) {
    if (IOSurfaceLock(surface, kIOSurfaceLockReadOnly, nullptr) != kIOReturnSuccess) return nil;
    void *rootBase = IOSurfaceGetBaseAddress(surface);
    const size_t allocSize = IOSurfaceGetAllocSize(surface);
    const size_t planeCount = IOSurfaceGetPlaneCount(surface);
    const OSType format = IOSurfaceGetPixelFormat(surface);
    const uint64_t width = IOSurfaceGetWidth(surface);
    const uint64_t height = IOSurfaceGetHeight(surface);
    const bool hasPlane = plane < planeCount;
    const bool planar = planeCount > 1;
    auto offset = [rootBase](void *base) -> uint64_t {
        const auto root = reinterpret_cast<uintptr_t>(rootBase);
        const auto planeAddress = reinterpret_cast<uintptr_t>(base);
        return root && planeAddress >= root ? planeAddress - root : 0;
    };
    const uint64_t lumaOffset = offset(hasPlane ? IOSurfaceGetBaseAddressOfPlane(surface, plane) : rootBase);
    const uint64_t lumaPitch = hasPlane ? IOSurfaceGetBytesPerRowOfPlane(surface, plane) : IOSurfaceGetBytesPerRow(surface);
    const uint64_t chromaOffset = planar ? offset(IOSurfaceGetBaseAddressOfPlane(surface, 1)) : 0;
    const uint64_t chromaPitch = planar ? IOSurfaceGetBytesPerRowOfPlane(surface, 1) : 0;
    char matrix[64] = {};
    if (CFTypeRef value = IOSurfaceCopyValue(surface, CFSTR("IOSurfaceYCbCrMatrix"))) {
        if (CFGetTypeID(value) == CFStringGetTypeID())
            CFStringGetCString(static_cast<CFStringRef>(value), matrix, sizeof(matrix), kCFStringEncodingUTF8);
        CFRelease(value);
    }

    uint64_t generation = xcmIOSurfaceRecoveryGeneration();
    const uint32_t seed = IOSurfaceGetSeed(surface);
    Xm2vBuffer *owned = !shareBacking && rootBase && allocSize
        ? xm2v_buffer_new(gXm2vDevice, allocSize, MTLResourceStorageModeShared, rootBase) : nullptr;
    uint32_t unlockSeed = 0;
    const bool unlocked = IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, &unlockSeed) == kIOReturnSuccess;
    XcmBuffer *backing = nil;
    if (shareBacking) {
        // The retained backing takes its own IOSurface lock while copying each submission's source.
        if (!unlocked || !chromaOffset || chromaOffset >= allocSize) return nil;
        backing = xcmSeededBackingForSurface(device, surface, rootBase, allocSize, true, &generation);
    } else if (owned) {
        backing = [[XcmBuffer alloc] initWithHandle:owned device:device options:MTLResourceStorageModeShared];
        if (!backing) xm2v_buffer_release(owned);
    }
    if (!backing) return nil;

    MTLTextureDescriptor *copy = [desc copy];
    copy.storageMode = MTLStorageModeShared;
    Xm2vTextureDesc nativeDesc;
    xcmFillTextureDesc(copy, nativeDesc);
    Xm2vTexture *handle = xm2v_buffer_new_texture_with_iosurface_ycbcr(
        backing->_handle, &nativeDesc, lumaOffset, lumaPitch, planar, format, plane, width, height,
        chromaOffset, chromaPitch, matrix[0] ? matrix : nullptr);
    if (!handle) {
        static std::atomic<unsigned> failures{0};
        if (!shareBacking && failures.fetch_add(1, std::memory_order_relaxed) < 10) {
            os_log_error(OS_LOG_DEFAULT,
                         "XnuCpuMetal: newTextureIOSurface YCbCr failed (sid=0x%x surfFmt=0x%x plane=%lu descFmt=%lu %lux%lu luma=(%llu,%llu) chroma=(%llu,%llu) mat=%{public}s): %{public}s",
                         IOSurfaceGetID(surface), format, (unsigned long)plane,
                         (unsigned long)desc.pixelFormat, (unsigned long)desc.width, (unsigned long)desc.height,
                         (unsigned long long)lumaOffset, (unsigned long long)lumaPitch,
                         (unsigned long long)chromaOffset, (unsigned long long)chromaPitch,
                         matrix[0] ? matrix : "(none)", xm2v_last_error() ?: "?");
        }
        return nil;
    }

    XcmTexture *texture = [[XcmTexture alloc] initWithHandle:handle device:device descriptor:copy];
    if (!texture) {
        xm2v_texture_release(handle);
        return nil;
    }
    CFRetain(surface);
    texture->_iosurface = surface;
    texture->_iosurfacePlane = plane;
    [texture setIOSurfaceYCbCrBackingGeneration:generation];
    if (shareBacking) {
        if (!xcmIOSurfaceSameGeneration(generation, xcmIOSurfaceRecoveryGeneration())) return nil;
        texture->_seededIOSurfaceBacking = backing;
        if (xcmTraceOn())
            fprintf(stderr, "XCM x420 shared backing sid=%u buffer=%p generation=%llu versioned=%d\n",
                    IOSurfaceGetID(surface), backing->_handle, (unsigned long long)generation,
                    xcmUseX420SourceRevision());
    } else {
        texture->_buffer = backing;
        if (unlocked && seed == unlockSeed)
            [texture recordIOSurfaceFreshnessAtSeed:seed generation:generation];
    }
    return texture;
}

static id xcmDev_newTextureIOSurface(id self, SEL, MTLTextureDescriptor *desc, IOSurfaceRef surface, NSUInteger plane) {
    if (xcmTraceOn()) fprintf(stderr, "XCM enter newTextureIOSurface desc=%p surf=%p plane=%lu\n", (__bridge void *)desc, surface, (unsigned long)plane);
    if (!gXm2vDevice || !desc) return nil;
    if (XcmTexture *seeded = xcmNewSeededBGRAIOSurfaceTexture(self, desc, surface, plane))
        return seeded;
    if (surface && xm2v_pixel_format_is_ycbcr((uint64_t)desc.pixelFormat)) {
        if (xcmCanShareX420(desc, surface, plane)) {
            if (XcmTexture *shared = xcmNewYCbCrIOSurfaceTexture(self, desc, surface, plane, true))
                return shared;
        }
        if (XcmTexture *texture = xcmNewYCbCrIOSurfaceTexture(self, desc, surface, plane, false))
            return texture;
    }
    // Force Shared storage internally so replaceRegion/getBytes sync with IOSurface directly.
    MTLTextureDescriptor *copy = [desc copy];
    copy.storageMode = MTLStorageModeShared;
    XcmTexture *tex = xcmDev_newTexture(self, nullptr, copy);
    const char *failureStage = "allocation";
    if (tex && surface) {
        CFRetain(surface);
        tex->_iosurface = surface;
        tex->_iosurfacePlane = plane;
        // A pure render target can define its first contents with Clear or
        // DontCare. Loads and readbacks still validate the mirror before use.
        if (![tex prepareIOSurfaceRead] && desc.usage != MTLTextureUsageRenderTarget) {
            failureStage = "initial-mirror";
            tex = nil;
        }
    }
    if (!tex) {
        static std::atomic<unsigned> reports{0};
        if (reports.load(std::memory_order_relaxed) < 20 &&
            reports.fetch_add(1, std::memory_order_relaxed) < 20) {
            uint32_t sid = surface ? IOSurfaceGetID(surface) : 0;
            uint32_t pf = surface ? IOSurfaceGetPixelFormat(surface) : 0;
            os_log_error(OS_LOG_DEFAULT,
                         "XnuCpuMetal: newTextureIOSurface failed (sid=0x%x surfFmt=0x%x plane=%lu descFmt=%lu %lux%lu usage=0x%lx origOpts=0x%lx stage=%{public}s)",
                         sid, pf, (unsigned long)plane, (unsigned long)desc.pixelFormat,
                         (unsigned long)desc.width, (unsigned long)desc.height,
                         (unsigned long)desc.usage, (unsigned long)desc.resourceOptions, failureStage);
        }
    }
    if (xcmTraceOn()) fprintf(stderr, "XCM newTextureIOSurface -> %p surf=%p plane=%lu\n", (__bridge void *)tex, surface, (unsigned long)plane);
    return tex;
}
static id xcmDev_newTextureIOSurfaceSlice(id self, SEL, MTLTextureDescriptor *desc, IOSurfaceRef surface, NSUInteger plane, NSUInteger slice) {
    (void)slice;
    return xcmDev_newTextureIOSurface(self, nullptr, desc, surface, plane);
}
static id xcmDev_newLibraryFromNSData(id self, NSData *nsdata, const char *origin, NSError **error) {
    if (!gXm2vDevice || !nsdata || nsdata.length == 0) {
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: newLibrary empty (origin=%{public}s data=%p len=%lu)",
                     origin ?: "?", (__bridge void *)nsdata, (unsigned long)nsdata.length);
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "empty library data");
        return nil;
    }
    Xm2vLibrary *lib = xm2v_library_new_with_data(gXm2vDevice, nsdata.bytes, nsdata.length);
    if (!lib) {
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: xm2v_library_new_with_data failed (origin=%{public}s len=%lu): %{public}s",
                     origin ?: "?", (unsigned long)nsdata.length, xm2v_last_error() ?: "?");
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Library load failed");
        return nil;
    }
    return [[XcmLibrary alloc] initWithHandle:lib device:self data:nsdata];
}
static id xcmDev_newLibraryWithData(id self, SEL, dispatch_data_t data, NSError **error) {
    if (!gXm2vDevice || !data) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "Null library data");
        return nil;
    }
    const void *buf = nullptr;
    size_t len = 0;
    dispatch_data_t contig = dispatch_data_create_map(data, &buf, &len);
    NSData *nsdata = nil;
    if (contig && buf && len > 0) {
        // dispatch_data_t is toll-free bridged to NSData; avoid copying 187 MB default.metallib into dirty heap.
        nsdata = (NSData *)contig;
    } else {
        size_t total = dispatch_data_get_size(data);
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: newLibraryWithData map returned empty (data=%p cls=%{public}s total=%zu buf=%p len=%zu)",
                     (__bridge void *)data, object_getClassName((id)data), total, buf, len);
        if (total > 0) {
            NSMutableData *flat = [NSMutableData dataWithCapacity:total];
            if (flat) {
                dispatch_data_apply(data, ^bool(dispatch_data_t, size_t, const void *ptr, size_t sz) {
                    [flat appendBytes:ptr length:sz];
                    return true;
                });
                nsdata = flat;
            }
        }
    }
    return xcmDev_newLibraryFromNSData(self, nsdata, "dispatch_data", error);
}
static id xcmDev_newLibraryWithURL(id self, SEL, NSURL *url, NSError **error) {
    if (!url) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorFileNotFound, "Nil library URL");
        return nil;
    }
    NSData *nsdata = [NSData dataWithContentsOfURL:url options:NSDataReadingMappedIfSafe error:error];
    if (!nsdata) {
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: newLibraryWithURL read failed (url=%{public}s): %{public}s",
                     url.path.UTF8String ?: "?", (error && *error) ? (*error).localizedDescription.UTF8String : "?");
        return nil;
    }
    return xcmDev_newLibraryFromNSData(self, nsdata, url.path.UTF8String ?: "url", error);
}
static id xcmDev_newLibraryWithFile(id self, SEL, NSString *filepath, NSError **error) {
    return xcmDev_newLibraryWithURL(self, nullptr, [NSURL fileURLWithPath:filepath], error);
}
static NSString *xcmQuoteArg(NSString *text) {
    if ([text rangeOfCharacterFromSet:[NSCharacterSet characterSetWithCharactersInString:@" \t\"\\'"]].location == NSNotFound)
        return text;
    NSString *escaped = [[text stringByReplacingOccurrencesOfString:@"\\" withString:@"\\\\"]
        stringByReplacingOccurrencesOfString:@"\"" withString:@"\\\""];
    return [NSString stringWithFormat:@"\"%@\"", escaped];
}

static NSString *xcmCompileArguments(MTLCompileOptions *options) {
    NSMutableArray<NSString *> *args = [NSMutableArray arrayWithObjects:@"--driver-mode=metal", @"-x", @"metal", nil];
    NSUInteger version = (options && options.languageVersion) ? (NSUInteger)options.languageVersion : (NSUInteger)MTLLanguageVersion3_1;
    unsigned major = (unsigned)(version >> 16), minor = (unsigned)(version & 0xffff);
    [args addObject:[NSString stringWithFormat:(major >= 3 ? @"-std=metal%u.%u" : @"-std=macos-metal%u.%u"), major, minor]];
    SEL modeSel = sel_registerName("mathMode"), fnSel = sel_registerName("mathFloatingPointFunctions");
    NSString *modeName = nil, *fnName = nil;
    if (options && [options respondsToSelector:modeSel] && [options respondsToSelector:fnSel]) {
        switch (((NSInteger (*)(id, SEL))objc_msgSend)(options, modeSel)) {
            case MTLMathModeSafe: modeName = @"safe"; break;
            case MTLMathModeRelaxed: modeName = @"relaxed"; break;
            case MTLMathModeFast: modeName = @"fast"; break;
        }
        switch (((NSInteger (*)(id, SEL))objc_msgSend)(options, fnSel)) {
            case MTLMathFloatingPointFunctionsFast: fnName = @"fast"; break;
            case MTLMathFloatingPointFunctionsPrecise: fnName = @"precise"; break;
        }
    }
    if (modeName && fnName) {
        [args addObject:[@"-fmetal-math-mode=" stringByAppendingString:modeName]];
        [args addObject:[@"-fmetal-math-fp32-functions=" stringByAppendingString:fnName]];
    } else {
        BOOL fast = options ? ((BOOL (*)(id, SEL))objc_msgSend)(options, sel_registerName("fastMathEnabled")) : YES;
        [args addObject:fast ? @"-ffast-math" : @"-fno-fast-math"];
    }
    if (options.preserveInvariance) [args addObject:@"-fpreserve-invariance"];
    if (options.optimizationLevel == MTLLibraryOptimizationLevelSize) [args addObject:@"-Os"];
    [options.preprocessorMacros enumerateKeysAndObjectsUsingBlock:^(NSString *name, NSObject *value, BOOL *) {
        [args addObject:xcmQuoteArg([NSString stringWithFormat:@"-D%@=%@", name, value])];
    }];
    [args addObject:xcmQuoteArg([@"-fmodules-cache-path=" stringByAppendingString:[NSTemporaryDirectory() stringByAppendingPathComponent:@"xcm-msl"]])];
    return [args componentsJoinedByString:@" "];
}

static id xcmDev_newDefaultLibraryWithBundle(id self, SEL, NSBundle *bundle, NSError **error) {
    NSURL *url = [bundle URLForResource:@"default" withExtension:@"metallib"];
    if (!url) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorFileNotFound, "Bundle has no default.metallib");
        return nil;
    }
    return xcmDev_newLibraryWithURL(self, nullptr, url, error);
}
static id xcmDev_newDefaultLibrary(id self, SEL) {
    return xcmDev_newDefaultLibraryWithBundle(self, nullptr, [NSBundle mainBundle], nil);
}
static id xcmDev_newLibraryWithSource(id self, SEL, NSString *source, MTLCompileOptions *options, NSError **error) {
    if (!source) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Nil source");
        return nil;
    }
    NSData *text = [source dataUsingEncoding:NSUTF8StringEncoding];
    NSString *argStr = xcmCompileArguments(options);
    const char *argC = argStr.UTF8String ?: "";
    uint64_t sourceBytes = (text.length + 1 + 3) & ~uint64_t(3);
    uint64_t optionBytes = strlen(argC) + 1;
    std::vector<uint8_t> req(16 + sourceBytes + optionBytes, 0);
    memcpy(req.data(), &sourceBytes, 8);
    memcpy(req.data() + 8, &optionBytes, 8);
    memcpy(req.data() + 16, text.bytes, text.length);
    memcpy(req.data() + 16 + sourceBytes, argC, optionBytes);
    NSString *warnings = nil, *failure = nil;
    NSData *metallib = xcmCodeGenRequest(13, req, &warnings, &failure);
    if (!metallib) {
        if (xcmTraceOn()) fprintf(stderr, "XCM newLibraryWithSource failed: %s\n", failure.UTF8String ?: "?");
        if (error) *error = [NSError errorWithDomain:MTLLibraryErrorDomain code:MTLLibraryErrorCompileFailure
                                            userInfo:@{NSLocalizedDescriptionKey: failure ?: @"Metal source compilation failed"}];
        return nil;
    }
    id<MTLLibrary> lib = xcmDev_newLibraryFromNSData(self, metallib, "source", error);
    if (lib && warnings.length && error)
        *error = [NSError errorWithDomain:MTLLibraryErrorDomain code:MTLLibraryErrorCompileWarning
                                 userInfo:@{NSLocalizedDescriptionKey: warnings}];
    return lib;
}
static void xcmDev_newLibraryWithSourceAsync(id self, SEL, NSString *source, MTLCompileOptions *options, MTLNewLibraryCompletionHandler handler) {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSError *err = nil;
        id<MTLLibrary> lib = xcmDev_newLibraryWithSource(self, nullptr, source, options, &err);
        if (handler) handler(lib, err);
    });
}
static id xcmDev_newLibraryWithStitched(id self, SEL, MTLStitchedLibraryDescriptor *d, NSError **error) {
    NSArray<MTLFunctionStitchingGraph *> *graphs = d.functionGraphs;
    NSArray<id<MTLFunction>> *functions = d.functions;
    if (!graphs.count || !functions.count) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Stitched library needs graphs and functions");
        return nil;
    }
    NSString *dag = [(id<XcmOriginalStitching>)self newDagStringWithGraphs:graphs];
    if (!dag.length) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Empty stitching DAG text");
        return nil;
    }
    std::vector<uint8_t> req;
    auto pushWord = [&](uint32_t v) {
        const uint8_t *b = (const uint8_t *)&v;
        req.insert(req.end(), b, b + 4);
    };
    const char *text = dag.UTF8String;
    pushWord(0x64616720); // 'dag '
    req.insert(req.end(), text, text + strlen(text) + 1);
    pushWord(0x6e756d66); // 'numf'
    pushWord((uint32_t)functions.count);
    for (id fn in functions) {
        NSData *bc = [fn isKindOfClass:[XcmFunction class]] ? xcmExtractFunctionBitcode((XcmFunction *)fn) : nil;
        if (!bc) {
            if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Missing bitcode for stitched function");
            return nil;
        }
        pushWord(0x62697463); // 'bitc'
        pushWord((uint32_t)bc.length);
        const uint8_t *b = (const uint8_t *)bc.bytes;
        req.insert(req.end(), b, b + bc.length);
    }
    // macOS 27 MTLCompilerObject::stitchFunctionDag trailing slots
    pushWord(0x6e756d73); pushWord(0); // 'nums'
    pushWord(0x7074666d); pushWord(0); // 'ptfm'
    pushWord(0x61726964); pushWord(0); // 'arid'

    NSString *warnings = nil, *failure = nil;
    NSData *metallib = xcmCodeGenRequest(14, req, &warnings, &failure);
    if (!metallib) {
        if (error) *error = [NSError errorWithDomain:MTLLibraryErrorDomain
                                                code:MTLLibraryErrorCompileFailure
                                            userInfo:@{NSLocalizedDescriptionKey: failure ?: @"Stitched library compilation failed"}];
        return nil;
    }
    return xcmDev_newLibraryFromNSData(self, metallib, "stitched", error);
}
static id xcmDev_newLibraryWithStitchedArchive(id self, SEL, MTLStitchedLibraryDescriptor *d, id, NSError **error) {
    return xcmDev_newLibraryWithStitched(self, nullptr, d, error);
}
static void xcmDev_newLibraryWithStitchedAsync(id self, SEL, MTLStitchedLibraryDescriptor *d, MTLNewLibraryCompletionHandler handler) {
    NSError *err = nil;
    id<MTLLibrary> lib = xcmDev_newLibraryWithStitched(self, nullptr, d, &err);
    if (handler) handler(lib, err);
}
static id xcmDev_newComputePSO(id self, SEL, id<MTLFunction> fn, NSError **error) {
    if (!gXm2vDevice || ![fn isKindOfClass:[XcmFunction class]] || !((XcmFunction *)fn)->_handle) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "Invalid function");
        return nil;
    }
    Xm2vComputePipeline *pso = xm2v_compute_pipeline_new(gXm2vDevice, ((XcmFunction *)fn)->_handle);
    if (!pso) {
        static int sCpsoFailLogs = 0;
        if (sCpsoFailLogs < 20) {
            sCpsoFailLogs++;
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: newComputePSO failed (fn=%{public}s): %{public}s",
                         fn.name.UTF8String ?: "?", xm2v_last_error() ?: "?");
        }
    }
    if (xcmTraceOn() || !pso) {
        fprintf(stderr, "XCM newComputePSO(%s) -> %p err=%s\n",
                fn.name.UTF8String ?: "?", (void *)pso, pso ? "ok" : xm2v_last_error());
    }
    if (!pso) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Compute PSO failed");
        return nil;
    }
    return [[XcmComputePipeline alloc] initWithHandle:pso device:self];
}
static id xcmDev_newComputePSOOpts(id self, SEL, id<MTLFunction> fn, MTLPipelineOption, MTLComputePipelineReflection **refl, NSError **error) {
    if (refl) *refl = nil;
    return xcmDev_newComputePSO(self, nullptr, fn, error);
}
static void xcmCollectLinkedFunctions(MTLLinkedFunctions *linked,
                                      std::vector<Xm2vFunction *> &pubOut,
                                      std::vector<Xm2vFunction *> &privOut) {
    if (!linked) return;
    auto push = [](NSArray<id<MTLFunction>> *arr, std::vector<Xm2vFunction *> &dst) {
        for (id fn in arr) {
            if ([fn isKindOfClass:[XcmFunction class]] && ((XcmFunction *)fn)->_handle)
                dst.push_back(((XcmFunction *)fn)->_handle);
        }
    };
    push(linked.functions, pubOut);
    push(linked.binaryFunctions, pubOut);
    push(linked.privateFunctions, privOut);
}

static id xcmDev_newComputePSODesc(id self, SEL, MTLComputePipelineDescriptor *desc, MTLPipelineOption opts, MTLComputePipelineReflection **refl, NSError **error) {
    (void)opts;
    if (refl) *refl = nil;
    if (!gXm2vDevice || !desc || ![desc.computeFunction isKindOfClass:[XcmFunction class]] || !((XcmFunction *)desc.computeFunction)->_handle) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "Invalid compute pipeline descriptor");
        return nil;
    }
    std::vector<Xm2vFunction *> pubLinked, privLinked;
    xcmCollectLinkedFunctions(desc.linkedFunctions, pubLinked, privLinked);
    Xm2vComputePipeline *pso = (pubLinked.empty() && privLinked.empty())
        ? xm2v_compute_pipeline_new(gXm2vDevice, ((XcmFunction *)desc.computeFunction)->_handle)
        : xm2v_compute_pipeline_new_with_linked(
              gXm2vDevice, ((XcmFunction *)desc.computeFunction)->_handle,
              pubLinked.empty() ? nullptr : pubLinked.data(), (uint32_t)pubLinked.size(),
              privLinked.empty() ? nullptr : privLinked.data(), (uint32_t)privLinked.size());
    if (!pso) {
        static int sCpsoDescFailLogs = 0;
        if (sCpsoDescFailLogs < 20) {
            sCpsoDescFailLogs++;
            os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: newComputePSODesc failed (fn=%{public}s): %{public}s",
                         desc.computeFunction.name.UTF8String ?: "?", xm2v_last_error() ?: "?");
        }
    }
    if (xcmTraceOn() || !pso) {
        fprintf(stderr, "XCM newComputePSODesc(%s, linked=%zu+%zu) -> %p err=%s\n",
                desc.computeFunction.name.UTF8String ?: "?", pubLinked.size(), privLinked.size(),
                (void *)pso, pso ? "ok" : xm2v_last_error());
    }
    if (!pso) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Compute PSO failed");
        return nil;
    }
    return [[XcmComputePipeline alloc] initWithHandle:pso device:self];
}
static void xcmDev_newComputePSOAsync(id self, SEL, id<MTLFunction> fn, void (^handler)(id<MTLComputePipelineState>, NSError *)) {
    NSError *err = nil;
    id pso = xcmDev_newComputePSO(self, nullptr, fn, &err);
    if (handler) handler(pso, err);
}
static id xcmDev_newRenderPSO(id self, SEL, MTLRenderPipelineDescriptor *desc, NSError **error) {
    if (!gXm2vDevice || !desc || ![desc.vertexFunction isKindOfClass:[XcmFunction class]] || !((XcmFunction *)desc.vertexFunction)->_handle) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorInternal, "Invalid render pipeline descriptor");
        return nil;
    }
    Xm2vRenderPipelineDesc rd = {};
    rd.vertex_function = ((XcmFunction *)desc.vertexFunction)->_handle;
    if (desc.fragmentFunction && [desc.fragmentFunction isKindOfClass:[XcmFunction class]])
        rd.fragment_function = ((XcmFunction *)desc.fragmentFunction)->_handle;
    std::vector<Xm2vFunction *> vPub, vPriv, fPub, fPriv;
    xcmCollectLinkedFunctions(desc.vertexLinkedFunctions, vPub, vPriv);
    xcmCollectLinkedFunctions(desc.fragmentLinkedFunctions, fPub, fPriv);
    rd.vertex_linked_functions = vPub.empty() ? nullptr : vPub.data();
    rd.vertex_linked_function_count = (uint32_t)vPub.size();
    rd.vertex_private_linked_functions = vPriv.empty() ? nullptr : vPriv.data();
    rd.vertex_private_linked_function_count = (uint32_t)vPriv.size();
    rd.fragment_linked_functions = fPub.empty() ? nullptr : fPub.data();
    rd.fragment_linked_function_count = (uint32_t)fPub.size();
    rd.fragment_private_linked_functions = fPriv.empty() ? nullptr : fPriv.data();
    rd.fragment_private_linked_function_count = (uint32_t)fPriv.size();
    rd.color_attachment_count = 8;
    for (int i = 0; i < 8; i++) {
        MTLRenderPipelineColorAttachmentDescriptor *ca = desc.colorAttachments[i];
        if (ca && ca.pixelFormat != MTLPixelFormatInvalid) {
            rd.color_attachments[i].pixel_format = (uint64_t)ca.pixelFormat;
            rd.color_attachments[i].blending_enabled = ca.isBlendingEnabled;
            rd.color_attachments[i].rgb_blend_op = (uint64_t)ca.rgbBlendOperation;
            rd.color_attachments[i].alpha_blend_op = (uint64_t)ca.alphaBlendOperation;
            rd.color_attachments[i].src_rgb_blend = (uint64_t)ca.sourceRGBBlendFactor;
            rd.color_attachments[i].dst_rgb_blend = (uint64_t)ca.destinationRGBBlendFactor;
            rd.color_attachments[i].src_alpha_blend = (uint64_t)ca.sourceAlphaBlendFactor;
            rd.color_attachments[i].dst_alpha_blend = (uint64_t)ca.destinationAlphaBlendFactor;
            rd.color_attachments[i].write_mask = (uint64_t)ca.writeMask;
        }
    }
    rd.depth_attachment_pixel_format = (uint64_t)desc.depthAttachmentPixelFormat;
    rd.stencil_attachment_pixel_format = (uint64_t)desc.stencilAttachmentPixelFormat;
    rd.sample_count = desc.rasterSampleCount;
    std::vector<Xm2vVertexAttribute> vattrs;
    std::vector<Xm2vVertexLayout> vlayouts;
    if (MTLVertexDescriptor *vd = desc.vertexDescriptor) {
        for (NSUInteger i = 0; i < 31; i++) {
            MTLVertexAttributeDescriptor *a = vd.attributes[i];
            if (a && a.format != MTLVertexFormatInvalid) {
                Xm2vVertexAttribute xa = {};
                xa.index = (uint32_t)i;
                xa.format = (uint64_t)a.format;
                xa.offset = (uint32_t)a.offset;
                xa.buffer_index = (uint32_t)a.bufferIndex;
                vattrs.push_back(xa);
            }
            MTLVertexBufferLayoutDescriptor *l = vd.layouts[i];
            if (l && (l.stride != 0 || l.stride == MTLBufferLayoutStrideDynamic)) {
                Xm2vVertexLayout xl = {};
                xl.index = (uint32_t)i;
                xl.dynamic_stride = (l.stride == MTLBufferLayoutStrideDynamic);
                xl.stride = xl.dynamic_stride ? 0 : (uint64_t)l.stride;
                xl.step_function = (uint64_t)l.stepFunction;
                xl.step_rate = (uint32_t)l.stepRate;
                vlayouts.push_back(xl);
            }
        }
    }
    rd.vertex_attributes = vattrs.empty() ? nullptr : vattrs.data();
    rd.vertex_attribute_count = (uint32_t)vattrs.size();
    rd.vertex_layouts = vlayouts.empty() ? nullptr : vlayouts.data();
    rd.vertex_layout_count = (uint32_t)vlayouts.size();
    Xm2vRenderPipeline *pso = xm2v_render_pipeline_new(gXm2vDevice, &rd);
    if (!pso) {
        // Retry once with unspecified declared function constants defaulted to zero
        // (QuartzCore/RenderBox omit default-false constants that gate stage_in attributes / color inputs).
        auto rebuildZeroRest = [](id fnObj) -> Xm2vFunction * {
            if (!fnObj || ![fnObj isKindOfClass:[XcmFunction class]]) return nullptr;
            XcmFunction *xf = (XcmFunction *)fnObj;
            if (!xf->_library || !xf->_library->_handle) return nullptr;
            NSString *srcName = xf->_sourceName ?: xf->_name;
            if (!srcName) return nullptr;
            std::vector<Xm2vConstant> constants;
            std::deque<std::string> nameStorage;
            std::deque<std::vector<uint8_t>> byteStorage;
            xcmExtractConstants(xf->_constantValues, constants, nameStorage, byteStorage);
            return xm2v_library_new_function_specialized_zero_rest(
                xf->_library->_handle, srcName.UTF8String,
                constants.empty() ? nullptr : constants.data(), (uint32_t)constants.size());
        };
        Xm2vFunction *zv = rebuildZeroRest(desc.vertexFunction);
        Xm2vFunction *zf = desc.fragmentFunction ? rebuildZeroRest(desc.fragmentFunction) : nullptr;
        if (zv || zf) {
            Xm2vRenderPipelineDesc rd2 = rd;
            if (zv) rd2.vertex_function = zv;
            if (zf) rd2.fragment_function = zf;
            pso = xm2v_render_pipeline_new(gXm2vDevice, &rd2);
            if (xcmTraceOn()) {
                fprintf(stderr, "XCM newRenderPSO zeroRest retry(v=%s,f=%s) -> %p err=%s\n",
                        desc.vertexFunction.name.UTF8String ?: "?",
                        desc.fragmentFunction.name.UTF8String ?: "-",
                        (void *)pso, pso ? "ok" : xm2v_last_error());
            }
            if (zv) xm2v_function_release(zv);
            if (zf) xm2v_function_release(zf);
        }
    }
    // If Metal's vertex/fragment shader declares a stage_in attribute or color input attachment
    // that the descriptor omitted (e.g. QuartzCore Vfx unused attribute 4, or sparse RenderBox
    // color attachments), fill the missing slot with a safe default and retry.
    for (int attempt = 0; !pso && attempt < 8; attempt++) {
        const char *err = xm2v_last_error();
        if (!err) break;
        unsigned missingIdx = 0;
        if (const char *va = strstr(err, "InvalidDescriptor(VertexAttribute { attribute: ")) {
            if (sscanf(va, "InvalidDescriptor(VertexAttribute { attribute: %u", &missingIdx) == 1 && missingIdx < 31) {
                bool exists = false;
                for (const auto &a : vattrs) if (a.index == missingIdx) { exists = true; break; }
                if (exists) break;
                uint32_t bufIdx = vlayouts.empty() ? 0 : vlayouts[0].index;
                if (vlayouts.empty()) {
                    Xm2vVertexLayout xl = {};
                    xl.index = 0; xl.stride = 16; xl.step_function = (uint64_t)MTLVertexStepFunctionConstant; xl.step_rate = 0;
                    vlayouts.push_back(xl);
                }
                Xm2vVertexAttribute xa = {};
                xa.index = missingIdx;
                xa.format = (uint64_t)MTLVertexFormatFloat4;
                xa.offset = 0;
                xa.buffer_index = bufIdx;
                vattrs.push_back(xa);
                rd.vertex_attributes = vattrs.data();
                rd.vertex_attribute_count = (uint32_t)vattrs.size();
                rd.vertex_layouts = vlayouts.data();
                rd.vertex_layout_count = (uint32_t)vlayouts.size();
                pso = xm2v_render_pipeline_new(gXm2vDevice, &rd);
                if (xcmTraceOn()) fprintf(stderr, "XCM newRenderPSO missing-vattr(%u) retry -> %p err=%s\n", missingIdx, (void *)pso, pso ? "ok" : xm2v_last_error());
                continue;
            }
        }
        if (const char *ca = strstr(err, "InvalidDescriptor(ColorAttachment { index: ")) {
            if (sscanf(ca, "InvalidDescriptor(ColorAttachment { index: %u", &missingIdx) == 1 && missingIdx < 8) {
                if (rd.color_attachments[missingIdx].pixel_format != 0) break;
                uint64_t fallbackFmt = rd.color_attachments[0].pixel_format ? rd.color_attachments[0].pixel_format : (uint64_t)MTLPixelFormatRGBA16Float;
                rd.color_attachments[missingIdx].pixel_format = fallbackFmt;
                rd.color_attachments[missingIdx].write_mask = (uint64_t)MTLColorWriteMaskAll;
                pso = xm2v_render_pipeline_new(gXm2vDevice, &rd);
                if (xcmTraceOn()) fprintf(stderr, "XCM newRenderPSO missing-color(%u) retry -> %p err=%s\n", missingIdx, (void *)pso, pso ? "ok" : xm2v_last_error());
                continue;
            }
        }
        break;
    }
    if (!pso) {
        static int sPsoFailLogs = 0;
        if (sPsoFailLogs < 20) {
            sPsoFailLogs++;
            os_log_error(OS_LOG_DEFAULT,
                         "XnuCpuMetal: newRenderPSO failed (v=%{public}s f=%{public}s fmt0=%llu): %{public}s",
                         desc.vertexFunction.name.UTF8String ?: "?",
                         desc.fragmentFunction.name.UTF8String ?: "-",
                         (unsigned long long)rd.color_attachments[0].pixel_format,
                         xm2v_last_error() ?: "?");
        }
    }
    if (xcmTraceOn() || !pso) {
        const auto &c0 = rd.color_attachments[0];
        fprintf(stderr, "XCM newRenderPSO(v=%s,f=%s, fmt0=%llu blend=%d[op=%llu/%llu rgb=%llu,%llu a=%llu,%llu] mask=0x%llx, vl=%zu+%zu, fl=%zu+%zu) -> %p err=%s\n",
                desc.vertexFunction.name.UTF8String ?: "?",
                desc.fragmentFunction.name.UTF8String ?: "-",
                (unsigned long long)c0.pixel_format, (int)c0.blending_enabled,
                (unsigned long long)c0.rgb_blend_op, (unsigned long long)c0.alpha_blend_op,
                (unsigned long long)c0.src_rgb_blend, (unsigned long long)c0.dst_rgb_blend,
                (unsigned long long)c0.src_alpha_blend, (unsigned long long)c0.dst_alpha_blend,
                (unsigned long long)c0.write_mask,
                vPub.size(), vPriv.size(), fPub.size(), fPriv.size(),
                (void *)pso, pso ? "ok" : xm2v_last_error());
        if (!pso && !vattrs.empty()) {
            fprintf(stderr, "  vattrs(%zu):", vattrs.size());
            for (const auto &a : vattrs) fprintf(stderr, " [idx=%u fmt=%llu off=%u buf=%u]", a.index, a.format, a.offset, a.buffer_index);
            fprintf(stderr, "\n  vlayouts(%zu):", vlayouts.size());
            for (const auto &l : vlayouts) fprintf(stderr, " [idx=%u stride=%llu dyn=%d step=%llu rate=%u]", l.index, l.stride, l.dynamic_stride, l.step_function, l.step_rate);
            fprintf(stderr, "\n");
        }
        if (!pso && desc.fragmentLinkedFunctions) {
            MTLLinkedFunctions *fl = desc.fragmentLinkedFunctions;
            fprintf(stderr, "  fl.functions=%lu binary=%lu private=%lu groups=%lu\n",
                    (unsigned long)fl.functions.count, (unsigned long)fl.binaryFunctions.count,
                    (unsigned long)fl.privateFunctions.count, (unsigned long)fl.groups.count);
            for (id fn in fl.functions)
                fprintf(stderr, "    fn: %s (%s)\n", object_getClassName(fn), [fn respondsToSelector:@selector(name)] ? [[fn name] UTF8String] : "?");
            for (id fn in fl.privateFunctions)
                fprintf(stderr, "    priv: %s (%s)\n", object_getClassName(fn), [fn respondsToSelector:@selector(name)] ? [[fn name] UTF8String] : "?");
            for (id fn in fl.binaryFunctions)
                fprintf(stderr, "    bin: %s (%s)\n", object_getClassName(fn), [fn respondsToSelector:@selector(name)] ? [[fn name] UTF8String] : "?");
        }
    }
    if (!pso) {
        if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorCompileFailure, "Render PSO failed");
        return nil;
    }
    XcmRenderPipeline *rp = [[XcmRenderPipeline alloc] initWithHandle:pso device:self];
    if (rp) {
        rp->_vName = [desc.vertexFunction.name copy];
        rp->_fName = [desc.fragmentFunction.name copy];
        rp->_blendEnabled = rd.color_attachments[0].blending_enabled ? YES : NO;
        rp->_writeMask = rd.color_attachments[0].write_mask;
        rp->_witnessRasterSamples = desc.rasterSampleCount;
        const auto &color = rd.color_attachments[0];
        rp->_witnessBlend[0] = color.rgb_blend_op;
        rp->_witnessBlend[1] = color.alpha_blend_op;
        rp->_witnessBlend[2] = color.src_rgb_blend;
        rp->_witnessBlend[3] = color.dst_rgb_blend;
        rp->_witnessBlend[4] = color.src_alpha_blend;
        rp->_witnessBlend[5] = color.dst_alpha_blend;
    }
    return rp;
}
static id xcmDev_newRenderPSOOpts(id self, SEL, MTLRenderPipelineDescriptor *desc, MTLPipelineOption, MTLRenderPipelineReflection **refl, NSError **error) {
    if (refl) *refl = nil;
    return xcmDev_newRenderPSO(self, nullptr, desc, error);
}
static id xcmDev_newSampler(id self, SEL, MTLSamplerDescriptor *desc) {
    if (!gXm2vDevice || !desc) return nil;
    Xm2vSamplerDesc sd = {};
    sd.min_filter = (uint64_t)desc.minFilter;
    sd.mag_filter = (uint64_t)desc.magFilter;
    sd.mip_filter = (uint64_t)desc.mipFilter;
    sd.s_address_mode = (uint64_t)desc.sAddressMode;
    sd.t_address_mode = (uint64_t)desc.tAddressMode;
    sd.r_address_mode = (uint64_t)desc.rAddressMode;
    sd.max_anisotropy = desc.maxAnisotropy;
    sd.compare_function = (uint64_t)desc.compareFunction;
    sd.lod_min_clamp = desc.lodMinClamp;
    sd.lod_max_clamp = desc.lodMaxClamp;
    sd.normalized_coordinates = desc.normalizedCoordinates;
    Xm2vSampler *s = xm2v_sampler_new(gXm2vDevice, &sd);
    return s ? [[XcmSampler alloc] initWithHandle:s device:self] : nil;
}
static id xcmDev_newDepthStencil(id self, SEL, MTLDepthStencilDescriptor *desc) {
    if (!gXm2vDevice || !desc) return nil;
    Xm2vDepthStencilDesc dsd = {};
    dsd.depth_compare_function = (uint64_t)desc.depthCompareFunction;
    dsd.depth_write_enabled = desc.isDepthWriteEnabled;
    auto fillStencil = [](MTLStencilDescriptor *s, Xm2vStencilDesc &dst) {
        if (!s) return;
        dst.enabled = true;
        dst.stencil_compare_function = (uint64_t)s.stencilCompareFunction;
        dst.stencil_failure_operation = (uint64_t)s.stencilFailureOperation;
        dst.depth_failure_operation = (uint64_t)s.depthFailureOperation;
        dst.depth_stencil_pass_operation = (uint64_t)s.depthStencilPassOperation;
        dst.read_mask = s.readMask;
        dst.write_mask = s.writeMask;
    };
    fillStencil(desc.frontFaceStencil, dsd.front_face_stencil);
    fillStencil(desc.backFaceStencil, dsd.back_face_stencil);
    Xm2vDepthStencil *ds = xm2v_depth_stencil_new(gXm2vDevice, &dsd);
    return ds ? [[XcmDepthStencil alloc] initWithHandle:ds device:self] : nil;
}
static id xcmDev_newEvent(id self, SEL) {
    if (!gXm2vDevice) return nil;
    Xm2vEvent *ev = xm2v_event_new(gXm2vDevice);
    return ev ? [[XcmEvent alloc] initWithHandle:ev device:self] : nil;
}
static id xcmDev_newSharedEvent(id self, SEL) {
    (void)self;
    if (!gXm2vDevice) return nil;
    Xm2vSharedEvent *ev = xm2v_shared_event_new(gXm2vDevice);
    return ev ? [[XcmSharedEvent alloc] initWithHandle:ev] : nil;
}
static id xcmDev_newSharedEventOpts(id self, SEL, NSUInteger options) {
    (void)options;
    return xcmDev_newSharedEvent(self, nullptr);
}
static id xcmDev_newSharedEventWithHandle(id self, SEL, MTLSharedEventHandle *handle) {
    (void)self;
    if (!gXm2vDevice || !handle || ![(id)handle isKindOfClass:[XcmSharedEventHandle class]]) return nil;
    Xm2vSharedEvent *ev = xm2v_shared_event_new_with_handle(gXm2vDevice, ((XcmSharedEventHandle *)handle)->_handle);
    return ev ? [[XcmSharedEvent alloc] initWithHandle:ev] : nil;
}
static id xcmDev_newFence(id self, SEL) {
    if (!gXm2vDevice) return nil;
    Xm2vFence *f = xm2v_fence_new(gXm2vDevice);
    return f ? [[XcmFence alloc] initWithHandle:f device:self] : nil;
}
static id xcmDev_newHeap(id self, SEL, MTLHeapDescriptor *desc) {
    if (xcmTraceOn()) fprintf(stderr, "XCM newHeap(size=%lu storage=%lu)\n", (unsigned long)(desc ? desc.size : 0), (unsigned long)(desc ? desc.storageMode : 0));
    if (!desc) return nil;
    return [[XcmHeap alloc] initWithDevice:self descriptor:desc];
}
static MTLSizeAndAlign xcmDev_heapTexSizeAndAlign(id, SEL, MTLTextureDescriptor *desc) {
    NSUInteger w = desc ? MAX(1ul, desc.width) : 1;
    NSUInteger h = desc ? MAX(1ul, desc.height) : 1;
    NSUInteger d = desc ? MAX(1ul, desc.depth) : 1;
    NSUInteger sz = ((w * h * d * 16 + 255) & ~255ul);
    return MTLSizeAndAlign{sz, 256};
}
static MTLSizeAndAlign xcmDev_heapBufSizeAndAlign(id, SEL, NSUInteger len, MTLResourceOptions) { return MTLSizeAndAlign{len, 256}; }

// Metal's loader picks a slice of a binary archive / fat metallib by [device targetDeviceArchitecture] (cpuType, cpuSubtype);
// nil asserts in +[MTLLoader sliceIDForDevice:...]. This device runs AIR (through metal2vulkan), so it names the AIR type.
static id xcmDev_targetDeviceArchitecture(id, SEL) {
    static id arch;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        int type = 0x01000017, subtype = 0;
        if (const char *e = getenv("XNU_CPU_METAL_ARCH_TYPE")) type = (int)strtol(e, nullptr, 0);
        if (const char *e = getenv("XNU_CPU_METAL_ARCH_SUBTYPE")) subtype = (int)strtol(e, nullptr, 0);
        // Metal's internal MTLTargetDeviceArchitecture (cpuType, subType, driverVersion), not the public MTLArchitecture.
        Class c = objc_getClass("MTLTargetDeviceArchitecture");
        if (c) {
            arch = [[c alloc] init];
            ((void (*)(id, SEL, unsigned))objc_msgSend)(arch, sel_registerName("setCpuType:"), (unsigned)type);
            ((void (*)(id, SEL, unsigned))objc_msgSend)(arch, sel_registerName("setSubType:"), (unsigned)subtype);
            unsigned long long dv = 0;
            if (const char *e = getenv("XNU_CPU_METAL_DRIVER_VERSION")) dv = strtoull(e, nullptr, 0);
            ((void (*)(id, SEL, unsigned long long))objc_msgSend)(arch, sel_registerName("setDriverVersion:"), dv);
        }
        if (xcmTraceOn()) fprintf(stderr, "XCM targetDeviceArchitecture -> %p (0x%x/%d)\n", (__bridge void *)arch, type, subtype);
    });
    return arch;
}

static MTLArgumentBuffersTier xcmDev_argBufTier(id, SEL) { return MTLArgumentBuffersTier2; }
static BOOL xcmDev_no(id, SEL) { return NO; }
static void xcmDev_noop(id, SEL) {}
static void xcmDev_noopBool(id, SEL, BOOL) {}
static void xcmDev_noopReserve(id, SEL, NSUInteger, NSUInteger *, NSUInteger) {}
static NSUInteger xcmDev_zeroU(id, SEL) { return 0; }
static NSUInteger xcmDev_zeroU1(id, SEL, NSUInteger) { return 0; }
static NSUInteger xcmDev_singleFPConfig(id, SEL) { return 0x54; }
static NSUInteger xcmDev_halfFPConfig(id, SEL) { return 0xe; }
static NSUInteger xcmDev_maxViewportCount(id, SEL) {
    return gXm2vDevice ? xm2v_device_max_viewports(gXm2vDevice) : 1;
}
static NSUInteger xcmDev_maxArgBufSamplers(id, SEL) { return 16; }
static MTLSize xcmDev_sparseTileSize(id, SEL, MTLTextureType, MTLPixelFormat, NSUInteger) { return MTLSizeMake(0, 0, 0); }
static MTLSize xcmDev_sparseTileSizePage(id, SEL, MTLTextureType, MTLPixelFormat, NSUInteger, NSInteger) { return MTLSizeMake(0, 0, 0); }
static MTLSize xcmDev_tileSizeSparse(id, SEL, NSInteger, MTLTextureType, MTLPixelFormat, NSUInteger) { return MTLSizeMake(0, 0, 0); }
static id xcmDev_nil1(id, SEL, id) { return nil; }
static id xcmDev_nilPtr1(id, SEL, void *) { return nil; }
static id xcmDev_nil2(id, SEL, id, BOOL) { return nil; }
static id xcmDev_nilResGrp(id, SEL, const id *, NSUInteger) { return nil; }
static id xcmDev_nilICB(id, SEL, id, NSUInteger, MTLResourceOptions) { return nil; }
static id xcmDev_nilTexNoCopy(id, SEL, void *, NSUInteger, id, id) { return nil; }
static BOOL xcmDev_noMapSample(id, SEL, void *, NSUInteger, NSUInteger) { return NO; }
static id xcmDev_newTilePSO(id, SEL, id, NSError **error) {
    if (error) *error = xcmError(MTLLibraryErrorDomain, MTLLibraryErrorUnsupported, "Tile render pipelines not supported on CPU device");
    return nil;
}
static void xcmDev_newTilePSOAsync(id self, SEL, id desc, void (^handler)(id, NSError *)) {
    NSError *err = nil;
    id pso = xcmDev_newTilePSO(self, nullptr, desc, &err);
    if (handler) handler(pso, err);
}
static id xcmDev_newBufferWithDescriptor(id self, SEL, id desc) NS_RETURNS_RETAINED;
static id xcmDev_newBufferWithDescriptor(id self, SEL, id desc) {
    if (!gXm2vDevice || !desc) return nil;
    NSUInteger len = [desc respondsToSelector:@selector(length)] ? ((NSUInteger (*)(id, SEL))objc_msgSend)(desc, @selector(length)) : 0;
    if (len == 0) return nil;
    MTLResourceOptions opts = [desc respondsToSelector:@selector(resourceOptions)]
        ? ((MTLResourceOptions (*)(id, SEL))objc_msgSend)(desc, @selector(resourceOptions)) : MTLResourceStorageModeShared;
    void *contents = [desc respondsToSelector:@selector(contents)] ? ((void *(*)(id, SEL))objc_msgSend)(desc, @selector(contents)) : nullptr;
    BOOL noCopy = [desc respondsToSelector:@selector(noCopy)] ? ((BOOL (*)(id, SEL))objc_msgSend)(desc, @selector(noCopy)) : NO;
    if (contents && noCopy) {
        typedef void (^XcmBufDealloc)(void *, NSUInteger);
        XcmBufDealloc dealloc = nil;
        if ([desc respondsToSelector:@selector(deallocator)])
            dealloc = ((XcmBufDealloc (*)(id, SEL))objc_msgSend)(desc, @selector(deallocator));
        return xcmDev_newBufferNoCopy(self, nullptr, contents, len, opts, dealloc);
    }
    if (contents) return xcmDev_newBufferBytes(self, nullptr, contents, len, opts);
    return xcmDev_newBufferLen(self, nullptr, len, opts);
}

static Class createBackendDeviceClass(void) {
    static Class cls = nil;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        Class base = objc_getClass("_MTLDevice");
        if (!base) base = [NSObject class];
        cls = objc_allocateClassPair(base, "XcmBackendDevice", 0);
        if (!cls) { cls = objc_getClass("XcmBackendDevice"); return; }

        struct Entry { const char *sel; IMP imp; const char *types; };
        static const Entry entries[] = {
            {"name", (IMP)xcmDev_name, "@16@0:8"},
            {"model", (IMP)xcmDev_name, "@16@0:8"},
            {"productName", (IMP)xcmDev_name, "@16@0:8"},
            {"targetDeviceArchitecture", (IMP)xcmDev_targetDeviceArchitecture, "@16@0:8"},
            {"registryID", (IMP)xcmDev_registryID, "Q16@0:8"},
            {"isLowPower", (IMP)xcmDev_isLowPower, "B16@0:8"},
            {"isHeadless", (IMP)xcmDev_isHeadless, "B16@0:8"},
            {"isRemovable", (IMP)xcmDev_isRemovable, "B16@0:8"},
            {"hasUnifiedMemory", (IMP)xcmDev_hasUnifiedMemory, "B16@0:8"},
            {"maxBufferLength", (IMP)xcmDev_maxBufferLength, "Q16@0:8"},
            {"maxThreadsPerThreadgroup", (IMP)xcmDev_maxThreadsPerThreadgroup, "{?=QQQ}16@0:8"},
            {"maxTextureWidth2D", (IMP)xcmDev_maxTex2D, "Q16@0:8"},
            {"maxTextureHeight2D", (IMP)xcmDev_maxTex2D, "Q16@0:8"},
            {"maxTextureWidth1D", (IMP)xcmDev_maxTex2D, "Q16@0:8"},
            {"maxTextureWidth3D", (IMP)xcmDev_maxTex3D, "Q16@0:8"},
            {"maxTextureHeight3D", (IMP)xcmDev_maxTex3D, "Q16@0:8"},
            {"maxTextureDepth3D", (IMP)xcmDev_maxTex3D, "Q16@0:8"},
            {"maxTextureLayers", (IMP)xcmDev_maxTexLayers, "Q16@0:8"},
            {"maxColorAttachments", (IMP)xcmDev_maxColorAtt, "Q16@0:8"},
            {"maxViewportCount", (IMP)xcmDev_maxViewportCount, "Q16@0:8"},
            {"maxArgumentBufferSamplerCount", (IMP)xcmDev_maxArgBufSamplers, "Q16@0:8"},
            {"maxThreadgroupMemoryLength", (IMP)xcmDev_maxTGMem, "Q16@0:8"},
            {"minimumLinearTextureAlignmentForPixelFormat:", (IMP)xcmDev_minLinearAlign, "Q24@0:8Q16"},
            {"minimumTextureBufferAlignmentForPixelFormat:", (IMP)xcmDev_minTileAlign, "Q24@0:8Q16"},
            {"linearTextureAlignmentBytes", (IMP)xcmDev_align16, "Q16@0:8"},
            {"iosurfaceTextureAlignmentBytes", (IMP)xcmDev_align16, "Q16@0:8"},
            {"iosurfaceReadOnlyTextureAlignmentBytes", (IMP)xcmDev_align16, "Q16@0:8"},
            {"deviceLinearTextureAlignmentBytes", (IMP)xcmDev_align16, "Q16@0:8"},
            {"deviceLinearReadOnlyTextureAlignmentBytes", (IMP)xcmDev_align16, "Q16@0:8"},
            {"readWriteTextureSupport", (IMP)xcmDev_rwTexTier, "Q16@0:8"},
            {"argumentBuffersSupport", (IMP)xcmDev_argBufTier, "Q16@0:8"},
            {"supportsSharedStorageTextures", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsRenderToLinearTextures", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsLinearTextureFromSharedBuffer", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsTextureSwizzle", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsNonPrivateDepthStencilTextures", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsUnalignedVertexFetch", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsBaseVertexInstanceDrawing", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsDepthClipMode", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsTextureCubeArray", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsNonUniformThreadgroupSize", (IMP)xcmDev_yes, "B16@0:8"},
            {"supportsProgrammableBlending", (IMP)xcmDev_yes, "B16@0:8"},
            {"isFramebufferReadSupported", (IMP)xcmDev_yes, "B16@0:8"},
            {"isDepth24Stencil8PixelFormatSupported", (IMP)xcmDev_no, "B16@0:8"},
            {"sparseTileSizeWithTextureType:pixelFormat:sampleCount:", (IMP)xcmDev_sparseTileSize, "{?=QQQ}40@0:8Q16Q24Q32"},
            {"sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:", (IMP)xcmDev_sparseTileSizePage, "{?=QQQ}48@0:8Q16Q24Q32q40"},
            {"tileSizeWithSparsePageSize:textureType:pixelFormat:sampleCount:", (IMP)xcmDev_tileSizeSparse, "{?=QQQ}48@0:8q16Q24Q32Q40"},
            {"supportsTextureSampleCount:", (IMP)xcmDev_supportsSampleCount, "B24@0:8Q16"},
            {"supportsSampleCount:", (IMP)xcmDev_supportsSampleCount, "B24@0:8Q16"},
            {"supportsFeatureSet:", (IMP)xcmDev_supportsFeatureSet, "B24@0:8Q16"},
            {"supportsFamily:", (IMP)xcmDev_supportsFamily, "B24@0:8q16"},
            {"singleFPConfig", (IMP)xcmDev_singleFPConfig, "Q16@0:8"},
            {"doubleFPConfig", (IMP)xcmDev_zeroU, "Q16@0:8"},
            {"halfFPConfig", (IMP)xcmDev_halfFPConfig, "Q16@0:8"},
            {"metalAssertionsEnabled", (IMP)xcmDev_no, "B16@0:8"},
            {"setMetalAssertionsEnabled:", (IMP)xcmDev_noopBool, "v20@0:8B16"},
            {"copyIOSurfaceSharedTextureProperties:", (IMP)xcmDev_nil1, "@24@0:8@16"},
            {"mapShaderSampleBufferWithBuffer:capacity:size:", (IMP)xcmDev_noMapSample, "B40@0:8^{?=III}16Q24Q32"},
            {"unmapShaderSampleBuffer", (IMP)xcmDev_noop, "v16@0:8"},
            {"newBufferWithDescriptor:", (IMP)xcmDev_newBufferWithDescriptor, "@24@0:8@16"},
            {"newBufferWithIOSurface:", (IMP)xcmDev_nilPtr1, "@24@0:8^{__IOSurface=}16"},
            {"newIndirectCommandBufferWithDescriptor:maxCount:options:", (IMP)xcmDev_nilICB, "@40@0:8@16Q24Q32"},
            {"newIndirectComputeCommandEncoderWithBuffer:", (IMP)xcmDev_nil1, "@24@0:8@16"},
            {"newIndirectRenderCommandEncoderWithBuffer:", (IMP)xcmDev_nil1, "@24@0:8@16"},
            {"newRenderPipelineStateWithTileDescriptor:error:", (IMP)xcmDev_newTilePSO, "@32@0:8@16^@24"},
            {"newRenderPipelineStateWithTileDescriptor:completionHandler:", (IMP)xcmDev_newTilePSOAsync, "v32@0:8@16@?24"},
            {"newResourceGroupFromResources:count:", (IMP)xcmDev_nilResGrp, "@32@0:8r^@16Q24"},
            {"newTextureLayoutWithDescriptor:isHeapOrBufferBacked:", (IMP)xcmDev_nil2, "@28@0:8@16B24"},
            {"newTextureWithBytesNoCopy:length:descriptor:deallocator:", (IMP)xcmDev_nilTexNoCopy, "@48@0:8^v16Q24@32@?40"},
            {"newVisibleFunctionTableWithDescriptor:", (IMP)xcmDev_nil1, "@24@0:8@16"},
            {"reserveResourceIndicesForResourceType:indices:indexCount:", (IMP)xcmDev_noopReserve, "v40@0:8Q16^Q24Q32"},
            {"resourcePatchingTypeForResourceType:", (IMP)xcmDev_zeroU1, "Q24@0:8Q16"},
            {"newCommandQueue", (IMP)xcmDev_newCommandQueue, "@16@0:8"},
            {"newCommandQueueWithMaxCommandBufferCount:", (IMP)xcmDev_newCommandQueueMax, "@24@0:8Q16"},
            {"newBufferWithLength:options:", (IMP)xcmDev_newBufferLen, "@32@0:8Q16Q24"},
            {"newBufferWithBytes:length:options:", (IMP)xcmDev_newBufferBytes, "@40@0:8^v16Q24Q32"},
            {"newBufferWithBytesNoCopy:length:options:deallocator:", (IMP)xcmDev_newBufferNoCopy, "@48@0:8^v16Q24Q32@?40"},
            {"xcmNoCopyStats", (IMP)xcmDev_noCopyStats, "@16@0:8"},
            {"newTextureWithDescriptor:", (IMP)xcmDev_newTexture, "@24@0:8@16"},
            {"newTextureWithDescriptor:iosurface:plane:", (IMP)xcmDev_newTextureIOSurface, "@40@0:8@16^{__IOSurface=}24Q32"},
            {"newTextureWithDescriptor:iosurface:plane:slice:", (IMP)xcmDev_newTextureIOSurfaceSlice, "@48@0:8@16^{__IOSurface=}24Q32Q40"},
            {"newDefaultLibrary", (IMP)xcmDev_newDefaultLibrary, "@16@0:8"},
            {"newDefaultLibraryWithBundle:error:", (IMP)xcmDev_newDefaultLibraryWithBundle, "@32@0:8@16^@24"},
            {"newLibraryWithSource:options:error:", (IMP)xcmDev_newLibraryWithSource, "@40@0:8@16@24^@32"},
            {"newLibraryWithSource:options:completionHandler:", (IMP)xcmDev_newLibraryWithSourceAsync, "v40@0:8@16@24@?32"},
            {"newLibraryWithData:error:", (IMP)xcmDev_newLibraryWithData, "@32@0:8@16^@24"},
            {"newLibraryWithURL:error:", (IMP)xcmDev_newLibraryWithURL, "@32@0:8@16^@24"},
            {"newLibraryWithFile:error:", (IMP)xcmDev_newLibraryWithFile, "@32@0:8@16^@24"},
            {"newLibraryWithStitchedDescriptor:error:", (IMP)xcmDev_newLibraryWithStitched, "@32@0:8@16^@24"},
            {"newLibraryWithStitchedDescriptor:destinationBinaryArchive:error:", (IMP)xcmDev_newLibraryWithStitchedArchive, "@40@0:8@16@24^@32"},
            {"newLibraryWithStitchedDescriptor:completionHandler:", (IMP)xcmDev_newLibraryWithStitchedAsync, "v32@0:8@16@?24"},
            {"newComputePipelineStateWithFunction:error:", (IMP)xcmDev_newComputePSO, "@32@0:8@16^@24"},
            {"newComputePipelineStateWithFunction:options:reflection:error:", (IMP)xcmDev_newComputePSOOpts, "@48@0:8@16Q24^@32^@40"},
            {"newComputePipelineStateWithDescriptor:options:reflection:error:", (IMP)xcmDev_newComputePSODesc, "@48@0:8@16Q24^@32^@40"},
            {"newComputePipelineStateWithFunction:completionHandler:", (IMP)xcmDev_newComputePSOAsync, "v32@0:8@16@?24"},
            {"newRenderPipelineStateWithDescriptor:error:", (IMP)xcmDev_newRenderPSO, "@32@0:8@16^@24"},
            {"newRenderPipelineStateWithDescriptor:options:reflection:error:", (IMP)xcmDev_newRenderPSOOpts, "@48@0:8@16Q24^@32^@40"},
            {"newSamplerStateWithDescriptor:", (IMP)xcmDev_newSampler, "@24@0:8@16"},
            {"newDepthStencilStateWithDescriptor:", (IMP)xcmDev_newDepthStencil, "@24@0:8@16"},
            {"newEvent", (IMP)xcmDev_newEvent, "@16@0:8"},
            {"newSharedEvent", (IMP)xcmDev_newSharedEvent, "@16@0:8"},
            {"newSharedEventWithOptions:", (IMP)xcmDev_newSharedEventOpts, "@24@0:8Q16"},
            {"newSharedEventWithHandle:", (IMP)xcmDev_newSharedEventWithHandle, "@24@0:8@16"},
            {"newFence", (IMP)xcmDev_newFence, "@16@0:8"},
            {"newHeapWithDescriptor:", (IMP)xcmDev_newHeap, "@24@0:8@16"},
            {"heapTextureSizeAndAlignWithDescriptor:", (IMP)xcmDev_heapTexSizeAndAlign, "{?=QQ}24@0:8@16"},
            {"heapBufferSizeAndAlignWithLength:options:", (IMP)xcmDev_heapBufSizeAndAlign, "{?=QQ}32@0:8Q16Q24"},
        };
        for (const auto &e : entries)
            class_addMethod(cls, sel_registerName(e.sel), e.imp, e.types);
        Protocol *mtlDevProto = objc_getProtocol("MTLDevice");
        if (mtlDevProto) class_addProtocol(cls, mtlDevProto);
        // MTLAddDevice asserts [newDevice conformsToProtocol:@protocol(MTLDeviceSPI)] (Metal's own device list).
        Protocol *mtlDevSPI = objc_getProtocol("MTLDeviceSPI");
        if (!mtlDevSPI) fprintf(stderr, "XnuCpuMetal: no MTLDeviceSPI protocol in the runtime\n");
        if (mtlDevSPI) class_addProtocol(cls, mtlDevSPI);
        objc_registerClassPair(cls);
    });
    return cls;
}

static void fillBaseLimits(id device) {
    Class base = objc_getClass("_MTLDevice");
    SEL limitsSel = sel_registerName("limits");
    if (!base || !device || ![device isKindOfClass:base] || !class_getInstanceMethod(base, limitsSel)) return;
    uint8_t *limits = ((uint8_t *(*)(id, SEL))objc_msgSend)(device, limitsSel);
    ptrdiff_t at = limits - (uint8_t *)(__bridge void *)device;
    ptrdiff_t instance = (ptrdiff_t)class_getInstanceSize(base);
    if (!limits || at <= 0 || at >= instance) return;
    ptrdiff_t end = instance;
    bool found = false;
    unsigned count = 0;
    Ivar *ivars = class_copyIvarList(base, &count);
    for (unsigned i = 0; i < count; i++) {
        ptrdiff_t off = ivar_getOffset(ivars[i]);
        if (off == at) found = true;
        else if (off > at && off < end) end = off;
    }
    free(ivars);
    if (!found || end - at < 8) return;
    size_t size = (size_t)(end - at);
    struct LimitVal { const char *sel; uint64_t val; };
    const LimitVal kLimits[] = {
        {"maxTextureWidth1D", 16384},
        {"maxTextureWidth2D", 16384},
        {"maxTextureHeight2D", 16384},
        {"maxTextureWidth3D", 2048},
        {"maxTextureHeight3D", 2048},
        {"maxTextureDepth3D", 2048},
        {"maxTextureLayers", 2048},
        {"maxColorAttachments", 8},
        {"maxThreadgroupMemoryLength", 32768},
        {"maxBufferLength", xcmDev_maxBufferLength(device, nullptr)},
        {"maxFramebufferStorageBits", 512},
        {"maxTotalComputeThreadsPerThreadgroup", 1024},
        {"maxComputeSamplers", 16},
        {"maxFragmentSamplers", 16},
        {"maxVertexSamplers", 16},
        {"maxComputeTextures", 128},
        {"maxFragmentTextures", 128},
        {"maxVertexTextures", 128},
        {"maxComputeBuffers", 31},
        {"maxFragmentBuffers", 31},
        {"maxVertexBuffers", 31},
        {"maxVertexAttributes", 31},
        {"maxInterpolants", 32},
        {"maxViewports", xcmDev_maxViewportCount(device, nullptr)},
        {"maxCustomSamplePositions", 0},
        {"linearTextureAlignmentBytes", 64},
        {"linearTextureArrayAlignmentBytes", 16},
        {"linearTextureArrayAlignmentSlice", 128},
        {"minConstantBufferAlignmentBytes", 4},
        {"minBufferNoCopyAlignmentBytes", 4096},
        {"maxComputeThreadgroupMemoryAlignmentBytes", 16},
    };
    for (const auto &lv : kLimits) {
        SEL s = sel_registerName(lv.sel);
        Method orig = class_getInstanceMethod(base, s);
        if (!orig || method_getNumberOfArguments(orig) != 2) continue;
        char ret = method_getTypeEncoding(orig)[0];
        if (ret != 'Q' && ret != 'I') continue;
        auto getter = (NSUInteger (*)(id, SEL))method_getImplementation(orig);
        for (size_t off = 0; off + 4 <= size; off += 4) {
            uint32_t saved;
            memcpy(&saved, limits + off, 4);
            uint32_t marker = 0x5a17c000u | (uint32_t)(off & 0xfff);
            memcpy(limits + off, &marker, 4);
            NSUInteger seen = getter(device, s);
            memcpy(limits + off, &saved, 4);
            if ((uint32_t)seen != marker || (seen >> 32) != 0) continue;
            bool wide = false;
            if (off + 8 <= size) {
                uint32_t next, one = 1;
                memcpy(&next, limits + off + 4, 4);
                memcpy(limits + off, &marker, 4);
                memcpy(limits + off + 4, &one, 4);
                wide = (getter(device, s) >> 32) == 1;
                memcpy(limits + off, &saved, 4);
                memcpy(limits + off + 4, &next, 4);
            }
            if (wide) {
                memcpy(limits + off, &lv.val, 8);
            } else {
                uint32_t narrow = lv.val > UINT32_MAX ? UINT32_MAX : (uint32_t)lv.val;
                memcpy(limits + off, &narrow, 4);
            }
            break;
        }
    }
}

#ifndef XR_RING
static uintptr_t xcmLoadDirectDriver(const std::string &dylibPath) {
    if (dylibPath.empty()) return 0;
    void *handle = dlopen(dylibPath.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (!handle) {
        const char *err = dlerror();
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: dlopen(%{public}s) failed: %{public}s",
                     dylibPath.c_str(), err ?: "?");
        return 0;
    }
    // VK_LUNARG_direct_driver_loading requires ICD loader interface version >= 7
    // (Mesa lavapipe and Venus support v7; older ICDs like MoltenVK 1.4.2 report v5
    // and fall back to manifest-based loading).
    using Negotiate = int32_t (*)(uint32_t *);
    uint32_t ver = 7;
    auto negotiate = xcmLoadFunction<Negotiate>(handle, "vk_icdNegotiateLoaderICDInterfaceVersion");
    if (!negotiate || negotiate(&ver) != 0 || ver < 7) {
        return 0;
    }
    /*
     * The Vulkan loader calls this callback with `blraaz`, so preserve its IA
     * signature. Carry it as integer bits to avoid a function/data pointer ABI
     * conversion dropping or reinterpreting the signature in Rust.
     */
    using GetInstanceProcAddr = void *(*)(void *, const char *);
    auto getInstanceProcAddr = xcmLoadFunction<GetInstanceProcAddr>(handle, "vk_icdGetInstanceProcAddr");
    if (!getInstanceProcAddr) {
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: dlsym(vk_icdGetInstanceProcAddr) in %{public}s failed",
                     dylibPath.c_str());
        return 0;
    }
    uintptr_t bits = 0;
    static_assert(sizeof(bits) == sizeof(getInstanceProcAddr));
    memcpy(&bits, &getInstanceProcAddr, sizeof(bits));
    return bits;
}

static std::string xcmResolveIcdLibraryPath(const std::string &icdJsonPath) {
    if (icdJsonPath.empty() || icdJsonPath.find(':') != std::string::npos) return {};
    NSData *data = [NSData dataWithContentsOfFile:@(icdJsonPath.c_str())];
    if (!data) return {};
    id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    if (![obj isKindOfClass:[NSDictionary class]]) return {};
    id icd = ((NSDictionary *)obj)[@"ICD"];
    if (![icd isKindOfClass:[NSDictionary class]]) return {};
    id libPath = ((NSDictionary *)icd)[@"library_path"];
    if (![libPath isKindOfClass:[NSString class]] || [(NSString *)libPath length] == 0) return {};
    NSString *lp = (NSString *)libPath;
    if ([lp hasPrefix:@"/"]) return lp.fileSystemRepresentation;
    NSString *dir = [@(icdJsonPath.c_str()) stringByDeletingLastPathComponent];
    NSString *full = [[dir stringByAppendingPathComponent:lp] stringByStandardizingPath];
    return full.fileSystemRepresentation;
}

#endif

extern "C" id xnu_cpu_metal_open_device_direct(const char *loader, uintptr_t direct_driver_pfn,
                                               const char *icd_json, const char *cache_dir, unsigned port) {
    if (gSingletonDevice) return gSingletonDevice;
    gXm2vDevice = xm2v_device_open_direct(loader, direct_driver_pfn, icd_json, cache_dir);
    if (!gXm2vDevice) {
        const char *err = xm2v_last_error();
        fprintf(stderr, "XnuCpuMetal: xm2v_device_open failed (cache=%s): %s\n", cache_dir ?: "(null)", err ?: "?");
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: xm2v_device_open failed (prog=%{public}s uid=%u cache=%{public}s): %{public}s",
                     getprogname(), (unsigned)getuid(), cache_dir ?: "(null)", err ?: "?");
        return nil;
    }
    if (port) {
        uint64_t rid = 0;
        if (IORegistryEntryGetRegistryEntryID(port, &rid) == KERN_SUCCESS && rid != 0)
            gRegistryID = rid;
    }
    Class cls = createBackendDeviceClass();
    id dev = [[cls alloc] init];
    fillBaseLimits(dev);
    xcm_iogpu::install(dev, port);
    gSingletonDevice = dev;
    return dev;
}

extern "C" id xnu_cpu_metal_open_device(const char *loader, const char *icd_json, const char *cache_dir, unsigned port) {
    return xnu_cpu_metal_open_device_direct(loader, 0, icd_json, cache_dir, port);
}

/* ======================== Bundle Principal Class ======================== */

@interface XnuCpuMetalDevice : IOGPUMetalDevice
- (id)initWithAcceleratorPort:(unsigned)port;
- (id)initWithAcceleratorPort:(unsigned)port options:(unsigned long long)options;
@end

@implementation XnuCpuMetalDevice

- (id)initWithAcceleratorPort:(unsigned)port options:(unsigned long long)options {
    (void)options;
    return [self initWithAcceleratorPort:port];
}

- (id)initWithAcceleratorPort:(unsigned)port {
    static NSMutableArray *kept;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ kept = [NSMutableArray array]; });
    @synchronized(kept) { [kept addObject:self]; }

#ifdef XR_RING
    // The host owns Vulkan, driver selection and caches. No guest ICD is used.
    [[NSUserDefaults standardUserDefaults] registerDefaults:@{@"CAEnableIOSurfaceCompression": @NO}];
    return xnu_cpu_metal_open_device_direct(nullptr, 0, nullptr, nullptr, port);
#else
    Dl_info info = {};
    std::string contentsDir;
    if (dladdr((const void *)&xnu_cpu_metal_open_device, &info) && info.dli_fname) {
        std::string execPath(info.dli_fname);
        size_t pos = execPath.rfind("/MacOS/");
        if (pos != std::string::npos) contentsDir = execPath.substr(0, pos);
    }

    std::string loader = contentsDir.empty() ? "libvulkan.1.dylib" : (contentsDir + "/Frameworks/libvulkan.1.dylib");
    std::string lvpIcd = contentsDir.empty() ? "" : (contentsDir + "/Resources/lvp_icd.aarch64.json");
    std::string venusIcd = contentsDir.empty() ? "" : (contentsDir + "/Resources/virtio_icd.aarch64.json");
    std::string lvpDylib = contentsDir.empty() ? "" : (contentsDir + "/Frameworks/libvulkan_lvp.dylib");
    std::string venusDylib = contentsDir.empty() ? "" : (contentsDir + "/Frameworks/libvulkan_virtio.dylib");

    // The overrides name code to load into the process: never honoured where the environment is not the process's own
    // (set-id programs), as dyld ignores DYLD_* there.
    auto xcmEnv = [](const char *name) -> const char * { return issetugid() ? nullptr : getenv(name); };
    const char *envLoader = xcmEnv("XNU_CPU_METAL_LOADER");
    if (envLoader && envLoader[0]) loader = envLoader;
    const char *envDriver = xcmEnv("XNU_CPU_METAL_DRIVER");
    const char *envIcd = xcmEnv("XNU_CPU_METAL_ICD");
    const char *envBackend = xcmEnv("XNU_CPU_METAL_BACKEND");

    bool useVenus = false;
    bool forcedBackend = false;
    bool customDriver = (envDriver && envDriver[0]) || (envIcd && envIcd[0]);
    std::string directDylib;
    std::string icdJson;
    if (envDriver && envDriver[0]) {
        directDylib = envDriver;
    } else if (envIcd && envIcd[0]) {
        icdJson = envIcd;
        // Single-ICD JSON: resolve library_path and load via VK_LUNARG_direct_driver_loading
        // (works in secure mode and avoids scanning icd.d). Multi-ICD colon lists fall back to env.
        directDylib = xcmResolveIcdLibraryPath(icdJson);
    } else {
        if (envBackend && strcasecmp(envBackend, "venus") == 0) {
            useVenus = true;
            forcedBackend = true;
        } else if (envBackend && strcasecmp(envBackend, "lavapipe") == 0) {
            useVenus = false;
            forcedBackend = true;
        } else {
            io_service_t drmSvc = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("XnuDrm"));
            if (drmSvc) {
                IOObjectRelease(drmSvc);
                struct stat st = {};
                if (!venusDylib.empty() && stat(venusDylib.c_str(), &st) == 0) useVenus = true;
            }
        }
        directDylib = useVenus ? venusDylib : lvpDylib;
        icdJson = useVenus ? venusIcd : lvpIcd;
    }

    // IOSurfaces read/written by this Metal device must be linear uncompressed rows (WindowServer/QuartzCore).
    // Use in-memory NSRegistrationDomain (never persisted to any app's plist on disk).
    [[NSUserDefaults standardUserDefaults] registerDefaults:@{@"CAEnableIOSurfaceCompression": @NO}];

    char cacheDir[512] = {};
    auto tryCacheDir = [&](const char *path) -> bool {
        if (!path || !path[0]) return false;
        mkdir(path, 0700);
        // Verify actual file-creation permission (matches metal2vulkan ShaderCache write probe;
        // prevents WindowServer uid=88 from failing on root-owned or sandboxed directories).
        char probe[560];
        snprintf(probe, sizeof(probe), "%s/.xcm_probe_%d", path, (int)getpid());
        int fd = open(probe, O_CREAT | O_WRONLY | O_TRUNC, 0600);
        if (fd >= 0) {
            close(fd);
            unlink(probe);
            strlcpy(cacheDir, path, sizeof(cacheDir));
            return true;
        }
        return false;
    };
    const char *envCache = getenv("XNU_CPU_METAL_CACHE_DIR");
    if (!tryCacheDir(envCache)) {
        char darwinCache[512] = {};
        bool ok = false;
        if (confstr(_CS_DARWIN_USER_CACHE_DIR, darwinCache, sizeof(darwinCache) - 32) > 0) {
            strlcat(darwinCache, "xnu-cpu-metal-m2v", sizeof(darwinCache));
            ok = tryCacheDir(darwinCache);
        }
        if (!ok && confstr(_CS_DARWIN_USER_TEMP_DIR, darwinCache, sizeof(darwinCache) - 32) > 0) {
            strlcat(darwinCache, "xnu-cpu-metal-m2v", sizeof(darwinCache));
            ok = tryCacheDir(darwinCache);
        }
        if (!ok) {
            NSString *tmp = NSTemporaryDirectory();
            if (tmp.length > 0) {
                snprintf(darwinCache, sizeof(darwinCache), "%s/xnu-cpu-metal-%u", tmp.fileSystemRepresentation, (unsigned)getuid());
                ok = tryCacheDir(darwinCache);
            }
        }
        if (!ok) {
            char fallback[128];
            snprintf(fallback, sizeof(fallback), "/var/tmp/xnu-cpu-metal-%u", (unsigned)getuid());
            ok = tryCacheDir(fallback);
        }
        if (!ok) {
            char fallback[128];
            snprintf(fallback, sizeof(fallback), "/tmp/xnu-cpu-metal-%u", (unsigned)getuid());
            tryCacheDir(fallback);
        }
    }

    auto configureLavapipeEnv = [&]() {
        // Configure Mesa lavapipe LLVM JIT disk cache (bounded, overridable by caller).
        if (cacheDir[0]) {
            char mesaCache[544];
            snprintf(mesaCache, sizeof(mesaCache), "%s/mesa", cacheDir);
            mkdir(mesaCache, 0700);
            setenv("MESA_SHADER_CACHE_DIR", mesaCache, 0);
        }
        setenv("MESA_SHADER_CACHE_MAX_SIZE", "256M", 0);

        // Multi-VM safe lavapipe thread default: 0 (inline, no worker threads) on 1-CPU hosts,
        // capped at 2 on multi-core hosts; always overridable via LP_NUM_THREADS.
        if (!getenv("LP_NUM_THREADS")) {
            int ncpu = 1;
            size_t sz = sizeof(ncpu);
            if (sysctlbyname("hw.ncpu", &ncpu, &sz, nullptr, 0) != 0 || ncpu < 1) ncpu = 1;
            int lpThreads = (ncpu <= 1) ? 0 : (ncpu > 2 ? 2 : ncpu);
            char buf[16];
            snprintf(buf, sizeof(buf), "%d", lpThreads);
            setenv("LP_NUM_THREADS", buf, 0);
        }
    };

    if (!customDriver && !useVenus) configureLavapipeEnv();

    uintptr_t directPfn = directDylib.empty() ? 0 : xcmLoadDirectDriver(directDylib);
    id dev = nil;
    if (directPfn || !icdJson.empty()) {
        dev = xnu_cpu_metal_open_device_direct(loader.c_str(), directPfn, icdJson.c_str(), cacheDir, port);
    }
    if (!dev && useVenus && !forcedBackend && !customDriver && !lvpDylib.empty()) {
        os_log_error(OS_LOG_DEFAULT, "XnuCpuMetal: Venus backend open failed (%{public}s), falling back to lavapipe",
                     xm2v_last_error() ?: "?");
        configureLavapipeEnv();
        uintptr_t lvpPfn = xcmLoadDirectDriver(lvpDylib);
        dev = xnu_cpu_metal_open_device_direct(loader.c_str(), lvpPfn, lvpIcd.c_str(), cacheDir, port);
    }
    return dev;
#endif
}

@end
