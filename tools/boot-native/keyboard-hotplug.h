// SPDX-License-Identifier: GPL-3.0-or-later
// Optional yudi accessory reader. Shares native.c's poll loop and DATA stream.
#pragma once
#include "keyboard-input.h"
#include <dirent.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum { YK_WATCH, YK_DEVICE, YK_POLL_COUNT };
struct yk_hotplug {
    struct yk_keyboard keys;
    uint64_t generation;
    enum yk_source source;
    const char *dir;
    char node[32];
    int64_t offset_upper;
    bool sampled;
};

// Bracket BOOTTIME to avoid interpreting a descheduled reader as suspend.
// MONOTONIC and BOOTTIME advance together while awake, even on lock-screen
// idle. The latter also advances in suspend. Ignore sub-ms clock noise.
static inline int64_t yk_delta_ns(struct timespec a, struct timespec b)
{
    return ((int64_t)a.tv_sec - b.tv_sec)*INT64_C(1000000000) + a.tv_nsec - b.tv_nsec;
}

static inline bool yk_sleep_gap(struct yk_hotplug *h)
{
    struct timespec before, boot, after;
    if (clock_gettime(CLOCK_MONOTONIC,&before) || clock_gettime(CLOCK_BOOTTIME,&boot) ||
        clock_gettime(CLOCK_MONOTONIC,&after)) return false;
    int64_t hi=yk_delta_ns(boot,before), lo=yk_delta_ns(boot,after);
    bool resumed=h->sampled && lo>h->offset_upper+1000000;
    if (resumed || !h->sampled || hi<h->offset_upper) h->offset_upper=hi;
    h->sampled=true;
    return resumed;
}

// Called from the existing poll loop before any touch or key dispatch. A
// keyboard can keep the same evdev fd across suspend but lose key releases.
static inline int yk_resume(struct yk_hotplug *h, int data)
{
    if (!(h->keys.held || h->keys.count) || !yk_sleep_gap(h)) return 0;
    return yk_release(&h->keys,data);
}

static inline void yk_close(struct pollfd *p)
{
    if (p->fd >= 0) close(p->fd);
    *p = (struct pollfd){-1, POLLIN, 0};
}

static inline int yk_unplug(struct yk_hotplug *h, struct pollfd *pf, int data)
{
    yk_close(&pf[YK_DEVICE]);
    return yk_detach(&h->keys, data, h->keys.owner);
}

// One open keyboard, even if Bluetooth remains connected while docked. On
// fallback reopen the other transport so its stale event queue cannot replay.
static inline int yk_scan(struct yk_hotplug *h, struct pollfd *pf, int data)
{
    DIR *dir = opendir(h->dir);
    if (!dir) return yk_unplug(h,pf,data);
    if (pf[YK_DEVICE].fd>=0) {
        // An evdev node can be renamed or replaced while its open inode
        // still has links. Reject stale pending reads before selecting again.
        struct stat old, current;
        if (fstat(pf[YK_DEVICE].fd,&old) ||
            fstatat(dirfd(dir),h->node,&current,AT_SYMLINK_NOFOLLOW) ||
            old.st_dev!=current.st_dev || old.st_ino!=current.st_ino) {
            if (yk_unplug(h,pf,data)) { closedir(dir); return -1; }
        } else if (h->source==YK_I2C) { closedir(dir); return 0; }
    }
    struct dirent *e;
    char selected[sizeof h->node];
    int winner = -1;
    struct yk_caps best = {0};
    enum yk_source priority = h->source;
    while ((e = readdir(dir))) {
        if (strncmp(e->d_name, "event", 5) || !e->d_name[5] || strlen(e->d_name)>=sizeof selected ||
            e->d_name[5 + strspn(e->d_name + 5, "0123456789")]) continue;
        int fd = openat(dirfd(dir), e->d_name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) continue;
        struct yk_caps c;
        enum yk_source source = yk_probe(fd, &c) ? YK_SOURCES : yk_source_for(&c);
        if (source == YK_SOURCES || ((winner >= 0 || h->keys.owner) && source <= priority)) {
            close(fd);
            continue;
        }
        if (winner >= 0) close(winner);
        winner = fd;
        strcpy(selected,e->d_name);
        best = c;
        priority = source;
        if (source == YK_I2C) break;
    }
    closedir(dir);
    if (winner < 0) return 0;
    if (yk_unplug(h, pf, data) ||
        yk_attach(&h->keys, data, ++h->generation, &best) != 1) {
        close(winner);
        return -1;
    }
    strcpy(h->node,selected);
    h->source = priority;
    pf[YK_DEVICE] = (struct pollfd){winner, POLLIN, 0};
    return 0;
}

// Register before scanning to cover devices arriving during the initial scan.
// Missing inotify still allows a keyboard already connected at handshake.
static inline int yk_start(struct yk_hotplug *h, struct pollfd *pf, int data, const char *dir)
{
    h->dir = dir;
    int fd = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
    pf[YK_WATCH] = (struct pollfd){fd, POLLIN, 0};
    pf[YK_DEVICE] = (struct pollfd){-1, POLLIN, 0};
    if (fd >= 0 && inotify_add_watch(fd, dir, IN_CREATE | IN_DELETE | IN_MOVED_TO |
                                      IN_MOVED_FROM | IN_ATTRIB) < 0)
        yk_close(&pf[YK_WATCH]);
    return yk_scan(h, pf, data);
}

static inline int yk_dispatch(struct yk_hotplug *h, struct pollfd *pf, int data)
{
    struct pollfd *watch = &pf[YK_WATCH], *device = &pf[YK_DEVICE];
    bool scan = false;
    if (watch->revents & POLLIN) {
        char changes[4096];
        ssize_t n = read(watch->fd, changes, sizeof changes);
        if (n > 0) scan = true;
        else if (!n || (errno != EINTR && errno != EAGAIN)) yk_close(watch);
    }
    if (watch->revents & (POLLERR | POLLHUP | POLLNVAL)) yk_close(watch);
    if (device->revents & (POLLERR | POLLHUP | POLLNVAL)) {
        if (yk_unplug(h, pf, data)) return -1;
        scan = true;
    }
    if (scan && yk_scan(h, pf, data)) return -1;
    // Replacing a descriptor above also clears its stale revents.
    if (!(device->revents & POLLIN)) return 0;
    if (!h->keys.held && !h->keys.count) {
        // Establish the pre-down timestamp only for an actual input batch.
        h->sampled=false;
        (void)yk_sleep_gap(h);
    }
    struct input_event batch[32];
    ssize_t bytes = read(device->fd, batch, sizeof batch);
    if (bytes < 0 && (errno == EINTR || errno == EAGAIN)) return 0;
    if (bytes <= 0 || bytes % (ssize_t)sizeof(batch[0])) {
        if (yk_unplug(h, pf, data)) return -1;
        return yk_scan(h, pf, data);
    }
    for (ssize_t i=0; i<bytes/(ssize_t)sizeof(batch[0]); ++i)
        if (yk_feed(&h->keys, data, h->keys.owner, &batch[i])) return -1;
    return 0;
}
