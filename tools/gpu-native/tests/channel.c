// SPDX-License-Identifier: MIT
// Reproduce the real misc-device registration order without loading either module.
#include <assert.h>
#include <fcntl.h>
#include <unistd.h>
static unsigned calls, ticks, busy;
static int failure, interrupt;
static int test_open(const char *path, int flags);
static int test_sleep(useconds_t usec);
#define main service_main
#define open test_open
#define usleep test_sleep
#include "../host/main.c"
#undef main
#undef open
#undef usleep

static int test_open(const char *path, int flags) {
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
int main(void) {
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
