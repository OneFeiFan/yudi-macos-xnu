// SPDX-License-Identifier: GPL-3.0
// Drive the production loop with a synthetic consumer, scanout device and GPU.
#include <assert.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>
static int fake_ioctl(int fd, unsigned long cmd, void *arg, ...);
static int fake_clock(clockid_t clock, struct timespec *ts);
#define clock_gettime fake_clock
#define ioctl(fd, cmd, ...) fake_ioctl(fd, cmd, ##__VA_ARGS__, NULL)
#define open(path, flags) open("/dev/null", O_RDWR)
#define main bridge_main
#include "mac-anland-fixed-shared.c"
#undef main

enum action { SKIP, CLEAR, REPEAT, BLIT, FAIL_FLIP, RECONNECT, FAILED_GPU };
static const struct {
    int ms, dst, error;
    uint32_t serial;
    enum action action;
} steps[] = {
    {   0, 0, EAGAIN, 0, CLEAR},      // no guest pixels yet
    {  30, 0, EAGAIN, 0, SKIP},       // leave event pending
    {1000, 0, EAGAIN, 0, REPEAT},
    {  10, 0, 0, UINT32_MAX, BLIT},
    {  10, 1, 0, 1, FAIL_FLIP},       // wrap, then transport failure
    {   1, 1, EAGAIN, 0, BLIT},       // redraw the failed frame
    {1000, 1, EAGAIN, 0, REPEAT},
    {1000, 0, EAGAIN, 0, BLIT},       // stale destination
    {   1, 0, 0, 0, RECONNECT},
    {   1, 0, EAGAIN, 0, BLIT},       // same slot number, new backing
    {  10, 0, ENODATA, 0, SKIP},
    { 100, 1, 0, 0, SKIP},            // paused, no ACQUIRE
    { 900, 1, 0, 2, BLIT},            // REARM before ACQUIRE
    {1000, 1, 0, 1, REPEAT},          // never redraw a stale serial
    {  10, 0, 0, 3, BLIT},
    {  10, 1, 0, 4, FAILED_GPU},      // no CSV entry, hold lease until retired
    {   1, 0, 0, 5, BLIT},            // newer request after reset
    {1000, 1, 0, 6, FAILED_GPU},
    {   1, 1, EAGAIN, 0, BLIT},       // same serial, force the redraw
};
static int step = -1, ms = 5000, ready, releases, rearms, detach, flips, checks;
static int pool_installs, generations, destroyed, original[YUDI_SCANOUT_SLOTS];
static bool pending, paused, drew, committed;
static struct yudi_scanout_frame lease;
#define S steps[step]

static int fake_clock(clockid_t clock, struct timespec *ts)
{
    *ts = (struct timespec){ms / 1000, (ms % 1000) * 1000000L};
    return 0;
}
static int fake_ioctl(int fd, unsigned long cmd, void *arg, ...)
{
    if (cmd == YUDI_DMA16_IOCTL_SCANOUT_ALLOC) {
        struct dma_heap_allocation_data *a = arg;
        assert(a->len == 1280 * 800 * 4);
        a->fd = dup(fd);
    } else if (cmd == YUDI_SCANOUT_INSTALL) {
        assert(++pool_installs == 1);
        assert(step == -1);
    } else if (cmd == SYNC_IOC_FILE_INFO) {
        ((struct sync_file_info *)arg)->num_fences = 1;
        ++checks;
    } else if (cmd == YUDI_SCANOUT_ACQUIRE) {
        assert(!paused && !pending);
        if (S.error) {
            errno = S.error;
            paused = S.error == ENODATA;
            return -1;
        }
        assert(S.serial);
        lease = (struct yudi_scanout_frame){S.serial % YUDI_SCANOUT_SLOTS, S.serial};
        *(struct yudi_scanout_frame *)arg = lease;
    } else if (cmd == YUDI_SCANOUT_RELEASE) {
        assert(paused && !pending && !memcmp(arg, &lease, sizeof(lease)));
        lease.serial = 0;
        ++releases;
    } else if (cmd == YUDI_SCANOUT_REARM) {
        assert(paused && !lease.serial);
        paused = false;
        ++rearms;
    } else {
        abort(); // includes any attempt to poll the old framebuffer
    }
    return 0;
}

anland_device *anland_device_open(const char *path) {
    ready = eventfd(0, EFD_NONBLOCK);
    return (anland_device *)&ready;
}
int anland_device_connect(anland_device *d) { return 0; }
int anland_device_fb_count(anland_device *d) { return 2; }
int anland_device_get_outputs(anland_device *d, anland_device_output_t *o, int n) {
    *o = (anland_device_output_t){.width=2880, .height=1800, .connected=true};
    return 1;
}
int anland_device_get_drm_fb(anland_device *d, int i, anland_device_fb_t *fb) {
    fb->fd = dup(ready);
    return 0;
}
bool anland_device_is_connected(const anland_device *d) {
    assert(!committed);
    if ((size_t)++step == sizeof(steps) / sizeof(steps[0])) {
        assert(releases == 1 && rearms == 1 && detach == 1 && flips == 15);
        assert(!pending && pool_installs == 1 && destroyed == 2 && generations == 3);
        exit(0);
    }
    ms += S.ms;
    return S.action != RECONNECT;
}
anland_device_connect_result_t anland_device_connect_result(anland_device *d) {
    return ANLAND_DEVICE_CONNECT_READY;
}
int anland_device_reopen(anland_device *d, const char *p) { abort(); }
void anland_device_force_fallback(anland_device *d) { abort(); }
int anland_device_data_fd(anland_device *d) { return -1; }
int anland_device_buffer_ready_fd(anland_device *d) { return ready; }
int anland_device_poll_buffer_ready(anland_device *d, int t) {
    if (!t && (!step || steps[step-1].action != SKIP))
        assert(eventfd_write(ready, 1) == 0);
    return 1;
}
int anland_device_current_fb_raw(anland_device *d) { return S.dst; }
int anland_device_poll_input(anland_device *d, anland_device_input_t *ev, int t) { return 0; }
int anland_device_read_input(anland_device *d, void *buf, size_t n, int t) { abort(); }
int anland_device_commit(anland_device *d, int i) {
    assert(!committed && i == S.dst && S.action != SKIP);
    committed = true;
    return 0;
}
int anland_device_pageflip(anland_device *d, int fd, void (*cb)(void *, int), void *u) {
    assert(committed && drew == (S.action != REPEAT) && drew == (fd >= 0));
    if (fd >= 0) close(fd);
    drew = committed = false;
    ++flips;
    return S.action == FAIL_FLIP ? -1 : 0;
}

struct gpu_display *gpu_display_create(uint32_t w, uint32_t h) {
    assert(!pending);
    ++generations;
    return (void *)&pending;
}
void gpu_display_destroy(struct gpu_display *g) {
    assert(!pending && !committed && S.action == FAILED_GPU && lease.serial == S.serial);
    ++destroyed;
}
bool gpu_display_finish_flip(struct gpu_display *g, int proof, bool verify) {
    assert(pending && !committed && fcntl(proof, F_GETFD) >= 0);
    pending = false;
    return S.action != FAILED_GPU;
}
bool gpu_display_import(struct gpu_display *g, unsigned i, const anland_device_fb_t *fb) { return true; }
bool gpu_display_import_source(struct gpu_display *g, unsigned i, const anland_device_fb_t *fb) {
    assert(fcntl(fb->fd, F_GETFD) >= 0);
    if (generations == 1) original[i] = fb->fd;
    else assert(original[i] == fb->fd && !pending);
    return true;
}
bool gpu_display_release(struct gpu_display *g) { ++detach; return gpu_display_wait(g); }
bool gpu_display_wait(struct gpu_display *g) { pending = false; return true; }
int gpu_display_clear_target(struct gpu_display *g, unsigned i) {
    assert(S.action == CLEAR && !lease.serial);
    drew = pending = true;
    return dup(ready);
}
int gpu_display_present_shared(struct gpu_display *g, unsigned i, unsigned src) {
    assert(committed && !paused && !pending && lease.serial && src == lease.index);
    assert(S.action == BLIT || S.action == FAIL_FLIP || S.action == FAILED_GPU);
    drew = pending = true;
    return dup(ready);
}
int main(int argc, char **argv) { return bridge_main(argc, argv); }
