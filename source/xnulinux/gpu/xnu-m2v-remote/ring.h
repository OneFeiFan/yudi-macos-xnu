// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef YUDI_XR_RING_H
#define YUDI_XR_RING_H
#include "xnu-map.h"
#include <stdatomic.h>
#include <string.h>
#include <time.h>

// Each direction has one writer and one reader, serialized by the existing
// client/answer locks. Bytes carry the original M2V records, no envelopes.
#define XR_RING_MAGIC UINT64_C(0x595544494d325604)
#define XR_DRAIN UINT32_C(0x5944524e)
enum { XR_CHANNEL = 256 * 1024 };
struct xr_lane {
    _Alignas(128) _Atomic uint64_t producer;
    _Alignas(128) _Atomic uint64_t consumer;
};
struct xr_ring {
    uint64_t magic, token;
    _Atomic uint32_t stopped;
    struct xr_lane lane[2];
    unsigned char reserved[16384 - 128 - 2 * sizeof(struct xr_lane)];
    unsigned char bytes[2][XR_CHANNEL];
};
_Static_assert(sizeof(struct xr_ring) == XR_RING_BYTES && offsetof(struct xr_ring, bytes) == 16384, "ring ABI");
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2 && ATOMIC_INT_LOCK_FREE == 2 && ATOMIC_LONG_LOCK_FREE == 2,
               "shared indices must be lock-free");
static inline void xr_ring_init(struct xr_ring *r, uint64_t token) {
    r->magic = XR_RING_MAGIC;
    r->token = token;
    for (int i = 0; i < 2; i++) {
        atomic_init(&r->lane[i].producer, 0);
        atomic_init(&r->lane[i].consumer, 0);
    }
    atomic_init(&r->stopped, 0);
}
static inline bool xr_ring_valid(struct xr_ring *r, uint64_t token) {
    return r && token && r->magic == XR_RING_MAGIC && r->token == token &&
           !atomic_load_explicit(&r->stopped, memory_order_acquire);
}
static inline void xr_ring_stop(struct xr_ring *r) {
    if (r) atomic_store_explicit(&r->stopped, 1, memory_order_release);
}
static inline bool xr_ring_transfer(struct xr_ring *r, bool reply, void *p, size_t n, bool send) {
    struct xr_lane *lane = &r->lane[reply];
    _Atomic uint64_t *mine = send ? &lane->producer : &lane->consumer;
    _Atomic uint64_t *peer = send ? &lane->consumer : &lane->producer;
    uint64_t pos = atomic_load_explicit(mine, memory_order_relaxed);
    unsigned pause_ns = 10000;
    unsigned char *cursor = p;
    while (n) {
        if (atomic_load_explicit(&r->stopped, memory_order_acquire)) return false;
        uint64_t other = atomic_load_explicit(peer, memory_order_acquire);
        uint64_t used = send ? pos - other : other - pos;
        if (used > XR_CHANNEL) { xr_ring_stop(r); return false; }
        size_t k = send ? XR_CHANNEL - used : used;
        if (!k) {
            // The guest and host cannot use a common futex. Back off while
            // idle instead of spinning or blocking the only hostcall slot.
            struct timespec delay = { .tv_nsec = pause_ns };
            nanosleep(&delay, NULL);
            if (pause_ns < 1000000) pause_ns *= 2;
            continue;
        }
        pause_ns = 10000;
        size_t off = pos & (XR_CHANNEL - 1);
        if (k > XR_CHANNEL - off) k = XR_CHANNEL - off;
        if (k > n) k = n;
        unsigned char *slot = r->bytes[reply] + off;
        if (send) memcpy(slot, cursor, k);
        else memcpy(cursor, slot, k);
        cursor += k; n -= k; pos += k;
        atomic_store_explicit(mine, pos, memory_order_release);
    }
    return true;
}
static inline bool xr_ring_read(struct xr_ring *r, bool reply, void *p, size_t n) {
    return xr_ring_transfer(r, reply, p, n, false);
}
static inline bool xr_ring_write(struct xr_ring *r, bool reply, const void *p, size_t n) {
    return xr_ring_transfer(r, reply, (void *)p, n, true);
}
#endif
