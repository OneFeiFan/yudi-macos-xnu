// SPDX-License-Identifier: GPL-2.0-or-later
// Direct plugin test. The child inherits only the surface capability. No
// pixels, upload bytes or Metal objects travel over the test control socket.
#import <Foundation/Foundation.h>
#import <IOSurface/IOSurface.h>
#import <Metal/Metal.h>
#include <errno.h>
#include <mach/mach.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

@interface XcmBundleDeviceStub : NSObject
- (id)initWithAcceleratorPort:(unsigned)port;
@end

enum { W = 67, H = 41, PITCH = 320, BLIT_PITCH = 512, CANARY = 0x5d };
#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "metal-surface pid=%d line=%d failed %s\n", getpid(), __LINE__, #test); \
    exit(1); \
} } while (0)

static id<MTLDevice> openDevice(const char *path) {
    Class cls = Nil;
    if (strcmp(path, "--linked") == 0) {
        cls = NSClassFromString(@"XnuCpuMetalDevice");
    } else {
        NSBundle *bundle = [NSBundle bundleWithPath:[NSString stringWithUTF8String:path]];
        NSError *error = nil;
        if (!bundle || ![bundle loadAndReturnError:&error]) {
            fprintf(stderr, "load %s: %s\n", path, error.description.UTF8String ?: "missing bundle");
            exit(1);
        }
        cls = bundle.principalClass;
    }
    CHECK(cls && cls == NSClassFromString(@"XnuCpuMetalDevice"));
    id<MTLDevice> device = (id<MTLDevice>)[(XcmBundleDeviceStub *)[cls alloc] initWithAcceleratorPort:0];
    CHECK(device);
    printf("metal-surface pid=%d plugin=%s device=%s\n", getpid(),
           NSStringFromClass(cls).UTF8String, device.name.UTF8String);
    return device;
}

static id<MTLTexture> texture(id<MTLDevice> dev, IOSurfaceRef surface) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                width:W height:H mipmapped:NO];
    td.storageMode = MTLStorageModeShared;
    td.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    id<MTLTexture> tex = [dev newTextureWithDescriptor:td iosurface:surface plane:0];
    CHECK(tex);
    return tex;
}

static void inspect(const uint8_t *base, size_t pitch, unsigned frame, const char *mode) {
    CHECK(base);
    const uint8_t pixel[4] = {frame ? 255 : 0, 0, frame ? 0 : 255, 255};
    for (size_t y = 0; y < H; ++y) {
        const uint8_t *row = base + y * pitch;
        for (size_t x = 0; x < pitch; ++x) {
            uint8_t want = x < W * 4 ? pixel[x % 4] : CANARY;
            if (row[x] != want) {
                fprintf(stderr, "metal-surface %s frame=%u row=%zu byte=%zu got=%02x want=%02x\n",
                        mode, frame, y, x, row[x], want);
                exit(1);
            }
        }
    }
}

// Every exchange is a single uint32_t, with one outstanding frame at most.
static void sendWord(int fd, uint32_t word) {
    CHECK(write(fd, &word, sizeof word) == sizeof word);
}

static uint32_t receiveWord(int fd) {
    uint32_t word;
    CHECK(recv(fd, &word, sizeof word, MSG_WAITALL) == sizeof word);
    return word;
}

static IOSurfaceRef inheritedSurface(void) CF_RETURNS_RETAINED {
    mach_port_array_t ports;
    mach_msg_type_number_t count;
    CHECK(mach_ports_lookup(mach_task_self(), &ports, &count) == KERN_SUCCESS);
    CHECK(count && MACH_PORT_VALID(ports[0]));
    IOSurfaceRef surface = IOSurfaceLookupFromMachPort(ports[0]);
    CHECK(surface);
    CHECK(mach_ports_register(mach_task_self(), NULL, 0) == KERN_SUCCESS);
    for (unsigned i = 0; i < count; ++i) {
        if (MACH_PORT_VALID(ports[i])) mach_port_deallocate(mach_task_self(), ports[i]);
    }
    vm_deallocate(mach_task_self(), (vm_address_t)ports, count * sizeof(*ports));
    return surface;
}

static void readFrames(IOSurfaceRef surface, int fd, const char *path, BOOL gpu) {
    CHECK(IOSurfaceGetWidth(surface) == W && IOSurfaceGetHeight(surface) == H);
    const size_t pitch = IOSurfaceGetBytesPerRow(surface);
    CHECK(pitch >= W * 4 && IOSurfaceGetAllocSize(surface) >= pitch * H);
    uint32_t previous = IOSurfaceGetSeed(surface);
    printf("metal-surface reader pid=%d sid=%u seed=%u gpu=%d\n",
           getpid(), IOSurfaceGetID(surface), previous, gpu);
    sendWord(fd, IOSurfaceGetID(surface));
    sendWord(fd, previous);
    id<MTLCommandQueue> queue = nil;
    id<MTLTexture> tex = nil;
    id<MTLBuffer> out = nil;
    for (unsigned frame = 0; frame < 2; ++frame) @autoreleasepool {
        const uint32_t expected = receiveWord(fd);
        const uint32_t observed = IOSurfaceGetSeed(surface);
        printf("metal-surface reader frame=%u previous=%u callback=%u observed=%u\n",
               frame, previous, expected, observed);
        CHECK(observed != previous && observed == expected);
        uint32_t locked, unlocked;
        CHECK(IOSurfaceLock(surface, kIOSurfaceLockReadOnly, &locked) == KERN_SUCCESS);
        CHECK(locked == observed);
        inspect(IOSurfaceGetBaseAddress(surface), pitch, frame, "cpu");
        CHECK(IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, &unlocked) == KERN_SUCCESS);
        CHECK(unlocked == observed);
        printf("metal-surface cpu frame=%u pixels=%u pitch=%zu padding=ok\n", frame, W * H, pitch);
        if (gpu) {
            // Keep this texture across generations. Recreating it on frame 1
            // would hide a stale import in the second session.
            if (!queue) {
                id<MTLDevice> dev = openDevice(path);
                queue = [dev newCommandQueue];
                CHECK(queue);
                tex = texture(dev, surface);
                out = [dev newBufferWithLength:BLIT_PITCH * H options:MTLResourceStorageModeShared];
                CHECK(out && out.contents);
            }
            memset(out.contents, CANARY, BLIT_PITCH * H);
            id<MTLCommandBuffer> cb = [queue commandBuffer];
            id<MTLBlitCommandEncoder> blit = [cb blitCommandEncoder];
            CHECK(blit);
            [blit copyFromTexture:tex sourceSlice:0 sourceLevel:0
                     sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(W, H, 1)
                         toBuffer:out destinationOffset:0 destinationBytesPerRow:BLIT_PITCH
                 destinationBytesPerImage:BLIT_PITCH * H];
            [blit endEncoding];
            [cb commit];
            [cb waitUntilCompleted];
            CHECK(cb.status == MTLCommandBufferStatusCompleted && !cb.error);
            inspect(out.contents, BLIT_PITCH, frame, "gpu");
            CHECK(IOSurfaceGetSeed(surface) == observed);
            printf("metal-surface gpu frame=%u pixels=%u padding=ok seed_unchanged=1\n", frame, W * H);
        }
        previous = observed;
        sendWord(fd, observed);
    }
}

static void run(const char *exe, const char *path, BOOL gpu) {
    NSDictionary *props = @{
        (__bridge id)kIOSurfaceWidth: @(W),
        (__bridge id)kIOSurfaceHeight: @(H),
        (__bridge id)kIOSurfaceBytesPerElement: @4,
        (__bridge id)kIOSurfaceBytesPerRow: @(PITCH),
        (__bridge id)kIOSurfacePixelFormat: @(0x42475241u),
    };
    IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)props);
    CHECK(surface);
    CHECK(IOSurfaceLock(surface, 0, NULL) == KERN_SUCCESS);
    CHECK(IOSurfaceGetBaseAddress(surface));
    memset(IOSurfaceGetBaseAddress(surface), CANARY, IOSurfaceGetAllocSize(surface));
    uint32_t seed;
    CHECK(IOSurfaceUnlock(surface, 0, &seed) == KERN_SUCCESS);
    int pair[2];
    CHECK(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    mach_port_t port = IOSurfaceCreateMachPort(surface);
    CHECK(MACH_PORT_VALID(port));
    CHECK(mach_ports_register(mach_task_self(), &port, 1) == KERN_SUCCESS);
    char socketArg[16];
    snprintf(socketArg, sizeof socketArg, "%d", pair[1]);
    char *argv[] = {(char *)exe, "--reader", socketArg, (char *)path, gpu ? "--gpu" : "--cpu-only", NULL};
    posix_spawn_file_actions_t actions;
    CHECK(posix_spawn_file_actions_init(&actions) == 0);
    CHECK(posix_spawn_file_actions_addclose(&actions, pair[0]) == 0);
    pid_t child;
    CHECK(posix_spawn(&child, exe, &actions, NULL, argv, environ) == 0);
    posix_spawn_file_actions_destroy(&actions);
    close(pair[1]);
    CHECK(mach_ports_register(mach_task_self(), NULL, 0) == KERN_SUCCESS);
    mach_port_deallocate(mach_task_self(), port);
    const int fd = pair[0];
    CHECK(receiveWord(fd) == IOSurfaceGetID(surface));
    CHECK(receiveWord(fd) == seed);
    printf("metal-surface writer pid=%d reader=%d sid=%u seed=%u\n", getpid(), child, IOSurfaceGetID(surface), seed);
    @autoreleasepool {
        id<MTLDevice> dev = openDevice(path);
        id<MTLCommandQueue> queue = [dev newCommandQueue];
        CHECK(queue);
        id<MTLTexture> tex = texture(dev, surface);
        CHECK(IOSurfaceGetSeed(surface) == seed);
        for (unsigned frame = 0; frame < 2; frame++) @autoreleasepool {
            id<MTLCommandBuffer> cb = [queue commandBuffer];
            MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
            pass.colorAttachments[0].texture = tex;
            pass.colorAttachments[0].loadAction = MTLLoadActionClear;
            pass.colorAttachments[0].storeAction = MTLStoreActionStore;
            pass.colorAttachments[0].clearColor = MTLClearColorMake(!frame, 0, frame, 1);
            id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:pass];
            CHECK(enc);
            [enc endEncoding];
            dispatch_semaphore_t done = dispatch_semaphore_create(0);
            [cb addCompletedHandler:^(id<MTLCommandBuffer> __unused completed) {
                uint32_t ready = IOSurfaceGetSeed(surface);
                sendWord(fd, ready);
                dispatch_semaphore_signal(done);
            }];
            [cb commit];
            CHECK(dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 20 * NSEC_PER_SEC)) == 0);
            CHECK(cb.status == MTLCommandBufferStatusCompleted && !cb.error);
            uint32_t readSeed = receiveWord(fd);
            CHECK(readSeed != seed && IOSurfaceGetSeed(surface) == readSeed);
            seed = readSeed;
        }
        close(fd);
        int status;
        CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
        CHECK(IOSurfaceGetSeed(surface) == seed);
    }
    CFRelease(surface);
    printf("metal-surface PASS frames=2 processes=2 gpu_reader=%d\n", gpu);
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    signal(SIGPIPE, SIG_IGN);
    alarm(90);
    @autoreleasepool {
        if (argc == 5 && !strcmp(argv[1], "--reader")) {
            int fd = atoi(argv[2]);
            IOSurfaceRef surface = inheritedSurface();
            readFrames(surface, fd, argv[3], !strcmp(argv[4], "--gpu"));
            close(fd);
            CFRelease(surface);
        } else if (argc == 2 || (argc == 3 && !strcmp(argv[2], "--cpu-only"))) {
            run(argv[0], argv[1], argc == 2);
        } else {
            fprintf(stderr, "usage: %s --linked|ABSOLUTE_BUNDLE_PATH [--cpu-only]\n", argv[0]);
            return 2;
        }
    }
    return 0;
}
