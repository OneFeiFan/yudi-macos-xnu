// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

// XR_RING only. The owner has already published to IOSurface for CPU users.
// Transfer the backing once, at final release, never while the app can reuse it.
#define XCM_WINDOW_HANDOFF 1
extern "C" bool xr_surface_publish(Xm2vBuffer *, uint64_t, uint64_t, uint64_t,
                                    uint64_t, uint64_t, uint64_t);
extern "C" Xm2vBuffer *xr_surface_consume(Xm2vDevice *, uint64_t, uint64_t, uint64_t,
                                           const void *, uint64_t, uint64_t, uint64_t);
static uint64_t xcmIOSurfaceRecoveryGeneration();

static bool xcmWindowServerProcess() {
    static const bool reader = getprogname() && !strcmp(getprogname(), "WindowServer");
    return reader; // a role filter, never the authority to read a surface
}

struct XcmWindowRecord {
    uint64_t key[2];
    uint64_t generation;
    uint32_t sid, seed, format, width, height, pitch;

    uint64_t row() const { return uint64_t(width) * 4; }
    uint64_t bytes() const { return uint64_t(pitch) * height; }
    bool matches(IOSurfaceRef s, uint32_t observed, uint64_t fmt, uint64_t w,
                 uint64_t h, uint64_t stride) const {
        return s && sid && seed == observed && sid == IOSurfaceGetID(s) &&
            xcmIOSurfaceSameGeneration(generation, xcmIOSurfaceRecoveryGeneration()) &&
            format == fmt && (fmt == MTLPixelFormatBGRA8Unorm || fmt == MTLPixelFormatBGRA8Unorm_sRGB) &&
            width && height && width == w && height == h && pitch == stride &&
            pitch >= row() && bytes() <= (64u << 20) &&
            IOSurfaceGetWidth(s) == w && IOSurfaceGetHeight(s) == h &&
            IOSurfaceGetPixelFormat(s) == 0x42475241u && IOSurfaceGetPlaneCount(s) == 0 &&
            IOSurfaceGetBytesPerElement(s) == 4 && IOSurfaceGetBytesPerRow(s) == stride &&
            IOSurfaceGetAllocSize(s) >= bytes();
    }
};
static_assert(sizeof(XcmWindowRecord) == 48);

static CFStringRef xcmWindowProperty() { return CFSTR("org.yudi.completed-bgra.v1"); }

struct XcmWindowPublication {
    IOSurfaceRef surface;
    XcmWindowRecord record;
    XcmWindowPublication(IOSurfaceRef s, uint32_t seed, uint64_t generation, uint64_t format,
                         size_t width, size_t height, size_t pitch)
        : surface(s), record{{}, generation, IOSurfaceGetID(s), seed, uint32_t(format),
                             uint32_t(width), uint32_t(height), uint32_t(pitch)} {
        CFRetain(surface);
    }
    XcmWindowPublication(const XcmWindowPublication &) = delete;
    XcmWindowPublication &operator=(const XcmWindowPublication &) = delete;
    ~XcmWindowPublication() { CFRelease(surface); }

    bool current() const {
        return record.matches(surface, IOSurfaceGetSeed(surface), record.format,
                              record.width, record.height, record.pitch);
    }
    bool offer(Xm2vBuffer *backing) {
        if (!backing || xm2v_buffer_length(backing) != record.bytes() || !current()) return false;
        arc4random_buf(record.key, sizeof(record.key));
        return record.key[0] && record.key[1] &&
            xr_surface_publish(backing, record.key[0], record.key[1], record.bytes(),
                               record.row(), record.pitch, record.height);
    }
    void announce() const {
        // No pixel write / seed bump. If another writer wins, the locked seed
        // check on the receiving side will reject this old record.
        if (!current()) return;
        auto *data = CFDataCreate(kCFAllocatorDefault, reinterpret_cast<const uint8_t *>(&record),
                                  sizeof(record));
        if (!data) return;
        IOSurfaceSetValue(surface, xcmWindowProperty(), data);
        CFRelease(data);
    }
};

static Xm2vBuffer *xcmConsumeWindow(Xm2vDevice *device, IOSurfaceRef s, uint64_t format,
                                    size_t width, size_t height, size_t pitch,
                                    XcmWindowRecord &record) {
    // A copied attachment is untrusted. Never derive a mapping or length
    // directly from it. The host checks the one-use offer and active pixels.
    if (!device || !s) return nullptr;
    CFTypeRef value = IOSurfaceCopyValue(s, xcmWindowProperty());
    if (!value) return nullptr;
    const bool valid = CFGetTypeID(value) == CFDataGetTypeID() &&
        CFDataGetLength(static_cast<CFDataRef>(value)) == sizeof(record);
    if (valid) memcpy(&record, CFDataGetBytePtr(static_cast<CFDataRef>(value)), sizeof(record));
    CFRelease(value);
    if (!valid || !record.key[0] || !record.key[1]) return nullptr;
    uint32_t locked = 0, released = 0;
    if (IOSurfaceLock(s, kIOSurfaceLockReadOnly, &locked) != kIOReturnSuccess) return nullptr;
    Xm2vBuffer *result = nullptr;
    if (record.matches(s, locked, format, width, height, pitch)) {
        const void *base = IOSurfaceGetBaseAddress(s);
        if (base) result = xr_surface_consume(device, record.key[0], record.key[1], record.bytes(),
                                               base, record.row(), record.pitch, record.height);
    }
    const auto status = IOSurfaceUnlock(s, kIOSurfaceLockReadOnly, &released);
    if (result && (status != kIOReturnSuccess || released != locked ||
                   !xcmIOSurfaceSameGeneration(record.generation, xcmIOSurfaceRecoveryGeneration()) ||
                   xm2v_buffer_length(result) != record.bytes())) {
        xm2v_buffer_release(result);
        result = nullptr;
    }
    return result;
}

