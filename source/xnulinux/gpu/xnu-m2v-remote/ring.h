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
// Optional v4 extension in the unused control page. The ring offsets stay
// identical. A zero tag selects the original query path with an older host.
enum { XR_QUERY_SLOTS = 256, XR_FACTS_V1 = 0x58464631 };
struct xr_query_stats {
    _Atomic uint64_t local, wait_us;
};
struct xr_facts {
    _Atomic uint32_t tag;
    uint32_t viewports;
    uint64_t max_buffer, threads[3];
    uint32_t name_len;
    bool has_threads, has_generation, trace;
    char name[256];
    _Alignas(128) _Atomic uint64_t generation;
    _Alignas(128) struct xr_query_stats queries[XR_QUERY_SLOTS];
};
// Optional extension of v4. One synchronous MAP/UNMAP under the guest client lock.
// A capability names one immutable published generation, never a guest address.
#define XR_WINDOW_V1 UINT32_C(0x59484f31)
#define XR_WINDOW_RELEASE UINT64_C(0x59484f31)
#include "xr-window-abi.h"
struct xr_window_key { uint64_t hi, lo, row, pitch, height; };
struct xr_window_box {
    _Atomic uint64_t token;
    struct xr_window_key key;
    _Atomic uint32_t version;
};
static inline bool xr_window_valid(const struct xr_window_key *key, uint64_t bytes) {
    return key->hi && key->lo && key->row && !(key->row & 3) &&
           key->row <= key->pitch && key->height && bytes && bytes <= (16u << 20) &&
           key->pitch <= bytes / key->height && key->pitch * key->height == bytes;
}
// Optional v4 capabilities in the reserved tail. The host publishes the
// tagged mask after OPEN. A legacy endpoint has no matching tag.
#define XR_CAP_SHARED_PLANE UINT64_C(1)
#define XR_CAP_RENDER8 UINT64_C(2)
#define XR_CAP_TAG UINT64_C(0x5944434150310000)
#define XR_RENDER8 UINT32_C(0x80000000)
struct xr_ring {
    uint64_t magic, token;
    _Atomic uint32_t stopped;
    struct xr_lane lane[2];
    struct xr_facts facts;
    // Trace only. Older peers ignore this word in the reserved page.
    _Atomic uint64_t direct_tx;
    struct xr_window_box window;
    _Atomic uint64_t capabilities, render_schema;
    _Atomic uint64_t plane_calls, plane_us, plane_lock_us, plane_map_us;
    _Atomic uint64_t plane_send_us, plane_wake_us, plane_rx_us, plane_reader_lock_us;
    unsigned char reserved[16384 - 10 * sizeof(_Atomic uint64_t) - sizeof(struct xr_window_box) - 128 - 2 * sizeof(struct xr_lane) - sizeof(struct xr_facts) - sizeof(_Atomic uint64_t)];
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
    atomic_init(&r->direct_tx, 0);
    atomic_init(&r->capabilities, 0);
    atomic_init(&r->render_schema, 0);
    atomic_init(&r->plane_calls, 0);
    atomic_init(&r->plane_us, 0);
    atomic_init(&r->plane_lock_us, 0);
    atomic_init(&r->plane_map_us, 0);
    atomic_init(&r->plane_send_us, 0);
    atomic_init(&r->plane_wake_us, 0);
    atomic_init(&r->plane_rx_us, 0);
    atomic_init(&r->plane_reader_lock_us, 0);
    atomic_init(&r->window.token, 0);
    atomic_init(&r->window.version, XR_WINDOW_V1);
    atomic_init(&r->facts.tag, 0);
    atomic_init(&r->facts.generation, UINT64_MAX);
    for (unsigned i = 0; i < XR_QUERY_SLOTS; ++i) {
        atomic_init(&r->facts.queries[i].local, 0);
        atomic_init(&r->facts.queries[i].wait_us, 0);
    }
    atomic_init(&r->stopped, 0);
}
static inline bool xr_ring_valid(struct xr_ring *r, uint64_t token) {
    return r && token && r->magic == XR_RING_MAGIC && r->token == token &&
           !atomic_load_explicit(&r->stopped, memory_order_acquire);
}
static inline bool xr_ring_supports(struct xr_ring *r, uint64_t capability) {
    if (!r || atomic_load_explicit(&r->stopped, memory_order_acquire)) return false;
    uint64_t flags = atomic_load_explicit(&r->capabilities, memory_order_acquire);
    return (flags & ~UINT64_C(0xffff)) == XR_CAP_TAG && (flags & capability) == capability;
}
static inline void xr_ring_stop(struct xr_ring *r) {
    if (r) atomic_store_explicit(&r->stopped, 1, memory_order_release);
}
// A producer reserving unpublished space must never wait for its own
// batch to drain. Only the regular stream transfer and decoder can wait.
static inline size_t xr_ring_available(struct xr_ring *r, struct xr_lane *lane, uint64_t pos, bool send, bool wait) {
    _Atomic uint64_t *peer = send ? &lane->consumer : &lane->producer;
    unsigned pause_ns = 10000;
    for (;;) {
        if (atomic_load_explicit(&r->stopped, memory_order_acquire)) return 0;
        uint64_t other = atomic_load_explicit(peer, memory_order_acquire);
        uint64_t used = send ? pos - other : other - pos;
        if (used > XR_CHANNEL) { xr_ring_stop(r); return 0; }
        size_t k = send ? XR_CHANNEL - used : used;
        if (k || !wait) return k;
        // The guest and host cannot use a common futex. Back off while
        // idle instead of spinning or blocking the only hostcall slot.
        struct timespec delay = { .tv_nsec = pause_ns };
        nanosleep(&delay, NULL);
        if (pause_ns < 1000000) pause_ns *= 2;
    }
}
static inline bool xr_ring_transfer(struct xr_ring *r, bool reply, void *p, size_t n, bool send) {
    struct xr_lane *lane = &r->lane[reply];
    _Atomic uint64_t *mine = send ? &lane->producer : &lane->consumer;
    uint64_t pos = atomic_load_explicit(mine, memory_order_relaxed);
    unsigned char *cursor = p;
    while (n) {
        size_t k = xr_ring_available(r, lane, pos, send, true);
        if (!k) return false;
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
