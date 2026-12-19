// SPDX-License-Identifier: GPL-2.0-or-later
// The XnuDrm guest writes directly to shared memory. The Linux v2/v3
// comparison harness keeps its inherited local socket.
//
// The client keeps ordinary shared mappings through final use. Other buffers
// use upstream page deltas. Only handles, never process pointers, go on wire.
#define _GNU_SOURCE
#include <errno.h>
#include <time.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#ifndef XR_RING
#include <sys/socket.h>
#include <sys/uio.h>
#endif
#include <unistd.h>
#include "xnu_m2v.h"
#include "proto.h"
#ifndef XR_RING
#include "local_fd.h"
#endif
#ifndef XR_XNU_MAP
#include "shared_fd.h"
#endif

#ifdef XR_XNU_MAP
// Fixed when the renderer connection is opened, not sent over the wire.
extern uint32_t xr_guest_connection(void);
#endif
struct xh {
    uint64_t id;
    uint32_t kind;
    uint32_t owners; // caller, texture views, argument encoders and recorded commands
    struct xh *parent;	// an encoder's command buffer
    struct xh *buf;	// a texture's buffer; an argument encoder's argument buffer
    uint64_t serial;	// ids are used again: this is not
    uint64_t fmt;	// a texture's pixel format, 0 when it was not said
    // a buffer
    uint8_t *mem; uint64_t len; uint64_t *hash; uint64_t opts; bool mapped, shared;
#ifdef XR_XNU_MAP
    struct xr_view view;
#ifdef XR_RING
    struct xr_window_key *window;
#endif
#endif
    struct xh *last_cb; uint32_t last_idx;
    uint64_t cached[2]; bool have[2];	// gpu address / resource id
    // a command buffer
    struct xh **ref; uint8_t *refw; uint32_t nref, capref;
    bool committed, final, asked, uses_shared, retired; uint32_t status; char *err;
#ifdef XR_RING
    // A private guest subscription. No guest function or address is sent.
    void (*enqueue)(void *, uint32_t);
    void *context;
#endif
};

static pthread_mutex_t xr_mu = PTHREAD_MUTEX_INITIALIZER;	// the stream out, the handles
#ifdef XR_RING
static struct xr_view command_view;
static _Atomic unsigned xr_plane_sampling;
static pthread_t reader_thread, flusher_thread;
static bool has_reader, has_flusher, xr_push_capable;
static bool xr_connected(void) { return command_view.base != NULL; }
static void xr_disconnect(void) { xr_ring_stop(command_view.base); }
#else
static int xr_fd = -1;
static bool xr_connected(void) { return xr_fd >= 0; }
static void xr_disconnect(void) { shutdown(xr_fd, SHUT_RDWR); }
#endif
static _Atomic bool xr_dead;
static uint8_t *xr_out; static size_t xr_outn; enum { XR_OUT = 1 << 20, XR_ROOM = 1 << 16 };
static uint8_t *xr_msg;	// the message being written
static uint64_t xr_next_serial = 1, xr_next_id = 1, *xr_free_ids; static size_t xr_nfree, xr_capfree;
static struct xh **xr_tab; static size_t xr_ntab;
static uint64_t xr_next_req = 1, xr_cur_req;
static pthread_cond_t xr_pending = PTHREAD_COND_INITIALIZER;
static pthread_cond_t xr_drained = PTHREAD_COND_INITIALIZER;
static unsigned xr_retiring, xr_deferred;
static unsigned long xr_page_bytes_in, xr_shared_grants;
unsigned long xm2v_remote_answers, xm2v_remote_bytes_out, xm2v_remote_bytes_in, xm2v_remote_buffer_bytes, xm2v_remote_hashed;

enum reply_kind { XR_NORMAL, XR_SCHEDULE, XR_TERMINAL };
struct waiter { enum reply_kind push; uint64_t started, received, lock_begin, lock_end; uint32_t sample_op; int backing; bool expects_fd, retire; uint64_t req; uint8_t *data; uint64_t len; bool done; pthread_cond_t cv; struct waiter *next; uint64_t status_of, status_serial; };	// status_of: nobody waits, the answer is the status of the command buffer with that id and serial
static pthread_mutex_t rp_mu = PTHREAD_MUTEX_INITIALIZER;
static struct waiter *rp_waiters;
// Only the existing flusher takes xr_mu for asynchronous replies. The sole
// reader must always be able to drain the socket while another thread writes.
static struct waiter *rp_ready, **rp_tail = &rp_ready;
static bool rp_dirty;
static int xr_nwait;	// answers being waited for
struct notify { uint64_t token; Xm2vSharedEventNotifyFn fn; void *ctx; uint64_t value; struct notify *next; };
static struct notify *rp_notifies; static uint64_t rp_next_token = 1;

static void xr_die(const char *what) {
    if (!xr_dead) fprintf(stderr, "xm2v remote: %s: %s; the renderer is gone\n", what, strerror(errno));
    xr_dead = true;
#ifdef XR_RING
    xr_disconnect();
#endif
    pthread_cond_broadcast(&xr_drained);
    pthread_mutex_lock(&rp_mu);
    pthread_cond_signal(&xr_pending);
    for (struct waiter *w = rp_waiters; w; w = w->next) { w->done = true; pthread_cond_signal(&w->cv); }
    pthread_mutex_unlock(&rp_mu);
}
static void xr_write(const void *p, size_t n) {
#ifdef XR_RING
    if (xr_dead) return;
    if (!xr_ring_write(command_view.base, false, p, n)) { errno = EPIPE; xr_die("ring write"); }
    else xm2v_remote_bytes_out += n;
#else
    while (n && !xr_dead) {
#ifdef MSG_NOSIGNAL
        ssize_t r = send(xr_fd, p, n, MSG_NOSIGNAL);
#else
        ssize_t r = send(xr_fd, p, n, 0);
#endif
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) { xr_die("send"); return; }
        p = (const char *)p + r; n -= r; xm2v_remote_bytes_out += r;
    }
#endif
}
#ifdef XR_RING
// xr_mu protects the entire unpublished batch. [0, staged) is already in
// the ring, [staged, xr_outn) is in xr_out at the same logical offsets.
// Never wait for space here: the reader cannot see this batch until flush.
static struct {
    uint64_t pos;
    size_t room, staged, direct, vertex_end;
} xr_batch;
static uint64_t xr_direct_tx;

static void xr_stage_tail(struct xr_ring *r) {
    size_t n = xr_outn - xr_batch.staged;
    if (!n) return;
    size_t off = (xr_batch.pos + xr_batch.staged) & (XR_CHANNEL - 1);
    size_t first = n < XR_CHANNEL - off ? n : XR_CHANNEL - off;
    memcpy(r->bytes[0] + off, xr_out + xr_batch.staged, first);
    if (first != n) memcpy(r->bytes[0], xr_out + xr_batch.staged + first, n - first);
    xr_batch.staged = xr_outn;
}

static uint8_t *xr_reserve(size_t n) {
    if (xr_dead) return NULL;
    struct xr_ring *r = command_view.base;
    if (!xr_batch.staged) {
        xr_batch.pos = atomic_load_explicit(&r->lane[0].producer, memory_order_relaxed);
        xr_batch.room = xr_ring_available(r, &r->lane[0], xr_batch.pos, true, false);
    }
    size_t off = (xr_batch.pos + xr_outn) & (XR_CHANNEL - 1);
    if (xr_outn + n > xr_batch.room || off + n > XR_CHANNEL) return NULL;
    // Copy any intervening private records once, without publishing them.
    xr_stage_tail(r);
    xr_batch.staged += n;
    xr_batch.direct += n;
    return r->bytes[0] + off;
}
#endif

static void xr_flush(void) {
    if (!xr_outn) return;
    size_t sent = 0;
#ifdef XR_RING
    if (xr_batch.staged && !xr_dead) {
        struct xr_ring *r = command_view.base;
        struct xr_lane *lane = &r->lane[0];
        size_t room = xr_ring_available(r, lane, xr_batch.pos, true, false);
        if (room < xr_batch.staged || atomic_load_explicit(&lane->producer, memory_order_relaxed) != xr_batch.pos) {
            errno = EPIPE;
            xr_die("ring publish");
        } else {
            if (xr_outn <= room) xr_stage_tail(r);
            sent = xr_batch.staged;
            xr_direct_tx += xr_batch.direct;
            if (atomic_load_explicit(&r->facts.tag, memory_order_acquire) == XR_FACTS_V1 && r->facts.trace)
                atomic_store_explicit(&r->direct_tx, xr_direct_tx, memory_order_relaxed);
            atomic_store_explicit(&lane->producer, xr_batch.pos + sent, memory_order_release);
            xm2v_remote_bytes_out += sent;
        }
    }
    xr_batch.staged = xr_batch.direct = xr_batch.vertex_end = 0;
#endif
    // A private suffix may exceed the channel. Publish the prefix before
    // the first potentially blocking write, even for a completely full ring.
    if (sent < xr_outn) xr_write(xr_out + sent, xr_outn - sent);
    xr_outn = 0;
}
static void xr_lock(void) { pthread_mutex_lock(&xr_mu); }
static void xr_unlock(void) { pthread_mutex_unlock(&xr_mu); }
#define XID(p) ((p) ? ((const struct xh *)(p))->id : 0)

static struct xh *xr_new(uint32_t kind, struct xh *first) {
    struct xh *h = calloc(1, sizeof *h);
    h->kind = kind; h->owners = 1; h->serial = xr_next_serial++;
    if (xr_nfree) h->id = xr_free_ids[--xr_nfree]; else h->id = xr_next_id++;
    if (h->id >= xr_ntab) { size_t n = xr_ntab ? xr_ntab * 2 : 4096; xr_tab = realloc(xr_tab, n * sizeof *xr_tab); memset(xr_tab + xr_ntab, 0, (n - xr_ntab) * sizeof *xr_tab); xr_ntab = n; }
    xr_tab[h->id] = h;
    if (kind == K_Xm2vComputeEncoder || kind == K_Xm2vRenderEncoder || kind == K_Xm2vBlitEncoder) h->parent = first;
    return h;
}
static void xr_drop_buffer(struct xh *b);
static void xr_free(struct xh *h) {
    if (!h) return;
    xr_drop_buffer(h->buf);
    for (uint32_t i = 0; i < h->nref; ++i) xr_drop_buffer(h->ref[i]);
    if (xr_nfree == xr_capfree) { xr_capfree = xr_capfree ? xr_capfree * 2 : 1024; xr_free_ids = realloc(xr_free_ids, xr_capfree * sizeof *xr_free_ids); }
    xr_free_ids[xr_nfree++] = h->id;
    xr_tab[h->id] = 0;
#ifdef XR_XNU_MAP
    if (h->view.token) {
        if (!xr_view_drop(xr_guest_connection(), &h->view)) xr_die("XnuDrm unmap");
    } else
#endif
    if (h->mem) {
        if (h->shared) munmap(h->mem, h->len);
        else if (h->mapped) munmap(h->mem, (h->len + 16383) & ~16383ull);
        else free(h->mem);
    }
#if defined(XR_XNU_MAP) && defined(XR_RING)
    free(h->window);
#endif
    free(h->hash); free(h->ref); free(h->refw); free(h->err);
    h->id = 0; h->kind = 0;
    free(h);
}
static void xr_retain(struct xh *b) { if (b) ++b->owners; }

#ifdef XR_RING
_Static_assert((unsigned)OP_COUNT <= XR_QUERY_SLOTS, "query slots");
// Read the immutable properties published with OPEN. Never infer the active
// recovery generation from a previous RPC, including after connection loss.
static struct xr_facts *xr_device_facts(const Xm2vDevice *dev) {
    struct xr_ring *r = command_view.base;
    if (!r || !dev || xr_dead || XID(dev) != 1 || !xr_ring_valid(r, command_view.token))
        return NULL;
    return atomic_load_explicit(&r->facts.tag, memory_order_acquire) == XR_FACTS_V1 ? &r->facts : NULL;
}
static void xr_hit(struct xr_facts *f, uint32_t op) {
    if (f->trace) atomic_fetch_add_explicit(&f->queries[op].local, 1, memory_order_relaxed);
}
static uint64_t xr_clock_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}
// Exact keys, scoped to the single device. Only cache valid boolean replies.
struct xr_cap { uint32_t op; uint64_t key; bool value; };
static struct xr_cap xr_caps[32];
static unsigned xr_cap_count;
static bool xr_cap_lookup(uint32_t op, uint64_t key, bool *v) {
    for (unsigned i = 0; i < xr_cap_count; ++i)
        if (xr_caps[i].op == op && xr_caps[i].key == key) { *v = xr_caps[i].value; return true; }
    return false;
}
static bool xr_cap_reply(uint64_t req, uint32_t op, uint64_t key);
#endif

static inline void xr_start_record(void) {
    if (xr_outn + XR_ROOM > XR_OUT) xr_flush();
    if (!xr_outn) {
        pthread_mutex_lock(&rp_mu);
        rp_dirty = true;
        pthread_cond_signal(&xr_pending);
        pthread_mutex_unlock(&rp_mu);
    }
}

static uint8_t *xr_begin(uint32_t op, uint64_t req) {
#ifdef XR_RING
    if (req && op < OP_COUNT && command_view.base) {
        struct xr_facts *f = &((struct xr_ring *)command_view.base)->facts;
        if (atomic_load_explicit(&f->tag, memory_order_acquire) == XR_FACTS_V1 && f->trace) {
            // The waiter is registered under xr_mu before the record can be sent.
            pthread_mutex_lock(&rp_mu);
            if (rp_waiters && rp_waiters->req == req) {
                rp_waiters->sample_op = op;
                rp_waiters->started = xr_clock_us();
            }
            pthread_mutex_unlock(&rp_mu);
        }
    }
#endif
    xr_start_record();
#ifdef XR_RING
    size_t size = xr_fixed_bytes(op);
    xr_msg = size ? xr_reserve(sizeof(struct xr_hdr) + size) : NULL;
    if (!xr_msg)
#endif
        xr_msg = xr_out + xr_outn;
    struct xr_hdr h = { op, 0, 0, req };
    memcpy(xr_msg, &h, sizeof h);
    return xr_msg + sizeof h;
}
static uint8_t *xr_u64(uint8_t *m, uint64_t v) { memcpy(m, &v, 8); return m + 8; }
static uint8_t *xr_f64(uint8_t *m, double v) { memcpy(m, &v, 8); return m + 8; }
static uint8_t *xr_bytes(uint8_t *m, const void *p, size_t n) {	// small ones only (XR_ROOM)
    if (m + n + 8 > xr_out + XR_OUT) { fprintf(stderr, "xm2v remote: a message too long\n"); abort(); }
    memcpy(m, p, n); memset(m + n, 0, -n & 7); return m + ((n + 7) & ~7ul);
}
static uint8_t *xr_str(uint8_t *m, const char *s) {
    if (!s) return xr_u64(m, ~0ull);
    size_t n = strlen(s) + 1; m = xr_u64(m, n); return xr_bytes(m, s, n);
}
static void xr_end_raw(uint8_t *m, const void *raw, uint64_t n) {	// the message ends with n bytes from elsewhere
    uint64_t len = (uint64_t)(m - xr_msg) - sizeof(struct xr_hdr) + n;
    memcpy(xr_msg + 8, &len, 8);
#ifdef XR_RING
    if (xr_batch.staged > xr_outn) {
        // Only generated fixed-width records can reserve the ring.
        if (n || (size_t)(m - xr_msg) != xr_batch.staged - xr_outn) abort();
        xr_outn = xr_batch.staged;
        return;
    }
#endif
    xr_outn = m - xr_out;
    if (!n) return;
    if (n <= 4096 && xr_outn + n <= XR_OUT) { memcpy(xr_out + xr_outn, raw, n); xr_outn += n; return; }
    xr_flush(); xr_write(raw, n);
}
static void xr_end(uint8_t *m) { xr_end_raw(m, 0, 0); }
// A compact render record occupies the same bytes as the old payload.
// Replace the first (encoder) word with op and id, then write the remaining
// arguments in place. No compact record can wrap, spill or be split by a
// publication. A private suffix or an older host uses the full v4 header.
static inline uint8_t *xr_render_begin(uint32_t op, uint64_t encoder) {
#ifdef XR_RING
    struct xr_ring *r = command_view.base;
    if (encoder <= UINT32_MAX && xr_ring_supports(r, XR_CAP_RENDER8) &&
        atomic_load_explicit(&r->render_schema, memory_order_relaxed) == XR_RENDER8_SCHEMA) {
        xr_start_record();
        uint8_t *p = xr_reserve(xr_fixed_bytes(op));
        if (p) {
            uint32_t fields[2] = {XR_RENDER8 | op, (uint32_t)encoder};
            memcpy(p, fields, sizeof fields);
            xr_msg = NULL;
            return p + sizeof fields;
        }
    }
#endif
    return xr_u64(xr_begin(op, 0), encoder);
}
#ifdef XR_RING
// Only the last unflushed compact binding can grow. xr_mu protects the
// unpublished prefix. No pointer or reference survives a flush. The first
// three words still contain the encoder, full buffer id and byte offset.
static inline bool xr_join_vertex_draw(uint64_t enc, uint64_t prim, uint64_t start,
                                       uint64_t count, uint64_t instances, uint64_t base) {
    if (!xr_outn || xr_batch.vertex_end != xr_outn || xr_dead ||
        prim > UINT8_MAX || instances > UINT16_MAX ||
        (start | count | base | enc) > UINT32_MAX) return false;
    size_t off = (xr_batch.pos + xr_outn - 32) & (XR_CHANNEL - 1);
    if (off > XR_CHANNEL - 40 || xr_outn + 8 > xr_batch.room) return false;
    struct xr_ring *r = command_view.base;
    uint8_t *record = r->bytes[0] + off;
    uint32_t id;
    memcpy(&id, record + 4, sizeof id);
    if (id != enc) return false;
    uint64_t slot;
    memcpy(&slot, record + 24, sizeof slot);
    if (slot > UINT8_MAX) return false;
    uint32_t op = XR_RENDER8 | XR_VERTEX_DRAW;
    memcpy(record, &op, sizeof op);
    xr_u64(record + 24, slot | (prim << 8) | (instances << 16) | (base << 32));
    xr_u64(record + 32, start | (count << 32));
    xr_batch.direct += 8;
    xr_batch.staged = xr_outn += 8;
    return true;
}
#endif
static inline void xr_render_end(uint8_t *m) {
#ifdef XR_RING
    if (!xr_msg) {
        struct xr_ring *r = command_view.base;
        size_t off = (xr_batch.pos + xr_outn) & (XR_CHANNEL - 1);
        if (m != r->bytes[0] + off + (xr_batch.staged - xr_outn)) abort();
        xr_outn = xr_batch.staged;
        return;
    }
#endif
    xr_end(m);
}

static uint64_t xr_request(bool expects_fd) {
    struct waiter *w = calloc(1, sizeof *w);
    w->backing = -1;
    w->expects_fd = expects_fd;
    pthread_cond_init(&w->cv, 0);
    pthread_mutex_lock(&rp_mu);
    w->req = xr_cur_req = xr_next_req++;
    w->next = rp_waiters; rp_waiters = w; xr_nwait++;
    pthread_mutex_unlock(&rp_mu);
    return w->req;
}
static uint64_t xr_req(void) { return xr_request(false); }
// Sends what is written, lets go of the stream and waits for the answer. The answer is the caller's to free.
struct xr_plane_time { uint64_t entered, locked, mapping, mapped; };
static uint8_t *xr_collect(uint64_t req, uint64_t *len, int *backing, const struct xr_plane_time *timing) {
#ifdef XR_RING
    if (timing) atomic_fetch_add_explicit(&xr_plane_sampling, 1, memory_order_relaxed);
#endif
    xr_flush();
#ifdef XR_RING
    const uint64_t sent = timing ? xr_clock_us() : 0;
#else
    (void)timing;
#endif
    xr_unlock();
    pthread_mutex_lock(&rp_mu);
    struct waiter **pw = &rp_waiters, *w;
    while ((w = *pw) && w->req != req) pw = &w->next;
    while (!w->done && !xr_dead) pthread_cond_wait(&w->cv, &rp_mu);
#ifdef XR_RING
    if (timing) atomic_fetch_sub_explicit(&xr_plane_sampling, 1, memory_order_relaxed);
    // Only a complete successful pair contributes to the guest breakdown.
    // Keep timestamps in the guest monotonic domain. An immediate reply
    // may already have reached the reader before xr_flush returns.
    if (timing && w->received && w->data && w->len == 8) {
        uint64_t ack;
        memcpy(&ack, w->data, 8);
        struct xr_ring *r = command_view.base;
        if (ack && r) {
            const uint64_t resumed = xr_clock_us();
            const uint64_t published = sent < w->received ? sent : w->received;
            const uint64_t map = timing->mapped - timing->mapping;
            atomic_fetch_add_explicit(&r->plane_lock_us, timing->locked - timing->entered, memory_order_relaxed);
            atomic_fetch_add_explicit(&r->plane_map_us, map, memory_order_relaxed);
            atomic_fetch_add_explicit(&r->plane_send_us, published - timing->locked - map, memory_order_relaxed);
            atomic_fetch_add_explicit(&r->plane_rx_us, w->received - published, memory_order_relaxed);
            // This overlaps rx_us. Exclude time before flush returned.
            uint64_t begin = w->lock_begin < published ? published : w->lock_begin;
            if (w->lock_end > begin)
                atomic_fetch_add_explicit(&r->plane_reader_lock_us, w->lock_end - begin, memory_order_relaxed);
            atomic_fetch_add_explicit(&r->plane_wake_us, resumed - w->received, memory_order_relaxed);
            atomic_fetch_add_explicit(&r->plane_us, resumed - timing->entered, memory_order_relaxed);
            atomic_fetch_add_explicit(&r->plane_calls, 1, memory_order_relaxed);
        }
    }
#endif
    for (pw = &rp_waiters; *pw != w; pw = &(*pw)->next) ;
    *pw = w->next; xr_nwait--;
    pthread_mutex_unlock(&rp_mu);
    if (backing) *backing = w->backing;
    uint8_t *d = w->data; if (len) *len = d ? w->len : 0;
    pthread_cond_destroy(&w->cv); free(w);
    xm2v_remote_answers++;
    return d;
}
static uint8_t *xr_wait(uint64_t req, uint64_t *len) {
    return xr_collect(req, len, NULL, NULL);
}
#ifdef XR_RING
static bool xr_cap_reply(uint64_t req, uint32_t op, uint64_t key) {
    uint64_t len, result = 0;
    uint8_t *d = xr_wait(req, &len);
    if (d && len == sizeof result) {
        memcpy(&result, d, sizeof result);
        xr_lock();
        bool known;
        if (result <= 1 && !xr_dead && xr_cap_count < sizeof xr_caps / sizeof *xr_caps &&
            !xr_cap_lookup(op, key, &known))
            xr_caps[xr_cap_count++] = (struct xr_cap){op, key, result != 0};
        xr_unlock();
    }
    free(d);
    return result != 0;
}
#endif
static uint64_t xr_wait_u64(uint64_t req) {
    uint64_t len, v = 0; uint8_t *d = xr_wait(req, &len);
    if (d && len >= 8) memcpy(&v, d, 8);
    free(d); return v;
}

static void xr_took_status_id(uint64_t id, uint64_t serial, uint8_t *d, uint64_t len);
static void xr_finish_retire(uint64_t id, uint64_t serial, const uint8_t *d, uint64_t len);
#ifdef XR_RING
static void xr_accept_push(struct waiter *);
#endif
static void *xr_notify_thread(void *p) { struct notify *n = p; n->fn(n->ctx, n->value); free(n); return 0; }
static bool xr_read(void *p, size_t n) {
#ifdef XR_RING
    if (!xr_ring_read(command_view.base, true, p, n)) { errno = EPIPE; return false; }
    xm2v_remote_bytes_in += n;
#else
    while (n) { ssize_t r = recv(xr_fd, p, n, 0); if (r < 0 && errno == EINTR) continue; if (r <= 0) return false; p = (char *)p + r; n -= r; xm2v_remote_bytes_in += r; }
#endif
    return true;
}
static void *xr_reader(void *unused) {
    (void)unused;
    for (;;) {
        struct xr_ans a;
        if (!xr_read(&a, sizeof a)) break;
        if (a.len == XR_FD_REPLY) {
#ifdef XR_XNU_MAP
            errno = EPROTO;
            break; // no ancillary record can follow in the XnuDrm protocol
#else
            int backing = xr_receive_descriptor(xr_fd);
            if (backing < 0) break;
            xm2v_remote_bytes_in++;
            pthread_mutex_lock(&rp_mu);
            struct waiter *w = rp_waiters;
            while (w && w->req != a.req) w = w->next;
            if (!w || !w->expects_fd || w->done) {
                pthread_mutex_unlock(&rp_mu);
                close(backing);
                break;
            }
            w->backing = backing;
            w->done = true;
            pthread_cond_signal(&w->cv);
            pthread_mutex_unlock(&rp_mu);
            continue;
#endif
        }
        if (a.len > XR_MAX_MSG || (a.req == XR_CALLBACK && a.len != 16)) break;
        uint8_t *d = malloc(a.len + 8);
        if (!d || !xr_read(d, a.len)) { free(d); break; }
#ifdef XR_RING
        // Only time short replies while a traced joint creation is in flight.
        uint64_t before_lock = a.len == 8 && atomic_load_explicit(&xr_plane_sampling, memory_order_relaxed)
                                   ? xr_clock_us() : 0;
#endif
        pthread_mutex_lock(&rp_mu);
#ifdef XR_RING
        uint64_t after_lock = before_lock ? xr_clock_us() : 0;
#endif
        if (a.req == XR_CALLBACK) {
            uint64_t token, value; memcpy(&token, d, 8); memcpy(&value, d + 8, 8); free(d);
            struct notify **pn = &rp_notifies, *n;
            while ((n = *pn) && n->token != token) pn = &n->next;
            if (n) { *pn = n->next; n->value = value; pthread_t t; pthread_create(&t, 0, xr_notify_thread, n); pthread_detach(t); }
        } else {
            struct waiter **pw = &rp_waiters, *w;
            while ((w = *pw) && w->req != a.req) pw = &w->next;
#ifdef XR_RING
            if (w && w->started) {
                struct xr_ring *r = command_view.base;
                w->lock_begin = before_lock;
                w->lock_end = after_lock;
                w->received = xr_clock_us();
                atomic_fetch_add_explicit(&r->facts.queries[w->sample_op].wait_us,
                                          w->received - w->started, memory_order_relaxed);
            }
#endif
            if (w && w->status_of) {
                *pw = w->next;
                w->data = d;
                w->len = a.len;
                w->next = NULL;
                *rp_tail = w;
                rp_tail = &w->next;
                pthread_cond_signal(&xr_pending);
                pthread_mutex_unlock(&rp_mu);
                continue;
            }
            if (w) { w->data = d; w->len = a.len; w->done = true; pthread_cond_signal(&w->cv); } else free(d);
        }
        pthread_mutex_unlock(&rp_mu);
    }
    if (!xr_dead) xr_die("recv");
    return 0;
}
// What is written and not sent goes within a millisecond, whatever the caller does next.
static void *xr_flusher(void *unused) {
    (void)unused;
    for (;;) {
        pthread_mutex_lock(&rp_mu);
        while (!rp_dirty && !rp_ready && !xr_dead) pthread_cond_wait(&xr_pending, &rp_mu);
        bool stop = xr_dead;
#ifdef XR_RING
        if (stop) {
            // Stop accepting late replies. Keep already received data in
            // FIFO order, then fail all outstanding subscriptions exactly
            // once. Synchronous waiters still own their individual slots.
            struct waiter **link = &rp_waiters, *pending;
            while ((pending = *link)) {
                if (!pending->status_of) {
                    // Local close also sets xr_dead, without going through
                    // xr_die(). Wake any explicit RPC left at shutdown.
                    pthread_cond_signal(&pending->cv);
                    link = &pending->next;
                    continue;
                }
                *link = pending->next;
                pending->next = NULL;
                *rp_tail = pending;
                rp_tail = &pending->next;
            }
        }
#endif
        struct waiter *list = rp_ready;
        rp_ready = NULL;
        rp_tail = &rp_ready;
        rp_dirty = false;
        pthread_mutex_unlock(&rp_mu);
        if (!list && !xr_dead) usleep(1000);
        while (list) {
            struct waiter *w = list;
            list = w->next;
#ifdef XR_RING
            if (w->push) xr_accept_push(w);
            else
#endif
            if (w->retire)
                xr_finish_retire(w->status_of, w->status_serial, w->data, w->len);
            else
                xr_took_status_id(w->status_of, w->status_serial, w->data, w->len);
            free(w->data);
            pthread_cond_destroy(&w->cv);
            free(w);
        }
        // Loss during a batch can leave more replies or pending slots.
        // Exit only after the iteration that actually detached them.
        if (stop) return NULL;
        xr_lock(); xr_flush(); xr_unlock();
    }
}

/* ---- buffers ---- */

static uint64_t xr_pages(uint64_t len) { return (len + XR_PAGE - 1) / XR_PAGE; }
static uint64_t xr_page_len(const struct xh *b, uint64_t page) { uint64_t o = page * XR_PAGE; return b->len - o < XR_PAGE ? b->len - o : XR_PAGE; }
static void xr_hash_all(struct xh *b) { for (uint64_t i = 0, n = xr_pages(b->len); i < n; i++) b->hash[i] = xr_hash(b->mem + i * XR_PAGE, xr_page_len(b, i)); }
static bool xr_cpu_visible(const struct xh *b) { return ((b->opts >> 4) & 15) != 2; }	// not MTLStorageModePrivate
// Sends the pages of a buffer that are not what the server has.
static void xr_sync_buffer(struct xh *b) {
    if (b->shared || !b->mem || !xr_cpu_visible(b)) return;
    uint64_t n = xr_pages(b->len), run = ~0ull;
    xm2v_remote_hashed += b->len;
    for (uint64_t i = 0; i <= n; i++) {
        bool dirty = false;
        if (i < n) { uint64_t h = xr_hash(b->mem + i * XR_PAGE, xr_page_len(b, i)); if (h != b->hash[i]) { b->hash[i] = h; dirty = true; } }
        if (dirty) { if (run == ~0ull) run = i; continue; }
        if (run == ~0ull) continue;
        uint64_t off = run * XR_PAGE, len = (i < n ? i * XR_PAGE : b->len) - off;
        uint8_t *m = xr_begin(OP_BUFFER_WRITE, 0);
        m = xr_u64(m, b->id); m = xr_u64(m, off); m = xr_u64(m, len);
        xr_end_raw(m, b->mem + off, len);
        xm2v_remote_buffer_bytes += len;
        run = ~0ull;
    }
}
static void xr_ref_buffer(struct xh *owner, struct xh *b, bool write) {
    struct xh *cb = owner && owner->kind == K_Xm2vCommandBuffer ? owner : owner ? owner->parent : 0;
    if (!cb || !b || !b->mem) return;
    if (b->last_cb == cb && b->last_idx < cb->nref && cb->ref[b->last_idx] == b) { cb->refw[b->last_idx] |= write; return; }
    for (uint32_t i = 0; i < cb->nref; i++) if (cb->ref[i] == b) { cb->refw[i] |= write; b->last_cb = cb; b->last_idx = i; return; }
    if (cb->nref == cb->capref) { cb->capref = cb->capref ? cb->capref * 2 : 16; cb->ref = realloc(cb->ref, cb->capref * sizeof *cb->ref); cb->refw = realloc(cb->refw, cb->capref); }
    xr_retain(b);
    cb->uses_shared |= b->shared;
    b->last_cb = cb; b->last_idx = cb->nref; cb->ref[cb->nref] = b; cb->refw[cb->nref++] = write;
}
// A texture over a buffer: the buffer is what goes and comes. Written only where the GPU may write the texture: a buffer
// that is only sampled is not looked through for changes after every frame.
static void xr_ref_texture(struct xh *owner, struct xh *t, bool write) { if (t && t->buf) xr_ref_buffer(owner, t->buf, write); }
// Takes changed ranges of buffers from an answer: (id, offset, length, bytes) until the end.
static void xr_take_ranges(const uint8_t *d, const uint8_t *end, struct xh *only) {
    while (d + 24 <= end) {
        uint64_t id, off, len; memcpy(&id, d, 8); memcpy(&off, d + 8, 8); memcpy(&len, d + 16, 8); d += 24;
        struct xh *b = only ? only : id < xr_ntab ? xr_tab[id] : 0;
        if (len > (uint64_t)(end - d)) break;
        if (b && !b->shared && b->kind == K_Xm2vBuffer && b->mem && off <= b->len && len <= b->len - off) {
            xr_page_bytes_in += len;
            memcpy(b->mem + off, d, len);
            if (!only) for (uint64_t p = off / XR_PAGE; p * XR_PAGE < off + len; p++) b->hash[p] = xr_hash(b->mem + p * XR_PAGE, xr_page_len(b, p));
        }
        d += (len + 7) & ~7ull;
    }
}

// A grant is a Linux descriptor (v2) or a confirmed map token (v3). Do not expose a handle
// until the local mapping is valid. A refused import is never silently retried
// as a different allocation with the same wire ID.
struct xr_plane_request {
    const Xm2vTextureDesc *desc;
    uint64_t pitch;
    struct xh *texture;
    struct xr_plane_time *timing;
};
static Xm2vBuffer *xr_make_shared(Xm2vDevice *dev, struct xh *b, const void *bytes, struct xr_plane_request *plane) {
#if defined(XR_RING) && defined(XR_XNU_MAP)
    if (plane && plane->timing) plane->timing->mapping = xr_clock_us();
#else
    (void)plane;
#endif
#ifdef XR_XNU_MAP
    if (!b->view.token && !xr_view_map(xr_guest_connection(), b->len, &b->view)) {
        xr_free(b); xr_unlock(); return NULL;
    }
#ifdef XR_RING
    if (plane) {
        if (plane->timing) plane->timing->mapped = xr_clock_us();
        struct xh *t = plane->texture = xr_new(K_Xm2vTexture, b);
        t->fmt = plane->desc->pixel_format;
        t->buf = b;
        xr_retain(b); // identical to the generated plane constructor
    }
#endif
    uint64_t req = xr_req();
#else
    uint64_t req = xr_request(true);
#endif
    uint8_t *m = xr_begin(OP_BUFFER_SHARED, req);
    m = xr_u64(m, b->id); m = xr_u64(m, XID(dev));
    m = xr_u64(m, b->len); m = xr_u64(m, b->opts);
#ifdef XR_XNU_MAP
    m = xr_u64(m, b->view.token);
#ifdef XR_RING
    if (plane) {
        m = xr_u64(m, plane->texture->id);
        m = xr_u64(m, plane->pitch);
        m = xr_bytes(m, plane->desc, sizeof *plane->desc);
    }
#endif
    xr_end(m);
    uint64_t length, ack = 0;
    uint8_t *answer = xr_collect(req, &length, NULL, plane ? plane->timing : NULL);
    if (answer && length == sizeof ack) memcpy(&ack, answer, sizeof ack);
    if (answer && (length != sizeof ack || (ack && ack != b->view.token))) {
        errno = EPROTO;
        xr_die("shared grant");
    }
    free(answer);
    if (ack != b->view.token) {
        xr_lock();
        if (plane) xr_free(plane->texture); // unpublished: undo the retain only
        xr_free(b); xr_unlock();
        return NULL;
    }
    b->mem = b->view.base;
#else
    xr_end(m);
    int backing = -1;
    free(xr_collect(req, NULL, &backing, NULL)); // drops xr_mu
    if (backing < 0) {
        xr_lock(); xr_free(b); xr_unlock();
        return NULL;
    }
    void *mem = xr_map_descriptor(backing, b->len);
    close(backing);
    if (mem == MAP_FAILED) {
        xr_lock(); xr_drop_buffer(b); xr_unlock();
        return NULL;
    }
    b->mem = mem;
#endif
    b->shared = true;
    __atomic_fetch_add(&xr_shared_grants, 1, __ATOMIC_RELAXED);
    if (bytes) memcpy(b->mem, bytes, b->len);
    return (Xm2vBuffer *)b;
}

static Xm2vBuffer *xr_new_shared(Xm2vDevice *dev, struct xh *b, const void *bytes) {
    return xr_make_shared(dev, b, bytes, NULL);
}

#if defined(XR_RING) && defined(XR_XNU_MAP)
// A local BGRA mirror always needs the same shared buffer and a plane
// at offset zero. Keep the v4 two-request sequence only for an older host.
Xm2vTexture *xr_new_shared_plane(Xm2vDevice *dev, uint64_t length, const Xm2vTextureDesc *desc,
                                 uint64_t pitch, Xm2vBuffer **out) {
    if (!out) return NULL;
    *out = NULL;
    if (!dev || !desc || !pitch || !xr_map_eligible(length, 0)) return NULL;
    struct xr_plane_time timing = { .entered = xr_clock_us() };
    xr_lock();
    struct xr_ring *r = command_view.base;
    if (xr_dead || !xr_ring_valid(r, command_view.token)) { xr_unlock(); return NULL; }
    if (!xr_ring_supports(r, XR_CAP_SHARED_PLANE)) {
        xr_unlock();
        Xm2vBuffer *mapped = xm2v_buffer_new(dev, length, 0, NULL);
        if (!mapped) return NULL;
        Xm2vTexture *texture = xm2v_buffer_new_iosurface_plane(mapped, desc, 0, pitch, false);
        if (!texture) { xm2v_buffer_release(mapped); return NULL; }
        *out = mapped;
        return texture;
    }
    struct xr_plane_request p = { .desc = desc, .pitch = pitch };
    if (r->facts.trace) {
        timing.locked = xr_clock_us();
        p.timing = &timing;
    }
    struct xh *b = xr_new(K_Xm2vBuffer, NULL);
    b->len = length;
    *out = xr_make_shared(dev, b, NULL, &p);
    return *out ? (Xm2vTexture *)p.texture : NULL;
}
#include "xr-window-client.h"
#endif

static Xm2vBuffer *xr_buffer_new(Xm2vDevice *dev, uint64_t length, uint64_t opts, const void *bytes, uint64_t aligned) {
    if (!dev || !length || length > (4ull << 30)) return 0;
    xr_lock();
    struct xh *b = xr_new(K_Xm2vBuffer, 0);
    b->len = length; b->opts = opts;
#ifdef XR_RING
    const char *mode = "1"; // the standalone probes require mapped, ordinary buffers
#else
    const char *mode = getenv("YUDI_M2V_SHARED");
#endif
#ifdef XR_XNU_MAP
    bool eligible = xr_map_eligible(length, opts);
#else
    bool eligible = xr_shareable(length, opts);
#endif
    if (!aligned && eligible && mode && !strcmp(mode, "1"))
        return xr_new_shared(dev, b, bytes);
    if (length >= 16384) { b->mem = mmap(0, (length + 16383) & ~16383ull, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0); b->mapped = true; if (b->mem == MAP_FAILED) b->mem = 0; }
    else b->mem = calloc(1, (length + 63) & ~63ull);
    if (!b->mem) { xr_free(b); xr_unlock(); return 0; }
    b->hash = malloc(xr_pages(length) * 8);
    if (!b->hash) { xr_free(b); xr_unlock(); return 0; }
    uint8_t *m = xr_begin(OP_xm2v_buffer_new, 0);
    m = xr_u64(m, b->id); m = xr_u64(m, XID(dev)); m = xr_u64(m, length); m = xr_u64(m, opts); m = xr_u64(m, aligned); m = xr_u64(m, bytes != 0);
    if (bytes) {
        memcpy(b->mem, bytes, length); xr_hash_all(b);
        xr_end_raw(m, b->mem, length); xm2v_remote_buffer_bytes += length;
    } else {
        uint64_t z = 0, zl = 0;	// the server's copy starts as zeroes too
        static uint8_t zero[XR_PAGE];
        for (uint64_t i = 0, n = xr_pages(length); i < n; i++) { uint64_t l = xr_page_len(b, i); if (l != zl) { z = xr_hash(zero, l); zl = l; } b->hash[i] = z; }
        xr_end(m);
    }
    xr_unlock();
    return (Xm2vBuffer *)b;
}
Xm2vBuffer *xm2v_buffer_new(Xm2vDevice *dev, uint64_t length, uint64_t opts, const void *bytes) { return xr_buffer_new(dev, length, opts, bytes, 0); }
Xm2vBuffer *xm2v_buffer_new_page_aligned(Xm2vDevice *dev, uint64_t length, uint64_t opts, const void *bytes) { return xr_buffer_new(dev, length, opts, bytes, 1); }
// The caller's memory cannot be the GPU's here: no such buffer, and the caller copies (or maps this one's contents over its own).
Xm2vBuffer *xm2v_buffer_new_no_copy(Xm2vDevice *dev, void *ptr, uint64_t length, uint64_t opts) { (void)dev; (void)ptr; (void)length; (void)opts; return 0; }
Xm2vBuffer *xm2v_buffer_new_no_copy_dealloc(Xm2vDevice *dev, void *ptr, uint64_t length, uint64_t opts, Xm2vDeallocatorFn fn, void *ctx) {
    (void)dev; (void)ptr; (void)length; (void)opts; (void)fn; (void)ctx; return 0;
}
// A recorded command may still need to publish dirty pages after its caller
// releases the buffer. Keep both the mapping and its wire ID until the last
// owner drops it, under xr_mu, after the preceding message has been closed.
static void xr_drop_buffer(struct xh *b) {
    if (!b || --b->owners) return;
    uint8_t *m = xr_begin(OP_xm2v_buffer_release, 0);
    m = xr_u64(m, b->id);
#if defined(XR_XNU_MAP) && defined(XR_RING)
    if (b->window) {
        m = xr_u64(m, XR_WINDOW_RELEASE);
        xr_window_retire(b);
    }
#endif
    xr_end(m);
#if defined(XR_XNU_MAP) && defined(XR_RING)
    // A retiring window must not sit behind the next application draw.
    if (b->window) xr_flush();
#endif
    xr_free(b);
}
void xm2v_buffer_release(Xm2vBuffer *buf) {
    xr_lock();
    xr_drop_buffer((struct xh *)buf);
    xr_unlock();
}
void *xm2v_buffer_contents(const Xm2vBuffer *buf) { return buf ? ((const struct xh *)buf)->mem : 0; }
uint64_t xm2v_buffer_length(const Xm2vBuffer *buf) { return buf ? ((const struct xh *)buf)->len : 0; }
void xm2v_buffer_did_modify_range(const Xm2vBuffer *buf, uint64_t location, uint64_t length) { (void)buf; (void)location; (void)length; }	// found at commit
static uint64_t xr_cached_u64(struct xh *h, int which, uint32_t op) {
    if (!h) return 0;
    xr_lock();
    if (h->have[which]) { uint64_t v = h->cached[which]; xr_unlock(); return v; }
    uint8_t *m = xr_begin(op, xr_req()); uint64_t req = xr_cur_req; m = xr_u64(m, h->id); xr_end(m);
    uint64_t v = xr_wait_u64(req);
    xr_lock(); if (xr_tab[XID(h)] == h) { h->cached[which] = v; h->have[which] = true; } xr_unlock();
    return v;
}
uint64_t xm2v_buffer_gpu_address(const Xm2vBuffer *buf) { return xr_cached_u64((struct xh *)buf, 0, OP_xm2v_buffer_gpu_address); }
uint64_t xm2v_texture_gpu_resource_id(const Xm2vTexture *tex) { return xr_cached_u64((struct xh *)tex, 1, OP_xm2v_texture_gpu_resource_id); }
uint64_t xm2v_sampler_gpu_resource_id(const Xm2vSampler *s) { return xr_cached_u64((struct xh *)s, 1, OP_xm2v_sampler_gpu_resource_id); }

/* ---- device ---- */

static char xr_err[1024];
const char *xm2v_last_error(void) {
    if (!xr_connected() || xr_dead) return xr_err[0] ? xr_err : "no renderer";
    xr_lock();
    uint8_t *m = xr_begin(OP_xm2v_last_error, xr_req()); uint64_t req = xr_cur_req; xr_end(m);
    uint64_t len; uint8_t *d = xr_wait(req, &len);
    if (len >= sizeof xr_err) len = sizeof xr_err - 1;
    if (d) memcpy(xr_err, d, len);
    xr_err[d ? len : 0] = 0; free(d);
    return xr_err;
}
#ifdef XR_RING
// Only startup failure (no flusher) may call this under xr_mu.
static void xr_close_ring(bool locked) {
    xr_dead = true;
    xr_disconnect();
    pthread_mutex_lock(&rp_mu);
    pthread_cond_signal(&xr_pending);
    pthread_mutex_unlock(&rp_mu);
    if (has_reader) pthread_join(reader_thread, NULL);
    if (has_flusher) pthread_join(flusher_thread, NULL);
    has_reader = has_flusher = false;
    // A writer that began before xr_dead may still be encoding into the map.
    if (!locked) xr_lock();
    xr_outn = xr_batch.staged = xr_batch.direct = xr_batch.vertex_end = 0;
    xr_guest_close(&command_view);
    if (!locked) xr_unlock();
}
static bool xr_connect(void) {
    if (xr_dead || !xr_guest_open(&command_view) ||
        !xr_ring_valid(command_view.base, command_view.token)) {
        snprintf(xr_err, sizeof xr_err, "XnuDrm command mapping unavailable");
        xr_guest_close(&command_view);
        return false;
    }
    xr_cap_count = 0;
    xr_out = malloc(XR_OUT);
    if (xr_out && !pthread_create(&reader_thread, NULL, xr_reader, NULL)) {
        has_reader = true;
        if (!pthread_create(&flusher_thread, NULL, xr_flusher, NULL)) {
            has_flusher = true;
            return true;
        }
    }
    xr_close_ring(true); // flusher never started
    return false;
}
#else
static bool xr_start_threads(void) {
    xr_out = malloc(XR_OUT);
    pthread_t t;
    if (!xr_out || pthread_create(&t, NULL, xr_flusher, NULL)) return false;
    pthread_detach(t);
    if (pthread_create(&t, NULL, xr_reader, NULL)) return false;
    pthread_detach(t);
    return true;
}
static bool xr_connect(void) {
    xr_fd = xr_local_fd();
    if (xr_fd < 0) {
        snprintf(xr_err, sizeof xr_err, "missing or invalid XM2V_LOCAL_FD");
        return false;
    }
    if (!xr_start_threads()) {
        xr_disconnect();
        xr_die("start transport workers");
        return false;
    }
    return true;
}
#endif
Xm2vDevice *xm2v_device_open_direct(const char *loader, uintptr_t pfn, const char *icd, const char *cache) {
    (void)loader; (void)pfn; (void)icd; (void)cache;
    xr_lock();
    if (xr_connected() || !xr_connect()) { if (xr_connected()) snprintf(xr_err, sizeof xr_err, "one device a process"); xr_unlock(); return 0; }
    struct xh *d = xr_new(K_Xm2vDevice, 0);
    uint8_t *m = xr_begin(OP_xm2v_device_open, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, d->id); m = xr_u64(m, XR_VERSION); xr_end(m);
    uint64_t opened = xr_wait_u64(req);
#ifdef XR_RING
    xr_push_capable = opened == XR_NOTIFY_OPEN;
#endif
    if (!opened) {
#ifdef XR_RING
        xr_close_ring(false);
#endif
        snprintf(xr_err, sizeof xr_err, "the renderer could not open its device");
        return 0;
    }
    return (Xm2vDevice *)d;
}
Xm2vDevice *xm2v_device_open(const char *loader, const char *icd, const char *cache) { return xm2v_device_open_direct(loader, 0, icd, cache); }
void xm2v_device_release(Xm2vDevice *dev) {
    if (!dev) return;
    xr_lock();
    // One device per offline process. Drain only deferred releases at teardown.
    // A stalled peer never authorizes reuse of an in-flight ID.
    struct timespec until;
    clock_gettime(CLOCK_REALTIME, &until);
    until.tv_sec += 5;
    while (xr_retiring && !xr_dead) {
        if (pthread_cond_timedwait(&xr_drained, &xr_mu, &until)) break;
    }
#ifdef XR_RING
    // Acknowledge every preceding release before closing the shared queues.
    if (!xr_dead && !xr_retiring) {
        uint64_t req = xr_req();
        xr_end(xr_begin(XR_DRAIN, req));
        uint64_t confirmed = xr_wait_u64(req);
        xr_lock();
        if (confirmed != command_view.token) xr_die("unconfirmed drain");
    }
#endif
    xr_flush();
    if (getenv("YUDI_M2V_TRACE"))
        fprintf(stderr, "wire grants=%lu hashed=%lu uploaded=%lu returned=%lu pending=%u dead=%d deferred=%u\n",
                __atomic_load_n(&xr_shared_grants, __ATOMIC_RELAXED), xm2v_remote_hashed,
                xm2v_remote_buffer_bytes, xr_page_bytes_in, xr_retiring, (int)xr_dead, xr_deferred);
    xr_unlock();
#ifdef XR_RING
    xr_close_ring(false);
#endif
}
// An answer that is a string, as the functions with (out, size) give it.
static size_t xr_string(uint8_t *d, uint64_t len, char *out, size_t size) {
    if (!d) return 0;
    if (out && size) { size_t n = len < size - 1 ? len : size - 1; memcpy(out, d, n); out[n] = 0; }
    free(d); return len;
}
static size_t xr_ask_string(uint32_t op, uint64_t a, uint64_t b, char *out, size_t size) {
    xr_lock();
    uint8_t *m = xr_begin(op, xr_req()); uint64_t req = xr_cur_req; m = xr_u64(m, a); m = xr_u64(m, b); xr_end(m);
    uint64_t len; uint8_t *d = xr_wait(req, &len);
    return xr_string(d, len, out, size);
}
size_t xm2v_device_name(const Xm2vDevice *dev, char *out, size_t size) {
#ifdef XR_RING
    xr_lock();
    struct xr_facts *f = xr_device_facts(dev);
    if (f && f->name_len && f->name_len < sizeof f->name) {
        size_t len = f->name_len;
        if (out && size) { size_t n = len < size ? len : size - 1; memcpy(out, f->name, n); out[n] = 0; }
        xr_hit(f, OP_xm2v_device_name); xr_unlock(); return len;
    }
    xr_unlock();
#endif
    return xr_ask_string(OP_xm2v_device_name, XID(dev), 0, out, size);
}
size_t xm2v_library_function_name_at(const Xm2vLibrary *lib, size_t i, char *out, size_t size) { return xr_ask_string(OP_xm2v_library_function_name_at, XID(lib), i, out, size); }
size_t xm2v_library_extern_function_name_at(const Xm2vLibrary *lib, size_t i, char *out, size_t size) { return xr_ask_string(OP_xm2v_library_extern_function_name_at, XID(lib), i, out, size); }
bool xm2v_device_max_threads_per_threadgroup(const Xm2vDevice *dev, uint64_t out[3]) {
    xr_lock();
#ifdef XR_RING
    struct xr_facts *f = xr_device_facts(dev);
    if (f && f->has_threads && out) {
        memcpy(out, f->threads, sizeof f->threads);
        xr_hit(f, OP_xm2v_device_max_threads_per_threadgroup); xr_unlock(); return true;
    }
#endif
    uint8_t *m = xr_begin(OP_xm2v_device_max_threads_per_threadgroup, xr_req()); uint64_t req = xr_cur_req; m = xr_u64(m, XID(dev)); xr_end(m);
    uint64_t len; uint8_t *d = xr_wait(req, &len); bool ok = d && len >= 32 && d[0];
    if (ok) memcpy(out, d + 8, 24);
    free(d); return ok;
}
bool xm2v_pixel_format_is_ycbcr(uint64_t pf) {
    static uint8_t known[1024];	// 0 not asked, 1 no, 2 yes
    if (pf < 1024 && known[pf]) return known[pf] == 2;
    if (!xr_connected()) return false;
    xr_lock();
    uint8_t *m = xr_begin(OP_xm2v_pixel_format_is_ycbcr, xr_req()); uint64_t req = xr_cur_req; m = xr_u64(m, pf); xr_end(m);
    bool r = xr_wait_u64(req) != 0;
    if (pf < 1024 && !xr_dead) known[pf] = r ? 2 : 1;
    return r;
}

/* ---- textures ---- */

// A pixel format's block: its width and height in pixels and its bytes (MTLPixelFormat's numbers). Not the PVRTC ones
// (no rows: bytes_per_row is 0) nor depth with stencil, which are not read or written as one.
static bool xr_fmt_block(uint64_t fmt, unsigned *bw, unsigned *bh, unsigned *bytes) {
    switch (fmt) {
    case 1: case 10: case 11: case 12: case 13: case 14: case 253: *bw = 1; *bh = 1; *bytes = 1; return true;
    case 20: case 22: case 23: case 24: case 25: case 30: case 31: case 32: case 33: case 34: case 40: case 41:
    case 42: case 43: case 250: *bw = 1; *bh = 1; *bytes = 2; return true;
    case 45: case 46: case 47: case 48: *bw = 1; *bh = 1; *bytes = 3; return true;
    case 53: case 54: case 55: case 60: case 62: case 63: case 64: case 65: case 70: case 71: case 72: case 73:
    case 74: case 80: case 81: case 90: case 91: case 92: case 93: case 94: case 252: case 554: case 555:
        *bw = 1; *bh = 1; *bytes = 4; return true;
    case 95: case 96: case 97: case 98: case 99: *bw = 1; *bh = 1; *bytes = 6; return true;
    case 103: case 104: case 105: case 110: case 112: case 113: case 114: case 115: case 552: case 553:
        *bw = 1; *bh = 1; *bytes = 8; return true;
    case 120: case 121: case 122: *bw = 1; *bh = 1; *bytes = 12; return true;
    case 123: case 124: case 125: *bw = 1; *bh = 1; *bytes = 16; return true;
    case 130: case 131: case 140: case 141: case 170: case 172: case 180: case 181: case 182: case 183:
        *bw = 4; *bh = 4; *bytes = 8; return true;
    case 132: case 133: case 134: case 135: case 142: case 143: case 150: case 151: case 152: case 153: case 174:
    case 176: case 178: case 179: case 186: case 204: case 222: *bw = 4; *bh = 4; *bytes = 16; return true;
    case 187: case 205: case 223: *bw = 5; *bh = 4; *bytes = 16; return true;
    case 188: case 206: case 224: *bw = 5; *bh = 5; *bytes = 16; return true;
    case 189: case 207: case 225: *bw = 6; *bh = 5; *bytes = 16; return true;
    case 190: case 208: case 226: *bw = 6; *bh = 6; *bytes = 16; return true;
    case 192: case 210: case 228: *bw = 8; *bh = 5; *bytes = 16; return true;
    case 193: case 211: case 229: *bw = 8; *bh = 6; *bytes = 16; return true;
    case 194: case 212: case 230: *bw = 8; *bh = 8; *bytes = 16; return true;
    case 195: case 213: case 231: *bw = 10; *bh = 5; *bytes = 16; return true;
    case 196: case 214: case 232: *bw = 10; *bh = 6; *bytes = 16; return true;
    case 197: case 215: case 233: *bw = 10; *bh = 8; *bytes = 16; return true;
    case 198: case 216: case 234: *bw = 10; *bh = 10; *bytes = 16; return true;
    case 199: case 217: case 235: *bw = 12; *bh = 10; *bytes = 16; return true;
    case 200: case 218: case 236: *bw = 12; *bh = 12; *bytes = 16; return true;
    case 240: case 241: *bw = 2; *bh = 1; *bytes = 4; return true;
    }
    return false;
}
// Where a region's bytes lie in the caller's memory: its rows alone, for a format whose bytes are known (the caller has
// no more than up to the last row's end, and a compressed format's rows are rows of blocks). Otherwise as the bridge
// takes it: bytes_per_row * height.
static bool xr_tex_layout(const Xm2vTexture *tex, struct xr_lay *L, uint64_t bpr, uint64_t bpi, uint64_t w, uint64_t h, uint64_t d) {
    unsigned bw, bh, bytes;
    if (w && w <= (1u << 20) && h <= (1u << 20) && xr_fmt_block(((const struct xh *)tex)->fmt, &bw, &bh, &bytes) &&
        xr_layout(L, bpr, bpi, h, d, (w + bw - 1) / bw * bytes, ((h ? h : 1) + bh - 1) / bh)) return true;
    return xr_layout(L, bpr, bpi, h, d, 0, 0);
}
bool xm2v_texture_replace_region(const Xm2vTexture *tex, uint64_t x, uint64_t y, uint64_t z, uint64_t w, uint64_t h, uint64_t d,
                                 uint64_t mip, uint64_t slice, const void *bytes, uint64_t bpr, uint64_t bpi) {
    struct xr_lay L;
    if (!tex || !bytes || !xr_tex_layout(tex, &L, bpr, bpi, w, h, d)) return false;
    uint8_t *packed = 0;
    if (!xr_lay_dense(&L)) { packed = malloc(L.packed + 8); if (!packed) return false; xr_lay_pack(&L, packed, bytes); }
    xr_lock();
    uint8_t *m = xr_begin(OP_xm2v_texture_replace_region, 0);
    uint64_t a[13] = { XID(tex), x, y, z, w, h, d, mip, slice, bpr, bpi, L.rowlen, L.rows };
    m = xr_bytes(m, a, sizeof a);
    xr_end_raw(m, packed ? packed : bytes, L.packed);
    xr_unlock();
    free(packed);
    return true;
}
// A read-back of a page or more says what the destination holds now (a fingerprint for each XR_PAGE of it), and only the
// pages that differ come back: a frame read into the surface it was read into before is mostly what is already there.
// Only the region's rows are the texture's: what lies between them and after them in the caller's memory stays.
bool xm2v_texture_get_bytes(const Xm2vTexture *tex, void *out, uint64_t bpr, uint64_t bpi, uint64_t x, uint64_t y, uint64_t z,
                            uint64_t w, uint64_t h, uint64_t d, uint64_t mip, uint64_t slice) {
    struct xr_lay L;
    if (!tex || !out || !xr_tex_layout(tex, &L, bpr, bpi, w, h, d)) return false;
    bool dense = xr_lay_dense(&L);
    uint64_t n = L.packed, a[13] = { XID(tex), bpr, bpi, x, y, z, w, h, d, mip, slice, L.rowlen, L.rows };
    // To compare: while the file /var/tmp/xm2v-read-whole exists, every read-back comes whole.
    static unsigned calls; static bool whole;
    if (!(calls++ & 63)) whole = access("/var/tmp/xm2v-read-whole", F_OK) == 0;
    if (whole || n < 16 * XR_PAGE) {
        xr_lock();
        uint8_t *m = xr_begin(OP_xm2v_texture_get_bytes, xr_req()); uint64_t req = xr_cur_req;
        m = xr_bytes(m, a, sizeof a); xr_end(m);
        uint64_t len; uint8_t *p = xr_wait(req, &len);
        bool ok = p && len == 8 + n && p[0];
        if (ok) { if (dense) memcpy(out, p + 8, n); else xr_lay_unpack(&L, out, p + 8); }
        free(p); return ok;
    }
    uint8_t *packed = dense ? out : malloc(n + 8);	// what the rows hold now
    uint64_t pages = (n + XR_PAGE - 1) / XR_PAGE, *have = malloc(pages * 8);
    if (!packed || !have) { if (!dense) free(packed); free(have); return false; }
    if (!dense) xr_lay_pack(&L, packed, out);
    for (uint64_t i = 0; i < pages; i++) have[i] = xr_hash(packed + i * XR_PAGE, n - i * XR_PAGE < XR_PAGE ? n - i * XR_PAGE : XR_PAGE);
    if (!dense) free(packed);
    xr_lock();
    uint8_t *m = xr_begin(OP_GET_BYTES_CHANGED, xr_req()); uint64_t req = xr_cur_req;
    m = xr_bytes(m, a, sizeof a); xr_end_raw(m, have, pages * 8);
    free(have);
    uint64_t len; uint8_t *p = xr_wait(req, &len);
    bool ok = p && len >= 8 && p[0];
    for (uint8_t *q = p + 8, *end = p + len; ok && q + 16 <= end; ) {	// (offset, length, bytes) until the end
        uint64_t off, l; memcpy(&off, q, 8); memcpy(&l, q + 8, 8); q += 16;
        if (off > n || l > n - off || l > (uint64_t)(end - q)) { ok = false; break; }
        if (dense) memcpy((uint8_t *)out + off, q, l); else xr_lay_put(&L, out, off, q, l);
        q += (l + 7) & ~7ull;
    }
    free(p); return ok;
}

/* ---- libraries, functions, pipelines ---- */

static Xm2vLibrary *xr_sync_new(struct xh *nh, uint64_t req) {	// with the stream held; lets go of it
    if (xr_wait_u64(req)) return (Xm2vLibrary *)nh;
    xr_lock(); xr_free(nh); xr_unlock(); return 0;
}
Xm2vLibrary *xm2v_library_new_with_data(Xm2vDevice *dev, const void *bytes, size_t len) {
    xr_lock();
    struct xh *nh = xr_new(K_Xm2vLibrary, 0);
    uint8_t *m = xr_begin(OP_xm2v_library_new_with_data, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, nh->id); m = xr_u64(m, XID(dev)); xr_end_raw(m, bytes, len);
    return xr_sync_new(nh, req);
}
static Xm2vFunction *xr_function_special(uint64_t variant, Xm2vLibrary *lib, const char *name, const char *special,
                                         const Xm2vConstant *c, uint32_t count, uint64_t options) {
    xr_lock();
    struct xh *nh = xr_new(K_Xm2vFunction, 0);
    xr_flush();	// room for the constants
    uint8_t *m = xr_begin(OP_xm2v_library_new_function_with_descriptor, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, nh->id); m = xr_u64(m, XID(lib)); m = xr_u64(m, variant); m = xr_u64(m, options); m = xr_u64(m, count);
    m = xr_str(m, name); m = xr_str(m, special);
    for (uint32_t i = 0; i < count; i++) {
        m = xr_u64(m, c[i].data_type); m = xr_u64(m, c[i].index); m = xr_str(m, c[i].name);
        m = xr_u64(m, c[i].length); m = xr_bytes(m, c[i].bytes, c[i].length);
    }
    xr_end(m);
    return (Xm2vFunction *)xr_sync_new(nh, req);
}
Xm2vFunction *xm2v_library_new_function_specialized(Xm2vLibrary *lib, const char *name, const Xm2vConstant *c, uint32_t n) { return xr_function_special(0, lib, name, 0, c, n, 0); }
Xm2vFunction *xm2v_library_new_function_specialized_zero_rest(Xm2vLibrary *lib, const char *name, const Xm2vConstant *c, uint32_t n) { return xr_function_special(1, lib, name, 0, c, n, 0); }
Xm2vFunction *xm2v_library_new_function_with_descriptor(Xm2vLibrary *lib, const char *name, const char *special, const Xm2vConstant *c, uint32_t n, uint64_t options) {
    return xr_function_special(2, lib, name, special, c, n, options);
}
static uint8_t *xr_ids(uint8_t *m, Xm2vFunction *const *f, uint32_t n) { m = xr_u64(m, f ? n : 0); for (uint32_t i = 0; f && i < n; i++) m = xr_u64(m, XID(f[i])); return m; }
Xm2vComputePipeline *xm2v_compute_pipeline_new_with_linked(Xm2vDevice *dev, Xm2vFunction *fn, Xm2vFunction *const *linked, uint32_t nl,
                                                           Xm2vFunction *const *priv, uint32_t np) {
    xr_lock();
    struct xh *nh = xr_new(K_Xm2vComputePipeline, 0);
    xr_flush();
    uint8_t *m = xr_begin(OP_xm2v_compute_pipeline_new_with_linked, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, nh->id); m = xr_u64(m, XID(dev)); m = xr_u64(m, XID(fn)); m = xr_ids(m, linked, nl); m = xr_ids(m, priv, np); xr_end(m);
    return (Xm2vComputePipeline *)xr_sync_new(nh, req);
}
Xm2vRenderPipeline *xm2v_render_pipeline_new(Xm2vDevice *dev, const Xm2vRenderPipelineDesc *d) {
    xr_lock();
    struct xh *nh = xr_new(K_Xm2vRenderPipeline, 0);
    xr_flush();
    uint8_t *m = xr_begin(OP_xm2v_render_pipeline_new, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, nh->id); m = xr_u64(m, XID(dev)); m = xr_bytes(m, d, sizeof *d);
    m = xr_u64(m, XID(d->vertex_function)); m = xr_u64(m, XID(d->fragment_function));
    m = xr_ids(m, d->vertex_linked_functions, d->vertex_linked_function_count);
    m = xr_ids(m, d->vertex_private_linked_functions, d->vertex_private_linked_function_count);
    m = xr_ids(m, d->fragment_linked_functions, d->fragment_linked_function_count);
    m = xr_ids(m, d->fragment_private_linked_functions, d->fragment_private_linked_function_count);
    uint32_t na = d->vertex_attributes ? d->vertex_attribute_count : 0, nl = d->vertex_layouts ? d->vertex_layout_count : 0;
    m = xr_u64(m, na); if (na) m = xr_bytes(m, d->vertex_attributes, na * sizeof *d->vertex_attributes);
    m = xr_u64(m, nl); if (nl) m = xr_bytes(m, d->vertex_layouts, nl * sizeof *d->vertex_layouts);
    xr_end(m);
    return (Xm2vRenderPipeline *)xr_sync_new(nh, req);
}

/* ---- argument encoders: the server writes the buffer; what it wrote comes back with the answer ---- */

static bool xr_arg_set(uint32_t op, const Xm2vArgumentEncoder *enc, uint64_t a, uint64_t b, uint64_t c) {
    struct xh *e = (struct xh *)enc;
    if (!e) return false;
    xr_lock();
    uint8_t *m = xr_begin(op, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, e->id); m = xr_u64(m, a); m = xr_u64(m, b); m = xr_u64(m, c); xr_end(m);
    uint64_t len; uint8_t *d = xr_wait(req, &len);
    bool ok = d && len >= 8 && d[0];
    xr_lock();
    if (ok && xr_tab[XID(e)] == e && e->buf) xr_take_ranges(d + 8, d + len, e->buf);
    xr_unlock();
    free(d); return ok;
}
bool xm2v_argument_encoder_set_argument_buffer(Xm2vArgumentEncoder *enc, Xm2vBuffer *buf, uint64_t offset) {
    if (!enc) return false;
    xr_lock();
    xr_retain((struct xh *)buf);
    xr_drop_buffer(((struct xh *)enc)->buf);
    ((struct xh *)enc)->buf = (struct xh *)buf;
    xr_unlock();
    return xr_arg_set(OP_xm2v_argument_encoder_set_argument_buffer, enc, XID(buf), offset, 0);
}
bool xm2v_argument_encoder_set_argument_buffer_array_element(Xm2vArgumentEncoder *enc, Xm2vBuffer *buf, uint64_t start, uint64_t element) {
    if (!enc) return false;
    xr_lock();
    xr_retain((struct xh *)buf);
    xr_drop_buffer(((struct xh *)enc)->buf);
    ((struct xh *)enc)->buf = (struct xh *)buf;
    xr_unlock();
    return xr_arg_set(OP_xm2v_argument_encoder_set_argument_buffer_array_element, enc, XID(buf), start, element);
}
bool xm2v_argument_encoder_set_buffer(const Xm2vArgumentEncoder *enc, Xm2vBuffer *buf, uint64_t offset, uint32_t index) { return xr_arg_set(OP_xm2v_argument_encoder_set_buffer, enc, XID(buf), offset, index); }
bool xm2v_argument_encoder_set_texture(const Xm2vArgumentEncoder *enc, Xm2vTexture *t, uint32_t index) { return xr_arg_set(OP_xm2v_argument_encoder_set_texture, enc, XID(t), index, 0); }
bool xm2v_argument_encoder_set_sampler(const Xm2vArgumentEncoder *enc, Xm2vSampler *s, uint32_t index) { return xr_arg_set(OP_xm2v_argument_encoder_set_sampler, enc, XID(s), index, 0); }
bool xm2v_argument_encoder_set_compute_pipeline(const Xm2vArgumentEncoder *enc, Xm2vComputePipeline *p, uint32_t index) { return xr_arg_set(OP_xm2v_argument_encoder_set_compute_pipeline, enc, XID(p), index, 0); }
bool xm2v_argument_encoder_set_render_pipeline(const Xm2vArgumentEncoder *enc, Xm2vRenderPipeline *p, uint32_t index) { return xr_arg_set(OP_xm2v_argument_encoder_set_render_pipeline, enc, XID(p), index, 0); }
void *xm2v_argument_encoder_constant_data(const Xm2vArgumentEncoder *enc, uint32_t index) {
    struct xh *e = (struct xh *)enc;
    if (!e || !e->buf) return 0;
    xr_lock();
    uint8_t *m = xr_begin(OP_xm2v_argument_encoder_constant_data, xr_req()); uint64_t req = xr_cur_req; m = xr_u64(m, e->id); m = xr_u64(m, index); xr_end(m);
    uint64_t off = xr_wait_u64(req) - 1;	// 0: none
    return off < e->buf->len ? e->buf->mem + off : 0;
}

/* ---- command buffers ---- */

Xm2vCommandBuffer *xm2v_command_buffer_new(Xm2vQueue *q) {
    xr_lock();
    struct xh *cb = xr_new(K_Xm2vCommandBuffer, 0);
    uint8_t *m = xr_begin(OP_xm2v_command_buffer_new, 0); m = xr_u64(m, cb->id); m = xr_u64(m, XID(q)); xr_end(m);
    xr_unlock();
    return (Xm2vCommandBuffer *)cb;
}
static void xr_release_command(struct xh *cb) {
    uint8_t *m = xr_begin(OP_xm2v_command_buffer_release, 0);
    m = xr_u64(m, cb->id);
    xr_end(m);
    xr_free(cb);
}

static void xr_finish_retire(uint64_t id, uint64_t serial, const uint8_t *d, uint64_t len) {
    uint64_t result[2] = {0};
    if (len == sizeof result) memcpy(result, d, sizeof result);
    xr_lock();
    struct xh *cb = id < xr_ntab ? xr_tab[id] : NULL;
    if (!cb || cb->serial != serial || cb->kind != K_Xm2vCommandBuffer || result[0] != 4 || result[1]) {
        // Completion is not established. Discard the connection, never recycle
        // this ID or issue a second submission.
        xr_disconnect();
        xr_die("unconfirmed retirement");
    } else {
        xr_release_command(cb);
        --xr_retiring;
        pthread_cond_broadcast(&xr_drained);
    }
    xr_unlock();
}

void xm2v_command_buffer_release(Xm2vCommandBuffer *c) {
    struct xh *cb = (struct xh *)c;
    if (!cb) return;
    xr_lock();
    if (--cb->owners) { xr_unlock(); return; }
    if (cb->uses_shared && cb->committed && !cb->retired && !xr_dead) {
        // The caller is done, but M2V may still be using the backing. Reuse
        // the existing wait worker and reader. Do not block the caller: a
        // different command may still need to signal this one.
        uint64_t req = xr_req();
        pthread_mutex_lock(&rp_mu);
        struct waiter *w = rp_waiters;
        w->status_of = cb->id;
        w->status_serial = cb->serial;
        w->retire = true;
        xr_nwait--;
        pthread_mutex_unlock(&rp_mu);
        ++xr_retiring;
        ++xr_deferred;
        uint8_t *m = xr_begin(OP_xm2v_command_buffer_wait_until_completed, req);
        m = xr_u64(m, cb->id);
        m = xr_u64(m, 0); // wait until terminal
        m = xr_u64(m, 0); // no readback for a discarded command
        xr_end(m);
        xr_flush();
    } else {
        xr_release_command(cb);
    }
    xr_unlock();
}
static void xr_prepare_buffers(struct xh *cb) {
    for (uint32_t i = 0; i < cb->nref; i++) if (cb->ref[i]->kind == K_Xm2vBuffer) xr_sync_buffer(cb->ref[i]);
}
bool xm2v_command_buffer_commit(Xm2vCommandBuffer *c) {
    struct xh *cb = (struct xh *)c;
    if (!cb) return false;
    xr_lock();
    xr_prepare_buffers(cb);
    uint8_t *m = xr_begin(OP_xm2v_command_buffer_commit, 0); m = xr_u64(m, cb->id); xr_end(m);
    cb->committed = true;
    xr_flush();
    xr_unlock();
    return true;
}
// The answer to a wait or a status: status, the error's text, then the buffers the GPU changed. For the command buffer
// that was asked about: its id may be another's by now.
static void xr_took_status_id(uint64_t id, uint64_t serial, uint8_t *d, uint64_t len) {
    if (!d || len < 16) return;
    uint64_t status, el; memcpy(&status, d, 8); memcpy(&el, d + 8, 8);
    xr_lock();
    struct xh *cb = id < xr_ntab ? xr_tab[id] : 0;
    if (cb && cb->kind == K_Xm2vCommandBuffer && cb->serial == serial && el <= len - 16) {
        cb->asked = false;
        if (!cb->final) {
            cb->status = (uint32_t)status;
            if (status >= 4) cb->final = true;
            if (el) { free(cb->err); cb->err = malloc(el + 1); memcpy(cb->err, d + 16, el); cb->err[el] = 0; }
        }
        xr_take_ranges(d + 16 + ((el + 7) & ~7ull), d + len, 0);
    }
    xr_unlock();
}
// With the stream held: the renderer is gone, and a committed command buffer that was not known to be done never will be.
static void xr_lost(struct xh *cb) {
    if (!xr_dead || cb->final || !cb->committed) return;
    cb->final = true; cb->status = 5;
    if (!cb->err) cb->err = strdup("the renderer is gone");
}
// The buffers the command buffer's work may have written and the CPU can read: a count and their ids. Whichever answer
// says it is done brings their changed pages, so that the one who learns of it from a status has them as well.
static uint8_t *xr_written(uint8_t *m, const struct xh *cb) {
    uint8_t *count = m; uint64_t n = 0; m += 8;
    for (uint32_t i = 0; i < cb->nref && n < 4096; i++)
        if (cb->refw[i] && !cb->ref[i]->shared && cb->ref[i]->kind == K_Xm2vBuffer && xr_cpu_visible(cb->ref[i])) { m = xr_u64(m, cb->ref[i]->id); n++; }
    xr_u64(count, n);
    return m;
}
#ifdef XR_RING
// Called under xr_mu and rp_mu. Publish both slots before any part of the
// commit can be visible. Loss cleanup takes rp_mu before detaching slots.
static uint64_t xr_push_slot(struct waiter *w, const struct xh *cb, enum reply_kind push) {
    w->push = push;
    w->status_of = cb->id;
    w->status_serial = cb->serial;
    w->req = xr_next_req++;
    w->next = rp_waiters;
    rp_waiters = w;
    return w->req;
}

// Private Metal adapter. False means nothing was submitted and the caller
// still owns context. On success enqueue must only dispatch work. It receives
// zero or one Scheduled (3), then exactly one terminal (4 or 5) owning context.
bool xr_commit_notify(Xm2vCommandBuffer *c, bool scheduled,
                      void (*enqueue)(void *, uint32_t), void *context) {
    struct xh *cb = (struct xh *)c;
    if (!cb || !enqueue || !xr_push_capable) return false;
    struct waiter *terminal = calloc(1, sizeof *terminal);
    struct waiter *schedule = scheduled ? calloc(1, sizeof *schedule) : NULL;
    if (!terminal || (scheduled && !schedule)) { free(terminal); free(schedule); return false; }
    pthread_cond_init(&terminal->cv, NULL);
    if (schedule) pthread_cond_init(&schedule->cv, NULL);

    xr_lock();
    pthread_mutex_lock(&rp_mu);
    if (xr_dead || cb->committed) {
        pthread_mutex_unlock(&rp_mu);
        xr_unlock();
        pthread_cond_destroy(&terminal->cv);
        if (schedule) pthread_cond_destroy(&schedule->cv);
        free(terminal); free(schedule);
        return false;
    }
    uint64_t req = xr_push_slot(terminal, cb, XR_TERMINAL);
    uint64_t sched = schedule ? xr_push_slot(schedule, cb, XR_SCHEDULE) : 0;
    pthread_mutex_unlock(&rp_mu);
    xr_retain(cb); // pin IDs and all written buffers until the final delta
    ++xr_retiring;
    cb->enqueue = enqueue;
    cb->context = context;
    xr_prepare_buffers(cb);
    uint8_t *m = xr_begin(XR_COMMIT_NOTIFY, req);
    m = xr_u64(m, cb->id);
    m = xr_u64(m, sched);
    xr_end(xr_written(m, cb));
    cb->committed = true;
    xr_flush();
    xr_unlock();
    return true;
}

// Reject a truncated delta before changing any buffer or exposing Completed.
static bool xr_valid_terminal(struct xh *cb, const uint8_t *data, uint64_t len) {
    uint64_t header[2];
    if (len < sizeof header) return false;
    memcpy(header, data, sizeof header);
    if (header[0] == 5)
        return header[1] <= 249 && len == 16 + ((header[1] + 7) & ~7ull);
    if (header[0] != 4 || header[1]) return false;
    for (uint64_t pos = 16; pos < len;) {
        uint64_t range[3];
        if (len - pos < sizeof range) return false;
        memcpy(range, data + pos, sizeof range);
        pos += sizeof range;
        uint64_t id = range[0], off = range[1], n = range[2];
        struct xh *b = id < xr_ntab ? xr_tab[id] : NULL;
        if (!b || b->kind != K_Xm2vBuffer || !b->mem || b->shared || !b->hash ||
            !n || n > len - pos || off > b->len || n > b->len - off ||
            ((n + 7) & ~7ull) > len - pos) return false;
        uint32_t i = 0;
        while (i < cb->nref && cb->ref[i] != b) ++i;
        if (i == cb->nref || !cb->refw[i]) return false;
        pos += (n + 7) & ~7ull;
    }
    return true;
}

static void xr_accept_push(struct waiter *w) {
    xr_lock();
    struct xh *cb = w->status_of < xr_ntab ? xr_tab[w->status_of] : NULL;
    if (!cb || cb->serial != w->status_serial || cb->kind != K_Xm2vCommandBuffer || !cb->enqueue) {
        xr_unlock(); // stale notification cannot name a replacement
        return;
    }
    void (*enqueue)(void *, uint32_t) = cb->enqueue;
    void *context = cb->context;
    if (w->push == XR_SCHEDULE) {
        uint64_t ok = 0;
        if (w->len == sizeof ok) memcpy(&ok, w->data, sizeof ok);
        if (!xr_dead && (w->len != sizeof ok || ok > 1)) { errno = EPROTO; xr_die("schedule reply"); }
        bool scheduled = ok == 1 && !cb->final;
        if (scheduled) cb->status = 3;
        xr_unlock();
        if (scheduled) enqueue(context, 3);
        return;
    }
    bool confirmed = xr_valid_terminal(cb, w->data, w->len);
    if (!confirmed) {
        if (!xr_dead) { errno = EPROTO; xr_die("completion reply"); }
        xr_lost(cb);
    } else if (!cb->final) {
        // The subscription pin prevents either the command ID or the
        // readback buffer IDs from being recycled across this call.
        xr_unlock();
        xr_took_status_id(w->status_of, w->status_serial, w->data, w->len);
        xr_lock();
    }
    uint32_t status = cb->status;
    // A valid terminal is also the last use of the guest mapping on a
    // failed command. Never issue a second wait on a rejected submission.
    // The renderer retains its own DMA-BUF reference until its last use.
    cb->retired = confirmed;
    cb->enqueue = NULL;
    cb->context = NULL;
    xr_unlock();
    enqueue(context, status);
    xm2v_command_buffer_release((Xm2vCommandBuffer *)cb);
    xr_lock();
    --xr_retiring;
    pthread_cond_broadcast(&xr_drained);
    xr_unlock();
}

// A second status or wait RPC could steal the changed pages and publish
// Completed before those pages arrive. Wait for the same terminal record.
static bool xr_wait_push(struct xh *cb, uint64_t timeout_ms) {
    struct timespec until = {0};
    if (timeout_ms) {
        clock_gettime(CLOCK_REALTIME, &until);
        until.tv_nsec += (long)(timeout_ms % 1000) * 1000000;
        until.tv_sec += timeout_ms / 1000 + until.tv_nsec / 1000000000;
        until.tv_nsec %= 1000000000;
    }
    while (!cb->final && !xr_dead) {
        if (timeout_ms ? pthread_cond_timedwait(&xr_drained, &xr_mu, &until)
                       : pthread_cond_wait(&xr_drained, &xr_mu)) break;
    }
    xr_lost(cb);
    bool ok = cb->status == 4;
    xr_unlock();
    return ok;
}
#endif
bool xm2v_command_buffer_wait_until_completed(Xm2vCommandBuffer *c, uint64_t timeout_ms) {
    struct xh *cb = (struct xh *)c;
    if (!cb) return false;
    xr_lock();
    xr_lost(cb);
    if (cb->final || !cb->committed) { bool ok = cb->status == 4; xr_unlock(); return ok; }
#ifdef XR_RING
    if (cb->enqueue) return xr_wait_push(cb, timeout_ms);
#endif
    xr_flush();
    uint8_t *m = xr_begin(OP_xm2v_command_buffer_wait_until_completed, xr_req()); uint64_t req = xr_cur_req, id = cb->id, serial = cb->serial;
    m = xr_u64(m, cb->id); m = xr_u64(m, timeout_ms);
    xr_end(xr_written(m, cb));
    uint64_t len; uint8_t *d = xr_wait(req, &len);
    xr_took_status_id(id, serial, d, len);
    free(d);
    xr_lock(); xr_lost(cb); bool ok = cb->status == 4;
    if (ok) cb->retired = true;
    xr_unlock();
    return ok;
}
// What is known of it now, without waiting: a committed one that is not done is asked about, and the answer is what a
// later call gives (a caller that goes on to wait gets it from the wait; one that polls sees it a call later).
uint32_t xm2v_command_buffer_status(const Xm2vCommandBuffer *c) {
    struct xh *cb = (struct xh *)c;
    if (!cb) return 5;
    xr_lock();
    xr_lost(cb);
    uint32_t st = cb->committed && cb->status < 2 ? 2 : cb->status;
#ifdef XR_RING
    if (cb->enqueue) { xr_unlock(); return st; }
#endif
    if (!cb->final && cb->committed && !cb->asked) {
        cb->asked = true;
        uint8_t *m = xr_begin(OP_xm2v_command_buffer_status, xr_req());
        pthread_mutex_lock(&rp_mu);
        for (struct waiter *w = rp_waiters; w; w = w->next) if (w->req == xr_cur_req) { w->status_of = cb->id; w->status_serial = cb->serial; xr_nwait--; }
        pthread_mutex_unlock(&rp_mu);
        m = xr_u64(m, cb->id); xr_end(xr_written(m, cb));
    }
    xr_unlock();
    return st;
}
// The status for a caller that must have it (the error's text).
static void xr_status_now(struct xh *cb) {
    xr_lock();
    xr_lost(cb);
#ifdef XR_RING
    if (cb->enqueue) { xr_unlock(); return; }
#endif
    if (cb->final || !cb->committed) { xr_unlock(); return; }
    uint8_t *m = xr_begin(OP_xm2v_command_buffer_status, xr_req()); uint64_t req = xr_cur_req, id = cb->id, serial = cb->serial;
    m = xr_u64(m, cb->id); xr_end(xr_written(m, cb));
    uint64_t len; uint8_t *d = xr_wait(req, &len);
    xr_took_status_id(id, serial, d, len);
    free(d);
    xr_lock(); xr_lost(cb); xr_unlock();
}
size_t xm2v_command_buffer_error(const Xm2vCommandBuffer *c, char *out, size_t size) {
    struct xh *cb = (struct xh *)c;
    if (!cb) return 0;
    xr_status_now(cb);
    xr_lock();
    size_t n = cb->err ? strlen(cb->err) : 0;
    if (out && size) { size_t k = n < size - 1 ? n : size - 1; if (k) memcpy(out, cb->err, k); out[k] = 0; }
    xr_unlock();
    return n;
}

/* ---- encoders ---- */

// Only live local handles of the expected kind can become wire IDs. Caller
// handles are borrowed for this call, as in the other encoder methods.
static bool xr_render_live(const void *handle, uint32_t kind) {
    const struct xh *h = handle;
    return h && h->kind == kind && h->id && h->id < xr_ntab && xr_tab[h->id] == h;
}
static bool xr_render_texture(const Xm2vTexture *tex) {
    const struct xh *t = (const struct xh *)tex;
    return !t || (xr_render_live(t, K_Xm2vTexture) && (!t->buf || xr_render_live(t->buf, K_Xm2vBuffer)));
}

// Each attachment starts with a texture ID. Empty slots have no further
// fields. Neither pointers nor descriptor padding are part of the message.
static Xm2vRenderEncoder *xr_render_new(uint32_t op, Xm2vCommandBuffer *cb, const Xm2vRenderPassDesc *d,
                                       uint64_t width, uint64_t height, uint64_t layers, uint64_t samples) {
    if (!d || d->color_attachment_count > 8) return NULL;
    xr_lock();
    struct xh *owner = (struct xh *)cb;
    if (!xr_render_live(cb, K_Xm2vCommandBuffer) || owner->committed ||
        !xr_render_texture(d->depth_texture) || !xr_render_texture(d->stencil_texture) ||
        (d->visibility_result_buffer && !xr_render_live(d->visibility_result_buffer, K_Xm2vBuffer))) goto invalid;
    for (uint32_t i = 0; i < d->color_attachment_count; ++i)
        if (!xr_render_texture(d->color_attachments[i].texture)) goto invalid;

    struct xh *nh = xr_new(K_Xm2vRenderEncoder, owner);
    uint8_t *m = xr_begin(op, 0);
    m = xr_u64(m, nh->id); m = xr_u64(m, owner->id); m = xr_u64(m, d->color_attachment_count);
    for (uint32_t i = 0; i < d->color_attachment_count; ++i) {
        const Xm2vRenderPassColorAttachment *a = &d->color_attachments[i];
        m = xr_u64(m, XID(a->texture));
        if (!a->texture) continue;
        xr_ref_texture(owner, (struct xh *)a->texture, true);
        m = xr_u64(m, a->level); m = xr_u64(m, a->slice);
        m = xr_u64(m, a->load_action); m = xr_u64(m, a->store_action);
        m = xr_f64(m, a->clear_r); m = xr_f64(m, a->clear_g);
        m = xr_f64(m, a->clear_b); m = xr_f64(m, a->clear_a);
    }
    m = xr_u64(m, XID(d->depth_texture));
    if (d->depth_texture) {
        xr_ref_texture(owner, (struct xh *)d->depth_texture, true);
        m = xr_u64(m, d->depth_load_action); m = xr_u64(m, d->depth_store_action); m = xr_f64(m, d->clear_depth);
    }
    m = xr_u64(m, XID(d->stencil_texture));
    if (d->stencil_texture) {
        xr_ref_texture(owner, (struct xh *)d->stencil_texture, true);
        m = xr_u64(m, d->stencil_load_action); m = xr_u64(m, d->stencil_store_action); m = xr_u64(m, d->clear_stencil);
    }
    m = xr_u64(m, XID(d->visibility_result_buffer));
    xr_ref_buffer(owner, (struct xh *)d->visibility_result_buffer, true);
    if (op == OP_xm2v_render_encoder_new_with_target) {
        m = xr_u64(m, width); m = xr_u64(m, height); m = xr_u64(m, layers); m = xr_u64(m, samples);
    }
    xr_end(m);
    xr_unlock();
    return (Xm2vRenderEncoder *)nh;
invalid:
    xr_unlock();
    return NULL;
}
Xm2vRenderEncoder *xm2v_render_encoder_new(Xm2vCommandBuffer *cb, const Xm2vRenderPassDesc *d) {
    return xr_render_new(OP_xm2v_render_encoder_new, cb, d, 0, 0, 0, 0);
}
Xm2vRenderEncoder *xm2v_render_encoder_new_with_target(Xm2vCommandBuffer *cb, const Xm2vRenderPassDesc *d,
                                                     uint64_t width, uint64_t height, uint64_t layers, uint64_t samples) {
    return xr_render_new(OP_xm2v_render_encoder_new_with_target, cb, d, width, height, layers, samples);
}

bool xm2v_render_encoder_memory_barrier_resources(Xm2vRenderEncoder *enc, const Xm2vRenderBarrierResource *r,
                                                size_t count, uint64_t after, uint64_t before) {
    // Each pair is (buffer ID, texture ID), exactly one nonzero.
    uint64_t local[16][2], (*ids)[2] = local;
    if ((count && !r) || count > (XR_MAX_MSG - 32) / sizeof *ids || count > SIZE_MAX / sizeof *ids) return false;
    if (count > 16 && !(ids = malloc(count * sizeof *ids))) return false;
    xr_lock();
    struct xh *owner = (struct xh *)enc;
    if (!xr_render_live(enc, K_Xm2vRenderEncoder) || !xr_render_live(owner->parent, K_Xm2vCommandBuffer) ||
        owner->parent->committed) goto invalid;
    for (size_t i = 0; i < count; ++i) {
        if (!!r[i].buffer == !!r[i].texture ||
            (r[i].buffer && !xr_render_live(r[i].buffer, K_Xm2vBuffer)) || !xr_render_texture(r[i].texture)) goto invalid;
        ids[i][0] = XID(r[i].buffer); ids[i][1] = XID(r[i].texture);
    }
    // Ordering alone does not write. Existing write references remain set.
    for (size_t i = 0; i < count; ++i) {
        if (r[i].buffer) xr_ref_buffer(owner, (struct xh *)r[i].buffer, false);
        else xr_ref_texture(owner, (struct xh *)r[i].texture, false);
    }
    uint8_t *m = xr_begin(OP_xm2v_render_encoder_memory_barrier_resources, 0);
    m = xr_u64(m, owner->id); m = xr_u64(m, after); m = xr_u64(m, before); m = xr_u64(m, count);
    xr_end_raw(m, ids, count * sizeof *ids);
    xr_unlock();
    if (ids != local) free(ids);
    return true;
invalid:
    xr_unlock();
    if (ids != local) free(ids);
    return false;
}
// Viewports or scissor rectangles: their count, and the array as it is
static bool xr_set_array(uint32_t op, void *enc, const void *items, uint64_t count, size_t each) {
    if (!enc || !items) return false;
    xr_lock();
    uint8_t *m = xr_begin(op, 0); m = xr_u64(m, XID(enc)); m = xr_u64(m, count); xr_end_raw(m, items, count * each);
    xr_unlock();
    return true;
}
bool xm2v_render_encoder_set_viewports(Xm2vRenderEncoder *e, const Xm2vViewport *v, size_t n) { return xr_set_array(OP_xm2v_render_encoder_set_viewports, e, v, n, sizeof *v); }
bool xm2v_render_encoder_set_scissor_rects(Xm2vRenderEncoder *e, const Xm2vScissorRect *r, size_t n) { return xr_set_array(OP_xm2v_render_encoder_set_scissor_rects, e, r, n, sizeof *r); }
static bool xr_set_bytes(uint32_t op, void *enc, const void *bytes, size_t len, uint32_t index) {
    if (!enc || !bytes) return false;
    xr_lock();
    uint8_t *m = xr_begin(op, 0); m = xr_u64(m, XID(enc)); m = xr_u64(m, index); m = xr_u64(m, len); xr_end_raw(m, bytes, len);
    xr_unlock();
    return true;
}
bool xm2v_compute_encoder_set_bytes(Xm2vComputeEncoder *e, const void *b, size_t n, uint32_t i) { return xr_set_bytes(OP_xm2v_compute_encoder_set_bytes, e, b, n, i); }
bool xm2v_render_encoder_set_vertex_bytes(Xm2vRenderEncoder *e, const void *b, size_t n, uint32_t i) { return xr_set_bytes(OP_xm2v_render_encoder_set_vertex_bytes, e, b, n, i); }
bool xm2v_render_encoder_set_fragment_bytes(Xm2vRenderEncoder *e, const void *b, size_t n, uint32_t i) { return xr_set_bytes(OP_xm2v_render_encoder_set_fragment_bytes, e, b, n, i); }

/* ---- shared events ---- */

bool xm2v_shared_event_wait_until(const Xm2vSharedEvent *ev, uint64_t value, uint64_t timeout_ms) {
    xr_lock();
    uint8_t *m = xr_begin(OP_xm2v_shared_event_wait_until, xr_req()); uint64_t req = xr_cur_req;
    m = xr_u64(m, XID(ev)); m = xr_u64(m, value); m = xr_u64(m, timeout_ms); xr_end(m);
    return xr_wait_u64(req) != 0;
}
bool xm2v_shared_event_notify(const Xm2vSharedEvent *ev, uint64_t value, Xm2vSharedEventNotifyFn fn, void *ctx) {
    if (!ev || !fn) return false;
    struct notify *n = calloc(1, sizeof *n);
    n->fn = fn; n->ctx = ctx;
    pthread_mutex_lock(&rp_mu); n->token = rp_next_token++; n->next = rp_notifies; rp_notifies = n; uint64_t token = n->token; pthread_mutex_unlock(&rp_mu);
    xr_lock();
    uint8_t *m = xr_begin(OP_xm2v_shared_event_notify, 0); m = xr_u64(m, XID(ev)); m = xr_u64(m, value); m = xr_u64(m, token); xr_end(m);
    xr_flush();
    xr_unlock();
    return true;
}

#include "local_context.inc"
#include "gen_client.inc"
