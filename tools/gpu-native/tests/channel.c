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

// No speculative wait to fill a batch. The command descriptors remain
// ordered, the final timestamp covers all the in-band writebacks.
static unsigned batches, watches;
static int batch_ioctl(void *ctx, unsigned long request, void *arg) {
    (void)ctx;
    assert(request==IOCTL_KGSL_GPU_COMMAND);
    struct kgsl_gpu_command *c=arg;
    struct kgsl_command_object *list=(void *)(uintptr_t)c->cmdlist;
    const unsigned ends[]={3,1,2,4,1};
    assert(batches<5 && c->timestamp==ends[batches]);
    assert(c->numcmds==(batches==0 ? 3u : 1u));
    for (unsigned i=0;i<c->numcmds;i++)
        assert(list[i].gpuaddr==4*(c->timestamp-c->numcmds+i+1));
    ++batches;
    return 0;
}
static int watched(void *c,uint32_t id,uint32_t ts) {
    (void)c; (void)id; (void)ts; ++watches; return 0;
}
static void burst(void) {
    static struct yg_shared b;
    static struct yg_host h;
    h.ops.ioctl=batch_ioctl; h.ops.submitted=watched;h.shared=&b;
    unsigned rings[]={1,1,1,0,0,1,2}, seq[]={1,2,3,1,2,4,1};
    b.tail=b.head=YgStreamBytes-16;
    for (unsigned i=0;i<7;i++) {
        struct {struct yg_record r; struct yg_ib ib;} entry={
            { .op=YgSubmit,.bytes=sizeof entry,.flags=rings[i]?1:seq[i],
              .ring=rings[i],.seq=seq[i],.count=1 },{4*seq[i],2,0}};
        for (unsigned j=0;j<sizeof entry;j++)
            b.stream[b.head++%YgStreamBytes]=((unsigned char *)&entry)[j];
    }
    for (unsigned k=0;k<5;k++) assert(yg_step(&h)==1);
    assert(!yg_step(&h) && b.head==b.tail);
    assert(batches==5 && watches==5 && h.joined==2 && h.batches==1);
    assert(b.present[1]==1 && b.present[2]==2);
    puts("GPU_BATCH_WRAP_ORDER_AND_DESKTOP_FENCE_OK");
}
int main(void) {
    burst();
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
