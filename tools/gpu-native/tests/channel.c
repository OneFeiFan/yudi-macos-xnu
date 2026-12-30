// SPDX-License-Identifier: MIT
// Reproduce the real misc-device registration order without loading either module.
#include <assert.h>
#include <fcntl.h>
#include <unistd.h>
static unsigned calls, ticks, busy;
static int failure, interrupt;
static int test_open(const char *path, int flags);
static int test_sleep(useconds_t usec);
#include <stdarg.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include "../host/serve.c"
static int test_ioctl(int, unsigned long, ...);
static void *test_mmap(void *, size_t, int, int, int, off_t);
#define ioctl(...) test_ioctl(__VA_ARGS__)
#define mmap test_mmap
#define main service_main
#define open test_open
#define usleep test_sleep
#include "../host/main.c"
#undef main
#undef ioctl
#undef mmap
#undef open
#undef usleep

static int test_open(const char *path, int flags) {
    if (!strcmp(path, "/dev/kgsl-3d0")) return 16;
    assert(!strcmp(path, "/dev/yudi-gpu") && flags == (O_RDWR | O_CLOEXEC));
    if (calls++ >= busy) return 17;
    errno = failure;
    return -1;
}
static int test_sleep(useconds_t usec) {
    assert(usec == 50000);
    if (++ticks == 2 && interrupt) on_signal(SIGTERM);
    return 0;
}
static void run(int e, unsigned failures, unsigned waits, int expect) {
    stop = calls = ticks = 0;
    busy = failures;
    failure = e;
    assert(open_channel("/dev/yudi-gpu") == expect);
    assert(ticks == waits);
    if (expect < 0 && !interrupt) assert(errno == e);
}
// Replay the service arriving before the guest enables CPU signals.
// The driver polls magic. Only the reply to a real request may poke it.
static struct yg_shared shared;
static unsigned wakes, tells, contexts_created;
static void *test_mmap(void *addr, size_t len, int prot, int flags, int fd, off_t off) {
    (void)prot; (void)flags;
    assert(!off);
    if (fd == -1) { assert(addr == (void *)WINDOW); return addr; }
    assert(fd == 17 && !addr && len >= sizeof shared);
    return &shared;
}
static int test_ioctl(int fd, unsigned long command, ...) {
    va_list ap;
    va_start(ap, command);
    if (command == IOCTL_KGSL_DRAWCTXT_CREATE) {
        assert(fd == 16);
        va_arg(ap, struct kgsl_drawctxt_create *)->drawctxt_id = ++contexts_created;
    } else if (command == YG_WAIT) {
        assert(fd == 17 && shared.magic == YgMagic && shared.version == 1);
        if (!wakes++) {
            assert(!tells && contexts_created == YgRings);
            struct yg_record r = {.op=YgReset, .bytes=sizeof r, .ticket=1};
            memcpy(shared.stream, &r, sizeof r);
            shared.head = sizeof r;
        } else {
            assert(tells == 1 && shared.done == 1 && !shared.error);
            on_signal(SIGTERM);
        }
    } else if (command == YG_TELL) {
        assert(fd == 17 && wakes && shared.done == 1);
        ++tells;
    } else {
        assert(command == IOCTL_KGSL_DEVICE_GETPROPERTY || command == IOCTL_KGSL_DRAWCTXT_DESTROY || command == YG_ATTACHED);
    }
    va_end(ap);
    return 0;
}

int main(void) {
    assert(service_main(0, NULL) == 0 && wakes == 2 && tells == 1);
    puts("READY_POLLED_FIRST_REPLY_SIGNALED");
    run(ENODEV, 0, 0, 17);
    run(ENODEV, 4, 4, 17);
    run(ENODEV, 1500, 1200, -1);
    run(EBUSY, 4, 0, -1);
    run(EPERM, 4, 0, -1);
    run(ENOENT, 4, 0, -1);
    interrupt = 1;
    run(ENODEV, 4, 2, -1);
    assert(stop && calls == 2 && errno == EINTR);
    puts("CHANNEL_LIFETIME_OK");
}
