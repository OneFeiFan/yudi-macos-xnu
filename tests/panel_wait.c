// SPDX-License-Identifier: GPL-3.0-or-later
// The display's own lease and KMS code on a fake device whose GPU is slow,
// loses jobs or outlives its fence table. Only time and ioctls are simulated.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
static int fake(int fd, unsigned long op, void *arg);
static inline long long yt_now(void) { return 0; }
#define ioctl(fd, op, ...) fake(fd, op, (void *)(uintptr_t)(__VA_ARGS__ + 0))
#include "panel-kms.h"
#include "shared_scanout.h"
#include "cursor-plane.h"
#include "leases.h"
#undef ioctl

enum { DEVICE = 900, SECOND = 1000000000 };
static int events[2], source, status[8], next_errno, refuse;
static unsigned commits, checks, retired, serial, producer = 1, bank, hit, next_fb = 250;
static uint64_t shown[2];
static uint32_t front;
#define FENCE(n) (100 + (n)) /* status[n] */

static int fake(int fd, unsigned long op, void *arg)
{
    if (op == YUDI_PANEL_NEXT) {
        assert(fd == DEVICE);
        if (next_errno) { errno = next_errno; return -1; }
        *(struct yudi_panel_frame *)arg = (struct yudi_panel_frame){
            .index = serial % 3, .serial = serial + 1, .surface_id = 5 + bank, .bank = bank, .hit = hit,
            .producer = producer ? serial + 70 : 0, .acquire_fd = producer ? (int)FENCE(serial % 8) : -1};
        ++serial;
        return hit ? 0 : dup(source);
    }
    if (op == YUDI_PANEL_RETIRE) { retired = ((struct yudi_panel_frame *)arg)->serial; return 0; }
    if (op == YUDI_PANEL_CHECK) { ++checks; return 0; }
    if (op == SYNC_IOC_FILE_INFO) {
        assert(fd >= FENCE(0) && fd < FENCE(8));
        ((struct sync_file_info *)arg)->status = status[fd - FENCE(0)];
        return 0;
    }
    if (op == DRM_IOCTL_PRIME_FD_TO_HANDLE) { ((struct drm_prime_handle *)arg)->handle = 7; return 0; }
    if (op == DRM_IOCTL_MODE_ADDFB2) { ((struct drm_mode_fb_cmd2 *)arg)->fb_id = ++next_fb; return 0; }
    if (op == DRM_IOCTL_MODE_ATOMIC) {
        struct drm_mode_atomic *a = arg;
        const uint32_t *ids = (void *)(uintptr_t)a->objs_ptr, *n = (void *)(uintptr_t)a->count_props_ptr;
        const uint32_t *k = (void *)(uintptr_t)a->props_ptr;
        const uint64_t *v = (void *)(uintptr_t)a->prop_values_ptr;
        bool fenced = false;
        for (unsigned i = 0; i < a->count_objs; ++i)
            for (unsigned j = 0; j < n[i]; ++j, ++k, ++v) {
                if (*k == 18) fenced = true;
                if (*k == 10 && ids[i] == 78) shown[0] = *v;
                if (*k == 10 && ids[i] == 107) shown[1] = *v;
            }
        if (fenced && refuse) { errno = EINVAL; return -1; }
        if (a->flags & DRM_MODE_ATOMIC_TEST_ONLY) return 0;
        ++commits;
        front = (uint32_t)shown[0];
        if (a->flags & DRM_MODE_PAGE_FLIP_EVENT) {
            struct drm_event_vblank e = {.base = {DRM_EVENT_FLIP_COMPLETE, sizeof e}, .user_data = a->user_data, .crtc_id = 156};
            assert(write(events[1], &e, sizeof e) == sizeof e);
        }
        return 0;
    }
    if (op == DRM_IOCTL_MODE_GETPLANE) {
        struct drm_mode_get_plane *q = arg;
        q->crtc_id = front ? 156 : 0;
        q->fb_id = front;
        return 0;
    }
    return 0;
}

static struct panel p;
static struct display_session s;
static struct yc_plane cursor;

static void start(void)
{
    struct drm_event_vblank old;
    while (read(events[0], &old, sizeof old) > 0) {}
    for (unsigned i = 0; i < 4; ++i) if (s.bank[i].fb) close(s.bank[i].fd);
    p = (struct panel){.fd = events[0], .dma = {-1, -1}, .direct = 1, .count = 2, .conn = 6, .crtc = 156, .blob = 77, .route = 1,
                       .mode = 2, .active = 3, .hz = 120, .in_fence = {18, 18}, .planes = {{.id = 78}, {.id = 107}}};
    for (unsigned i = 0; i < 2; ++i)
        for (unsigned j = 0; j < COUNT(p.planes[i].prop); ++j) p.planes[i].prop[j] = 10 + j;
    FILE *frames = s.frames ? s.frames : fopen("/dev/null", "w");
    s = (struct display_session){.device = DEVICE, .front.fd = -1, .pending.fd = -1, .frames = frames};
    memset(status, 0, sizeof status);
    serial = commits = checks = retired = bank = hit = front = refuse = next_errno = 0;
    producer = 1;
}

static void frame(int done)   // through to the panel
{
    status[serial % 8] = done;
    assert(next_frame(&s, &p, &cursor) == 1 && !s.parked && pending_fd(&s, &p) == p.fd);
    assert(complete_frame(&s, &p) == 1 && s.pending.fd < 0 && s.front.frame.serial == serial);
    bank = (bank + 1) % 4;
    hit = s.bank[bank].fb != 0;
}

int main(void)
{
    assert(!socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK, 0, events));
    source = memfd_create("frame", MFD_CLOEXEC);
    assert(source >= 0 && !ftruncate(source, 1280 * 800 * 4));

    // First frame after sleep, from a GPU that needs four seconds.
    start();
    assert(next_frame(&s, &p, &cursor) == 1 && s.parked && !commits && pending_fd(&s, &p) == FENCE(0));
    unsigned long long now = s.acquired_ns;
    for (int i = 0; i < 8; ++i) assert(!flip_overdue(&s, now += SECOND / 2));
    assert(s.slow == 1 && resume_frame(&s, &p) == 1 && s.parked && !commits);   // an early wakeup
    status[0] = 1;
    assert(!flip_overdue(&s, now + 9ULL * SECOND));
    assert(resume_frame(&s, &p) == 1 && !s.parked && commits == 1 && pending_fd(&s, &p) == p.fd);
    assert(complete_frame(&s, &p) == 1 && front == p.fb[0] && checks == 1 && s.waited == 1 && !s.async);
    bank = 1;
    frame(1);
    assert(s.async == 1 && s.fenced == 1 && retired == 1);

    // The same while the panel is on: KMS has the fence and takes its time.
    status[serial % 8] = 0;
    assert(next_frame(&s, &p, &cursor) == 1 && !s.parked && commits == 3);
    now = s.deadline_ns;
    assert(!flip_overdue(&s, now + 1) && !flip_overdue(&s, now + 3ULL * SECOND) && s.slow == 2);
    // Its fence signals, the flip does not come: that is a failure, in time.
    status[(serial - 1) % 8] = 1;
    assert(!flip_overdue(&s, s.deadline_ns) && flip_overdue(&s, s.deadline_ns + 1));

    // KMS gave up waiting, then the GPU lost a job. Neither ends the display.
    start();
    frame(1);
    frame(1);
    const unsigned before = checks;
    frame(0);
    assert(s.early == 1 && checks == before && retired == 2);
    frame(-5);
    assert(s.damaged == 1 && checks == before && retired == 3);
    frame(1);
    assert(checks == before + 1 && retired == 4 && s.hits == 1);

    // The driver refuses fences: this frame and all later ones wait here.
    start();
    frame(1);
    refuse = 1;
    assert(next_frame(&s, &p, &cursor) == 1 && s.parked && s.refused == 1 && commits == 1);
    const uint32_t held = p.fb[1];
    assert(held && resume_frame(&s, &p) == 1 && s.parked);
    status[(serial - 1) % 8] = 1;
    assert(resume_frame(&s, &p) == 1 && commits == 2 && front == held && complete_frame(&s, &p) == 1 && retired == 1);
    bank = 2;
    assert(next_frame(&s, &p, &cursor) == 1 && s.parked && !p.fb[1] && s.refused == 1);
    status[(serial - 1) % 8] = 1;
    assert(resume_frame(&s, &p) == 1 && commits == 3 && complete_frame(&s, &p) == 1 && retired == 2);

    // A frame that cannot be had for now, and one that never can.
    next_errno = ESTALE;
    for (int i = 0; i < 10; ++i) assert(!next_frame(&s, &p, &cursor));
    next_errno = 0;
    bank = 3;
    status[serial % 8] = 1;
    assert(next_frame(&s, &p, &cursor) == 1 && !s.stale && complete_frame(&s, &p) == 1);
    next_errno = ESTALE;
    for (int i = 0; i < 10; ++i) assert(!next_frame(&s, &p, &cursor));
    assert(next_frame(&s, &p, &cursor) == -1);
    next_errno = EIO;
    assert(next_frame(&s, &p, &cursor) == -1);
    fputs("panel-wait: slow wake, slow flip, stuck flip, lost job, refused fence, stale slot OK\n", stderr);
}
