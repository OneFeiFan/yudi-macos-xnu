// SPDX-License-Identifier: GPL-3.0-or-later
// Optional, single owner on the B13 producer side. Independently read the
// published SND1 wire layout. The test checks offsets against xnu-sound.h
// from AFK-surf/xnulinux e1aacf6 and runs the upstream writer separately.
// No new IPC format, PipeWire graph or capture stream.
#ifndef YUDI_REC_AUDIO_SOURCE_H
#define YUDI_REC_AUDIO_SOURCE_H

#include "protocol.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error SND1 requires a little-endian host
#endif
_Static_assert(__atomic_always_lock_free(8, 0), "SND1 requires atomic 64-bit counters");

enum {
    YAS_SIZE = 65536, YAS_MAGIC = 0x31444e53, YAS_WRITTEN = 8, YAS_RUNS = 16,
    YAS_RING = 4096, YAS_CAPACITY = 8192, YAS_RATE = 48000, YAS_FRAME = 4,
    YAS_MAX = 1024 // largest burst copied off the live ring, in stereo frames
};

struct yas_source {
    int slot, shm;
    const uint8_t *map;
    uint64_t cursor, runs, sent, skipped;
    unsigned quantum;
    bool attached, synced;
};

// Suitable for anland_device_set_pre_release_cb when invoked by the owner.
// Neither the borrowed Anland fd nor the device object belongs to this code.
static inline void yas_release(void *opaque)
{
    struct yas_source *s = opaque;
    if (s->attached) {
        if (s->map) munmap((void *)s->map, YAS_SIZE);
        close(s->slot);
        close(s->shm);
    }
    *s = (struct yas_source){0};
}

// Consume a new, independently opened publication fd only on success.
// Use yas_open for the real device. The tests supply a same-size memfd.
static inline int yas_attach(struct yas_source *s, int slot, int *publication)
{
    int type, domain;
    socklen_t len = sizeof(type);
    if (s->attached || slot < 0 || *publication < 0 ||
        getsockopt(slot, SOL_SOCKET, SO_TYPE, &type, &len) || type != SOCK_SEQPACKET ||
        getsockopt(slot, SOL_SOCKET, SO_DOMAIN, &domain, &len) || domain != AF_UNIX)
        return -1;
    int owned = fcntl(slot, F_DUPFD_CLOEXEC, 3);
    if (owned < 0) return -1;
    *s = (struct yas_source){.slot=owned, .shm=*publication, .attached=true};
    *publication = -1;
    return 0;
}

static inline int yas_open(struct yas_source *s, int slot)
{
    if (s->attached || slot < 0) return -1;
    // fki_shm.c requires VM_SHARED. Open as in its player, map read-only.
    int fd = open("/dev/xnu-shm", O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISCHR(st.st_mode) || major(st.st_rdev) != 10 ||
        st.st_uid != 0 || (st.st_mode & 0777) != 0600 || yas_attach(s, slot, &fd)) {
        close(fd);
        return -1;
    }
    return 0;
}

static inline uint64_t yas_load(const struct yas_source *s, unsigned offset)
{
    return __atomic_load_n((const uint64_t *)(s->map + offset), __ATOMIC_ACQUIRE);
}

static inline bool yas_valid(const struct yas_source *s)
{
    return __atomic_load_n((const uint32_t *)s->map, __ATOMIC_ACQUIRE) == YAS_MAGIC;
}

static inline int yas_format(struct yas_source *s)
{
    struct {struct audio_msg msg; struct audio_format fmt;} packet;
    struct iovec part = {&packet, sizeof(packet)};
    struct msghdr m = {.msg_iov=&part, .msg_iovlen=1};
    ssize_t n = recvmsg(s->slot, &m, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return 0;
    if (n != (ssize_t)sizeof(packet) || (m.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) ||
        packet.msg.type != AUDIO_MSG_FORMAT || packet.msg.size != sizeof(packet.fmt) ||
        packet.fmt.role != AUDIO_ROLE_PLAYBACK || packet.fmt.format != AUDIO_FORMAT_S16LE ||
        packet.fmt.channels != 2 || packet.fmt.rate != YAS_RATE ||
        !packet.fmt.quantum || packet.fmt.quantum > YAS_MAX) return -1;
    s->quantum = packet.fmt.quantum;
    return 0;
}

// One nonblocking tick, scheduled independently of page flips. Return frames
// sent, 0 for pending/idle, -1 for teardown (the display remains usable).
static inline int yas_tick(struct yas_source *s)
{
    if (!s->attached) return -1;
    struct pollfd p[] = {{s->slot, POLLIN, 0}, {s->shm, s->map ? 0 : POLLIN, 0}};
    int ret = poll(p, 2, 0);
    if (ret < 0 && errno == EINTR) return 0;
    if (ret < 0 || ((p[0].revents | p[1].revents) & (POLLHUP | POLLERR | POLLNVAL))) goto end;
    if ((p[0].revents & POLLIN) && (s->quantum || yas_format(s))) goto end;
    if (!s->quantum) return 0;
    if (!s->map) {
        if (!(p[1].revents & POLLIN)) return 0;
        if (lseek(s->shm, 0, SEEK_END) != YAS_SIZE) goto end;
        void *ptr = mmap(NULL, YAS_SIZE, PROT_READ, MAP_SHARED, s->shm, 0);
        if (ptr == MAP_FAILED) goto end;
        s->map = ptr;
    }
    if (!yas_valid(s)) {s->synced=false; return 0;}
    uint64_t runs = yas_load(s, YAS_RUNS);
    uint64_t end_frame = yas_load(s, YAS_WRITTEN);
    if (!runs) {s->synced=false; return 0;}
    if (!s->synced || runs != s->runs || end_frame < s->cursor ||
        end_frame - s->cursor > YAS_CAPACITY) {
        if (s->synced && end_frame > s->cursor) s->skipped += end_frame-s->cursor;
        s->runs = runs;
        s->cursor = end_frame;
        s->synced = true;
        return 0; // never replay samples from a preceding run or an overwritten ring
    }
    unsigned count = (unsigned)(end_frame - s->cursor);
    if (!count) return 0;
    if (count > s->quantum) count = s->quantum;
    unsigned at = s->cursor % YAS_CAPACITY, first = YAS_CAPACITY - at;
    if (first > count) first = count;
    // The producer does not wait for readers. Stage at most one period, then
    // recheck publication and run counters before giving bytes to sendmsg.
    uint8_t block[YAS_MAX * YAS_FRAME];
    memcpy(block, s->map + YAS_RING + at*YAS_FRAME, first*YAS_FRAME);
    if (first != count)
        memcpy(block + first*YAS_FRAME, s->map + YAS_RING, (count-first)*YAS_FRAME);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    uint64_t after = yas_load(s, YAS_WRITTEN);
    if (!yas_valid(s) || yas_load(s, YAS_RUNS) != runs ||
        after < end_frame || after-s->cursor > YAS_CAPACITY) {
        s->synced=false;
        return 0;
    }
    struct audio_msg h = {AUDIO_MSG_PCM, count*YAS_FRAME};
    struct iovec parts[] = {{&h, sizeof(h)}, {block, h.size}};
    struct msghdr m = {.msg_iov=parts, .msg_iovlen=2};
    ssize_t n = sendmsg(s->slot, &m, MSG_DONTWAIT | MSG_NOSIGNAL);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return 0;
    if (n != (ssize_t)(sizeof(h)+h.size)) goto end;
    s->cursor += count;
    s->sent += count;
    return (int)count;
end:
    yas_release(s);
    return -1;
}
#endif
