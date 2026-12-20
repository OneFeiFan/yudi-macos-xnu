// SPDX-License-Identifier: GPL-2.0-or-later
// One rendering device per renderer. No listener.
// Commands are decoded in order. Scheduling, completion and event waits
// run off the decoder so the commands that unblock them can still arrive.
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <time.h>
#include <unistd.h>
#include "xnu_m2v.h"
#include "proto.h"
#ifndef XR_RING
#include "local_fd.h"
#endif
#include "shared_fd.h"

// Linux-only diagnostics in the test host library. They are not wire ops.
extern bool yudi_probe_placement(const Xm2vDevice *, bool);
extern void yudi_probe_backing(const Xm2vBuffer *, uint64_t);

struct sbuf { struct backing *mapping; Xm2vBuffer *buf; uint8_t *mem; uint64_t len, opts, *hash; int refs; bool released, shared; };	// what the client has of a buffer
struct sarg { uint64_t buf_id, base; };	// an argument encoder's argument buffer

#ifdef XR_RING
#include "gen_render.h"
#include "decoder-sched.h"
static struct xr_coop coop;
static struct xr_ring *command_ring;
static int grants_fd;
_Static_assert((unsigned)OP_COUNT <= XR_QUERY_SLOTS, "query slots");
extern bool yudi_host_recovery_mirror(const void *, _Atomic uint64_t *) __attribute__((weak));
static bool mirror_bound, render8_enabled;
static bool supports_render8(void);
static void publish_device(Xm2vDevice *dev, bool tracing) {
    struct xr_facts *f = &command_ring->facts;
    f->max_buffer = xm2v_device_max_buffer_length(dev);
    f->viewports = xm2v_device_max_viewports(dev);
    f->has_threads = xm2v_device_max_threads_per_threadgroup(dev, f->threads);
    size_t n = xm2v_device_name(dev, f->name, sizeof f->name);
    f->name_len = n < sizeof f->name ? (uint32_t)n : 0;
    f->trace = tracing;
    mirror_bound = yudi_host_recovery_mirror && yudi_host_recovery_mirror(dev, &f->generation);
    f->has_generation = mirror_bound;
    render8_enabled = supports_render8();
    atomic_store_explicit(&command_ring->render_schema, render8_enabled ? XR_RENDER8_SCHEMA : 0,
                          memory_order_relaxed);
    atomic_store_explicit(&command_ring->capabilities, XR_CAP_TAG | XR_CAP_SHARED_PLANE |
                          (render8_enabled ? XR_CAP_RENDER8 : 0), memory_order_release);
    atomic_store_explicit(&f->tag, XR_FACTS_V1, memory_order_release);
}

// This local socket only acquires a single DMA-BUF reference per binding.
// Commands, payloads and answers are exchanged directly via command_ring.
static int take_backing(uint64_t token, uint64_t len) {
    uint64_t request[2] = { token, len };
    ssize_t n;
    do n = send(grants_fd, request, sizeof request, MSG_NOSIGNAL); while (n < 0 && errno == EINTR);
    if (n != sizeof request) _exit(2);
    return xr_receive_descriptor(grants_fd);
}
#else
#ifdef XR_XNU_MAP
// This server serves one client. No client IDs come from the M2V stream.
static struct xr_maps *session_maps;
#ifdef XR_MAP_TEST
extern struct xr_maps *xr_test_start(void);
#endif
#endif
static int fd;
#endif
static const char *loader, *icd, *cache = "/tmp/m2v-cache";
static void **obj; static struct sbuf **sbufs; static struct sarg *sargs; static size_t nobj;
static pthread_mutex_t wr_mu = PTHREAD_MUTEX_INITIALIZER;	// answers
static pthread_mutex_t buf_mu = PTHREAD_MUTEX_INITIALIZER;	// buffers' contents and fingerprints
static unsigned long st_msgs, st_bytes, st_answers, st_op[OP_COUNT], st_fail, st_changed, st_whole;
static bool stats, trace;

// Cumulative per renderer. Distinguish synchronous dispatch time (including
// writing the reply) from time spent by workers waiting in parallel.
enum sync_kind { SYNC_CALL, SYNC_SCHEDULED, SYNC_COMPLETED, SYNC_EVENT, SYNC_KINDS };
struct sync_sample { unsigned long count, us, peak; uint32_t op; };
static unsigned long now_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (unsigned long)ts.tv_sec * 1000000ul + ts.tv_nsec / 1000;
}
static void trace_sync(enum sync_kind kind, uint32_t op, unsigned long start, bool drain) {
    static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
    static struct sync_sample samples[SYNC_KINDS];
    static unsigned long next;
    unsigned long now = now_us(), dt = now - start;
    struct sync_sample snapshot[SYNC_KINDS];
    pthread_mutex_lock(&mu);
    struct sync_sample *s = &samples[kind];
    s->count++; s->us += dt;
    if (dt > s->peak) { s->peak = dt; s->op = op; }
    bool report = drain || now >= next;
    if (report) { next = now + 2000000; memcpy(snapshot, samples, sizeof snapshot); }
    pthread_mutex_unlock(&mu);
    if (!report) return;
    s = snapshot;
    const char *slow = s->op < OP_COUNT ? op_names[s->op] : "control";
    fprintf(stderr, "m2v_sync pid=%d mono_us=%lu calls=%lu call_us=%lu call_max_us=%lu op=%s"
            " scheduled=%lu sched_us=%lu sched_max_us=%lu completed=%lu done_us=%lu done_max_us=%lu"
            " event=%lu event_us=%lu event_max_us=%lu\n", getpid(), now, s->count, s->us, s->peak, slow,
            s[SYNC_SCHEDULED].count, s[SYNC_SCHEDULED].us, s[SYNC_SCHEDULED].peak,
            s[SYNC_COMPLETED].count, s[SYNC_COMPLETED].us, s[SYNC_COMPLETED].peak,
            s[SYNC_EVENT].count, s[SYNC_EVENT].us, s[SYNC_EVENT].peak);
}

#ifdef XR_RING
static void rd(void *p, size_t n) {
    if (!xr_ring_read(command_ring, false, p, n)) _exit(0);
    st_bytes += n;
}

// A private header is required even on a direct read: dispatch and size
// checks must refer to one snapshot. A raw tail can leave any alignment.
static uint64_t pinned_end, direct_rx, direct_calls;
static bool pinned;
static void sv_unpin(void) {
    if (!pinned) return;
    atomic_store_explicit(&command_ring->lane[0].consumer, pinned_end, memory_order_release);
    pinned = false;
}

// The C renderer owns all object lifetimes, including the retirement of
// the last encoder in a run. Rust borrows the table only until it returns.
static uint8_t *object_kind;
static uint8_t result_kind;
static void sv_set(uint64_t, void *);
static void sv_null(uint32_t, int);
static void sv_fail(uint32_t);
struct render_run {
    struct xr_hdr header;
    uint64_t bytes, calls, ended;
    int32_t error;
    uint32_t progress; // bit 0: pending v4 header, high bits: render8 command count
};
_Static_assert(sizeof(struct render_run) == 56 && offsetof(struct render_run, bytes) == 24,
               "render run ABI");
extern void yudi_host_render_v1(uint64_t schema, struct render_run *, const uint8_t *, size_t,
                                uint64_t, _Atomic uint64_t *, _Atomic uint32_t *,
                                void *const *, const uint8_t *, size_t) __attribute__((weak));
extern const uint64_t yudi_host_render8_schema __attribute__((weak));
static bool supports_render8(void) {
    return yudi_host_render_v1 && &yudi_host_render8_schema &&
           yudi_host_render8_schema == XR_RENDER8_SCHEMA;
}
static uint64_t render_runs, render_calls, render_compact;
static uint64_t header_bytes(uint64_t calls, uint64_t compact) {
    return (calls - compact) * sizeof(struct xr_hdr) + compact * 8;
}
// Only an acquired, contiguous region can contain this negotiated form.
// A malformed short command has no v4 length to skip. Do not resynchronize
// by interpreting its arguments as another command.
static void reject_render8(void) {
    fputs("invalid compact render record\n", stderr);
    xr_ring_stop(command_ring);
    _exit(2);
}

static uint8_t *sv_front(struct xr_hdr *h, bool ready) {
    struct xr_lane *lane = &command_ring->lane[0];
again:
    ;
    uint64_t pos = atomic_load_explicit(&lane->consumer, memory_order_relaxed);
    size_t available = xr_ring_available(command_ring, lane, pos, false, true);
    if (!available) _exit(0);
    size_t off = pos & (XR_CHANNEL - 1);
    if (available > XR_CHANNEL - off) available = XR_CHANNEL - off;
    if (available < 8) {
        rd(h, 8);
        if (h->op & XR_RENDER8) reject_render8();
        rd((uint8_t *)h + 8, sizeof *h - 8);
        return NULL;
    }
    uint8_t *p = command_ring->bytes[0] + off;
    memcpy(h, p, 8);
    if (h->op & XR_RENDER8) {
        if (!ready || !render8_enabled || !xr_is_render(h->op & ~XR_RENDER8)) reject_render8();
        h->len = h->req = 0;
    } else {
        if (available < sizeof *h) {
            atomic_store_explicit(&lane->consumer, pos + 8, memory_order_release);
            st_bytes += 8;
            rd((uint8_t *)h + 8, sizeof *h - 8);
            return NULL;
        }
        memcpy((uint8_t *)h + 8, p + 8, sizeof *h - 8);
    }
    atomic_signal_fence(memory_order_acq_rel);
    // No ABI call per command: Rust advances the consumer and executes
    // each complete, asynchronous render record in this contiguous span.
    // Legacy libraries have no such entry point. A different schema
    // consumes zero bytes, preserving the old decoder and its replies.
    if (ready && yudi_host_render_v1 && !h->req && xr_is_render(h->op & ~XR_RENDER8)) {
        struct render_run run = { .header = *h };
        bool hinted = xr_coop_begin(&coop, available);
        uint64_t schema = render8_enabled ? XR_RENDER8_SCHEMA : XR_RENDER_SCHEMA;
        yudi_host_render_v1(schema, &run, p, available, pos, &lane->consumer,
                            &command_ring->stopped, obj, object_kind, nobj);
        if (hinted) xr_coop_end(&coop, run.bytes);
        if (run.calls) {
            st_msgs += run.calls;
            st_bytes += run.bytes;
            direct_calls += run.calls;
            uint64_t compact = run.progress >> 1;
            render_compact += compact;
            direct_rx += run.bytes - header_bytes(run.calls, compact);
            render_runs++;
            render_calls += run.calls;
            if (run.ended) sv_set(run.ended, NULL);
            if (run.error > 0) sv_null(run.header.op, run.error - 1);
            if (run.error < 0) sv_fail(run.header.op);
            if (!(run.progress & 1)) goto again;
            // Rust already took this header snapshot before it stopped.
            // Its slot is still owned by us, including on a short body.
            *h = run.header;
            pos += run.bytes;
            available -= run.bytes;
            p += run.bytes;
        }
    }
    if (h->op & XR_RENDER8) reject_render8();
    st_bytes += sizeof *h;
    size_t n = xr_fixed_bytes(h->op);
    if (!n || n != h->len || n > available - sizeof *h) {
        // Release the header before waiting for the rest. Legacy writers
        // may have filled the ring with a partial record.
        atomic_store_explicit(&lane->consumer, pos + sizeof *h, memory_order_release);
        return NULL;
    }
    pinned = true;
    pinned_end = pos + sizeof *h + n;
    st_bytes += n;
    direct_rx += n;
    direct_calls++;
    return p + sizeof *h;
}
#else
static uint8_t rbuf[1 << 20]; static size_t rpos, rlen;
static void rd(void *p, size_t n) {
    while (n) {
        if (rpos < rlen) { size_t k = rlen - rpos < n ? rlen - rpos : n; memcpy(p, rbuf + rpos, k); rpos += k; p = (char *)p + k; n -= k; continue; }
        ssize_t r = n >= sizeof rbuf ? recv(fd, p, n, 0) : recv(fd, rbuf, sizeof rbuf, 0);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) _exit(0);	// the client is gone
        st_bytes += r;
        if (n >= sizeof rbuf) { p = (char *)p + r; n -= r; } else { rpos = 0; rlen = r; }
    }
}
#endif
static void answer_parts(uint64_t req, const void *a, uint64_t an, const void *b, uint64_t bn, int backing) {
    struct xr_ans h = { req, backing >= 0 ? XR_FD_REPLY : an + bn };
    struct iovec iov[3] = { { &h, sizeof h }, { (void *)a, an }, { (void *)b, bn } };
    pthread_mutex_lock(&wr_mu);
    for (int i = 0; i < 3; i++) {
        const char *p = iov[i].iov_base; size_t n = iov[i].iov_len;
#ifdef XR_RING
        if (backing >= 0 || !xr_ring_write(command_ring, true, p, n)) _exit(2);
#else
        while (n) { ssize_t r = send(fd, p, n, MSG_NOSIGNAL); if (r < 0 && errno == EINTR) continue; if (r <= 0) _exit(0); p += r; n -= r; }
#endif
    }
#ifndef XR_RING
    if (backing >= 0 && xr_send_descriptor(fd, backing)) _exit(2);
#endif
    st_answers++;
    pthread_mutex_unlock(&wr_mu);
}
static void answer2(uint64_t req, const void *a, uint64_t an, const void *b, uint64_t bn) {
    answer_parts(req, a, an, b, bn, -1);
}
static void sv_answer(uint64_t req, const void *p, uint64_t n) { answer2(req, p, n, 0, 0); }
static void sv_answer_u64(uint64_t req, uint64_t v) {
#ifdef XR_RING
    // Publish the common scalar reply in one ring write. The receiver still
    // reads the same header and payload, even when the packet wraps.
    struct { struct xr_ans header; uint64_t value; } packet = {{req, sizeof v}, v};
    _Static_assert(sizeof packet == 24, "scalar reply ABI");
    pthread_mutex_lock(&wr_mu);
    if (!xr_ring_write(command_ring, true, &packet, sizeof packet)) _exit(2);
    st_answers++;
    pthread_mutex_unlock(&wr_mu);
#else
    sv_answer(req, &v, sizeof v);
#endif
}
// What a message holds is read through these: nothing past its end (sv_end). A message that is too short for what it
// says sets sv_bad, reads as zeroes, and its call is not made.
static uint8_t *sv_end; static bool sv_bad;
static uint8_t sv_zero[4096];
static uint64_t sv_left(uint8_t *m) { return (uint64_t)(sv_end - m); }
static void *sv_blob(uint8_t **m, uint64_t n) {
    uint64_t padded = (n + 7) & ~7ull;
    if (n > sv_left(*m)) { sv_bad = true; return n <= sizeof sv_zero ? sv_zero : 0; }
    void *p = *m; *m += padded <= sv_left(*m) ? padded : n; return p;
}
static uint64_t sv_u64(uint8_t **m) {
    if (sv_left(*m) < 8) { sv_bad = true; return 0; }
    uint64_t v;
    memcpy(&v, *m, sizeof v);
#ifdef XR_RING
    // Keep a single private value across validation and use, even if a
    // peer overwrites the shared slot. No alignment requirement or HW fence.
    atomic_signal_fence(memory_order_acq_rel);
#endif
    *m += 8;
    return v;
}
static double sv_f64(uint8_t **m) {
    uint64_t bits = sv_u64(m);
    double v;
    memcpy(&v, &bits, sizeof v);
    return v;
}
static const char *sv_str(uint8_t **m) {
    uint64_t n = sv_u64(m);
    if (n == ~0ull || sv_bad) return 0;
    if (!n || n > sv_left(*m) || (*m)[n - 1]) { sv_bad = true; return ""; }
    return sv_blob(m, n);
}
// A count of things of `each` bytes that the rest of the message can hold.
static uint64_t sv_count(uint8_t **m, uint64_t each) { uint64_t n = sv_u64(m); if (n > sv_left(*m) / each) { sv_bad = true; return 0; } return n; }
static void *sv_obj(uint64_t id) { return id < nobj ? obj[id] : 0; }
enum { SV_MAX_ID = 1 << 24 };	// the client reuses the ids of what it releases: more live objects than this is not a client
static void sv_set(uint64_t id, void *p) {
    if (id >= SV_MAX_ID) { if (p) fprintf(stderr, "[%d] object id %llu\n", getpid(), (unsigned long long)id); return; }
    if (id >= nobj) {
        size_t n = nobj ? nobj : 4096; while (n <= id) n *= 2;
        obj = realloc(obj, n * sizeof *obj); sbufs = realloc(sbufs, n * sizeof *sbufs); sargs = realloc(sargs, n * sizeof *sargs);
        memset(obj + nobj, 0, (n - nobj) * sizeof *obj); memset(sbufs + nobj, 0, (n - nobj) * sizeof *sbufs); memset(sargs + nobj, 0, (n - nobj) * sizeof *sargs);
#ifdef XR_RING
        uint8_t *kinds = realloc(object_kind, n);
        if (!kinds) _exit(2);
        object_kind = kinds;
        memset(object_kind + nobj, 0, n - nobj);
#endif
        nobj = n;
    }
#ifdef XR_RING
    object_kind[id] = p ? result_kind : K_NONE;
#endif
    obj[id] = p;
    sargs[id] = (struct sarg){0};
}
static void sv_fail(uint32_t op) { if (st_fail++ < 200) fprintf(stderr, "[%d] %s failed: %s\n", getpid(), op_names[op], xm2v_last_error()); }
static void sv_short(uint32_t op) { if (st_fail++ < 200) fprintf(stderr, "[%d] %s: the message is shorter than what it says\n", getpid(), op_names[op]); }
static void sv_null(uint32_t op, int arg) { if (st_fail++ < 200) fprintf(stderr, "[%d] %s: argument %d is not an object\n", getpid(), op_names[op], arg); }

static uint64_t pages(uint64_t len) { return (len + XR_PAGE - 1) / XR_PAGE; }
static uint64_t page_len(const struct sbuf *b, uint64_t p) { uint64_t o = p * XR_PAGE; return b->len - o < XR_PAGE ? b->len - o : XR_PAGE; }
static void sbuf_unref(struct sbuf *b) {	// with buf_mu
    if (--b->refs > 0) return;
    if (b->released) { xm2v_buffer_release(b->buf); free(b->hash); free(b); }
}
// Appends the pages of a buffer that are not what the client has: (id, offset, length, bytes).
static void changed_pages(uint64_t id, struct sbuf *b, uint8_t **out, size_t *n, size_t *cap) {
    if (!b->mem || b->shared) return;
    for (uint64_t i = 0, np = pages(b->len); i < np; i++) {
        uint64_t l = page_len(b, i), hsh = xr_hash(b->mem + i * XR_PAGE, l);
        if (hsh == b->hash[i]) continue;
        b->hash[i] = hsh;
        size_t need = 24 + ((l + 7) & ~7ull);
        if (*n + need > *cap) { *cap = (*cap + need) * 2; *out = realloc(*out, *cap); }
        uint64_t rec[3] = { id, i * XR_PAGE, l };
        memcpy(*out + *n, rec, 24); memcpy(*out + *n + 24, b->mem + i * XR_PAGE, l); memset(*out + *n + 24 + l, 0, -l & 7);
        *n += need;
    }
}
// The answer to a wait or a status: status, the error's text, the changed buffers.
// A status of one that is not done brings no buffers: the answer that says it is done will.
static void answer_status(uint64_t req, Xm2vCommandBuffer *cb, uint64_t *ids, struct sbuf **bufs, uint64_t nb) {
    uint64_t head[2 + 32] = { xm2v_command_buffer_status(cb), 0 };
    if (head[0] == 5) { char *e = (char *)(head + 2); size_t l = xm2v_command_buffer_error(cb, e, 250); head[1] = l < 249 ? l : 249; }
    uint8_t *out = 0; size_t n = 0, cap = 0;
    pthread_mutex_lock(&buf_mu);
    for (uint64_t i = 0; i < nb; i++) { if (!bufs[i]->released && head[0] == 4) changed_pages(ids[i], bufs[i], &out, &n, &cap); sbuf_unref(bufs[i]); }
    pthread_mutex_unlock(&buf_mu);
    answer2(req, head, 16 + ((head[1] + 7) & ~7ull), out, n);
    free(out);
}
struct wait_job {
    uint64_t req, timeout, nb, *ids; struct sbuf **bufs;
    Xm2vCommandBuffer *cb; const Xm2vSharedEvent *ev; uint64_t value;
    bool scheduled, release;
    unsigned long start;
    struct wait_job *next;
};
// Command buffers are boxed by the bridge, without a retain API. Remove
// the ID immediately on release, but let the last waiter drop the original
// object. Another object may reuse the ID before a worker finishes.
static pthread_mutex_t wait_mu = PTHREAD_MUTEX_INITIALIZER;
static struct wait_job *cb_waits;
static void put_cb(Xm2vCommandBuffer *cb, struct wait_job *done) {
    pthread_mutex_lock(&wait_mu);
    if (done) {
        struct wait_job **link = &cb_waits;
        while (*link != done) link = &(*link)->next;
        *link = done->next;
    }
    bool release = !done || done->release;
    if (release) {
        for (struct wait_job *j = cb_waits; j; j = j->next) {
            if (j->cb == cb) { j->release = true; release = false; break; }
        }
    }
    pthread_mutex_unlock(&wait_mu);
    if (release) xm2v_command_buffer_release(cb);
}
// Cache only idle workers. Never queue behind a running wait: a later
// command or event may be needed for the earlier wait to finish.
struct wait_worker { pthread_cond_t ready; struct wait_job *job; };
static struct wait_worker *idle_workers[2];
static unsigned n_idle, n_active;  // protected by wait_mu

// Only the decoder assigns work. Do not hold wait_mu while logging.
static void trace_workers(unsigned long now, unsigned active, bool reused) {
    static unsigned long next, reuse, spawn;
    static unsigned peak;
    if (reused) ++reuse; else ++spawn;
    if (active > peak) peak = active;
    if (now < next) return;
    next = now + 2000000;
    fprintf(stderr, "m2v_workers pid=%d mono_us=%lu reuse=%lu spawn=%lu active=%u peak=%u\n",
            getpid(), now, reuse, spawn, active, peak);
}

static void *wait_thread(void *p) {
    struct wait_job *j = p;
    struct wait_worker worker = { PTHREAD_COND_INITIALIZER, NULL };
    for (;;) {
        if (j->scheduled) sv_answer_u64(j->req, xm2v_command_buffer_wait_until_scheduled(j->cb));
        else if (j->cb) { xm2v_command_buffer_wait_until_completed(j->cb, j->timeout); answer_status(j->req, j->cb, j->ids, j->bufs, j->nb); }
        else sv_answer_u64(j->req, xm2v_shared_event_wait_until(j->ev, j->value, j->timeout));
        if (trace) trace_sync(j->scheduled ? SYNC_SCHEDULED : j->cb ? SYNC_COMPLETED : SYNC_EVENT, 0, j->start, false);
        if (j->cb) put_cb(j->cb, j);
        free(j->ids); free(j->bufs); free(j);

        pthread_mutex_lock(&wait_mu);
        --n_active;
        if (n_idle == sizeof idle_workers / sizeof *idle_workers) break;
        worker.job = NULL;
        idle_workers[n_idle++] = &worker;
        struct timespec until;
        clock_gettime(CLOCK_REALTIME, &until);
        until.tv_sec += 2;
        while (!worker.job && !pthread_cond_timedwait(&worker.ready, &wait_mu, &until)) {}
        // A timeout can race a handoff. The assignment under wait_mu wins.
        if (!worker.job) {
            unsigned i = 0;
            while (idle_workers[i] != &worker) ++i;
            idle_workers[i] = idle_workers[--n_idle];
            break;
        }
        j = worker.job;
        pthread_mutex_unlock(&wait_mu);
    }
    pthread_mutex_unlock(&wait_mu);
    pthread_cond_destroy(&worker.ready);
    return NULL;
}
static void start_wait(struct wait_job *j) {
    unsigned long start = trace ? now_us() : 0;
    j->start = start;
    pthread_mutex_lock(&wait_mu);
    if (j->cb) {
        j->next = cb_waits;
        cb_waits = j;
    }
    unsigned active = ++n_active;
    bool reused = n_idle != 0;
    if (reused) {
        struct wait_worker *worker = idle_workers[--n_idle];
        worker->job = j;
        pthread_cond_signal(&worker->ready);
    }
    pthread_mutex_unlock(&wait_mu);
    if (trace) trace_workers(start, active, reused);
    if (reused) return;
    pthread_t t; pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 256 << 10); pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    // Blocking this decoder can deadlock a wait on a command not decoded yet.
    if (pthread_create(&t, &a, wait_thread, j)) {
        fprintf(stderr, "wait worker unavailable: closing the connection\n");
        _exit(2);
    }
    pthread_attr_destroy(&a);
}
static void wait_scheduled(uint64_t req, Xm2vCommandBuffer *cb) {
    struct wait_job *j = calloc(1, sizeof *j);
    if (!j) {
        st_fail++;
        fprintf(stderr, "[%d] cannot allocate scheduled wait\n", getpid());
        sv_answer_u64(req, 0);
        return;
    }
    j->req = req; j->cb = cb; j->scheduled = true;
    start_wait(j);
}
#ifdef XR_RING
// Callbacks only append preallocated records. Neither the queue lock nor
// a runtime callback ever waits for room in the reply ring. One lazy sender
// per renderer, shared by all queues, does the page readback and writes.
struct delivery { struct delivery *next; struct push *owner; };
struct push {
    struct wait_job job;
    struct delivery scheduled, terminal;
    uint64_t schedule_req;
    bool scheduled_seen, terminal_seen;
    char *refusal;
    _Atomic unsigned refs;
};
static pthread_mutex_t push_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t push_ready = PTHREAD_COND_INITIALIZER;
static struct delivery *push_head, **push_tail = &push_head;
static unsigned long push_submitted, push_scheduled, push_terminal;
static void push_drop(void *ctx) {
    struct push *p = ctx;
    if (atomic_fetch_sub(&p->refs, 1) == 1) free(p);
}
static void post_push(struct push *p, bool terminal, char *refusal) {
    pthread_mutex_lock(&push_mu);
    if (!p->terminal_seen && (terminal || !p->scheduled_seen)) {
        struct delivery *d = terminal ? &p->terminal : &p->scheduled;
        if (terminal) { p->terminal_seen = true; p->refusal = refusal; refusal = NULL; }
        else p->scheduled_seen = true;
        d->owner = p;
        *push_tail = d;
        push_tail = &d->next;
        pthread_cond_signal(&push_ready);
    }
    pthread_mutex_unlock(&push_mu);
    free(refusal);
}
static void pushed_schedule(void *ctx) { post_push(ctx, false, NULL); }
static void pushed_terminal(void *ctx) { post_push(ctx, true, NULL); }
static void dropped_terminal(void *ctx) {
    // A registered handler may be dropped without invocation. Distinguish
    // this case from a normal callback followed by its context destructor.
    struct push *p = ctx;
    pthread_mutex_lock(&push_mu);
    bool missing = !p->terminal_seen;
    pthread_mutex_unlock(&push_mu);
    if (missing) {
        char *why = strdup("completion handler was discarded");
        if (!why) _exit(2);
        post_push(p, true, why);
    }
    push_drop(p);
}
static void *send_push(void *unused) {
    (void)unused;
    for (;;) {
        pthread_mutex_lock(&push_mu);
        while (!push_head) pthread_cond_wait(&push_ready, &push_mu);
        struct delivery *d = push_head;
        if (!(push_head = d->next)) push_tail = &push_head;
        pthread_mutex_unlock(&push_mu);
        struct push *p = d->owner;
        if (d == &p->scheduled) {
            __atomic_add_fetch(&push_scheduled, 1, __ATOMIC_RELAXED);
            sv_answer_u64(p->schedule_req, 1);
            continue;
        }
        // Failure can skip Scheduled. Resolve its slot too, without
        // manufacturing a successful transition.
        if (p->schedule_req && !p->scheduled_seen) sv_answer_u64(p->schedule_req, 0);
        struct wait_job *j = &p->job;
        __atomic_add_fetch(&push_terminal, 1, __ATOMIC_RELAXED);
        if (p->refusal) {
            pthread_mutex_lock(&buf_mu);
            for (uint64_t i = 0; i < j->nb; ++i) sbuf_unref(j->bufs[i]);
            pthread_mutex_unlock(&buf_mu);
            uint64_t head[2 + 32] = { 5, strnlen(p->refusal, 249) };
            memcpy(head + 2, p->refusal, head[1]);
            sv_answer(j->req, head, 16 + ((head[1] + 7) & ~7ull));
            free(p->refusal);
        } else answer_status(j->req, j->cb, j->ids, j->bufs, j->nb);
        free(j->ids); free(j->bufs);
        if (j->cb) put_cb(j->cb, j);
        push_drop(p);
    }
    return NULL;
}
static void commit_notify(uint64_t req, uint8_t *m) {
    static bool running;
    uint64_t id = sv_u64(&m), sched = sv_u64(&m), n = sv_count(&m, 8);
    if (sv_bad || n > 4096 || sv_left(m) != n * 8 || !req || req == sched || req == XR_CALLBACK || sched == XR_CALLBACK) _exit(2);
    if (!running) {
        pthread_t thread;
        if (pthread_create(&thread, NULL, send_push, NULL)) _exit(2);
        pthread_detach(thread);
        running = true;
    }
    struct push *p = calloc(1, sizeof *p);
    if (!p) _exit(2);
    // One submitter, one sender. The bridge also consumes one reference
    // per registered context, even if it rejects or drops that callback.
    atomic_init(&p->refs, 2);
    ++push_submitted;
    p->schedule_req = sched;
    struct wait_job *j = &p->job;
    j->req = req;
    j->cb = sv_obj(id);
    if (n) {
        j->ids = malloc(n * sizeof *j->ids);
        j->bufs = malloc(n * sizeof *j->bufs);
        if (!j->ids || !j->bufs) _exit(2);
        pthread_mutex_lock(&buf_mu);
        for (uint64_t i = 0; i < n; ++i) {
            uint64_t b = sv_u64(&m);
            struct sbuf *s = b < nobj ? sbufs[b] : NULL;
            if (!s || !s->mem || s->shared || s->released) _exit(2);
            ++s->refs; j->ids[i] = b; j->bufs[i] = s;
        }
        pthread_mutex_unlock(&buf_mu);
        j->nb = n;
    }
    if (!j->cb) goto refused;
    pthread_mutex_lock(&wait_mu);
    j->next = cb_waits; cb_waits = j;
    pthread_mutex_unlock(&wait_mu);
    if (sched) {
        atomic_fetch_add(&p->refs, 1);
        if (!xm2v_command_buffer_add_scheduled_handler(j->cb, pushed_schedule, p, push_drop)) goto refused;
    }
    atomic_fetch_add(&p->refs, 1);
    if (!xm2v_command_buffer_add_completed_handler(j->cb, pushed_terminal, p, dropped_terminal)) goto refused;
    if (!xm2v_command_buffer_commit(j->cb)) {
        // Enqueued failures retire in queue order. An early refusal never
        // invokes the completed handler and cannot be submitted again.
        if (xm2v_command_buffer_status(j->cb) < 2) goto refused;
        sv_fail(OP_xm2v_command_buffer_commit);
    }
    push_drop(p);
    return;
refused:
    sv_fail(OP_xm2v_command_buffer_commit);
    // Never hand an unsubmitted command to an explicit scheduled wait.
    // put_cb() cooperates with the sender even on synchronous refusal.
    const char *last = xm2v_last_error();
    char *why = strdup(last && *last ? last : "command rejected before submission");
    if (!why) _exit(2);
    if (j->cb) { sv_set(id, NULL); put_cb(j->cb, NULL); }
    post_push(p, true, why);
    push_drop(p);
}
#endif
static void notified(void *ctx, uint64_t value) { uint64_t d[2] = { (uint64_t)(uintptr_t)ctx, value }; sv_answer(XR_CALLBACK, d, sizeof d); }
static Xm2vFunction **fn_list(uint8_t **m, uint32_t *n) {	// the caller's to free
    *n = (uint32_t)sv_count(m, 8);
    Xm2vFunction **f = calloc((size_t)*n + 1, sizeof *f);
    for (uint32_t i = 0; i < *n; i++) f[i] = sv_obj(sv_u64(m));
    return f;
}
static void *stats_thread(void *unused) {
    (void)unused;
    for (;;) {
        sleep(10);
        fprintf(stderr, "[%d] %lu messages, %lu bytes in, %lu answers:", getpid(), st_msgs, st_bytes, st_answers);
        for (int k = 0; k < 12; k++) { int best = 0; for (int i = 1; i < OP_COUNT; i++) if (st_op[i] > st_op[best]) best = i; if (!st_op[best]) break; fprintf(stderr, " %s %lu", op_names[best], st_op[best]); st_op[best] = 0; }
        if (st_whole) fprintf(stderr, "; read back %lu of %lu KB", st_changed >> 10, st_whole >> 10);
        fprintf(stderr, "\n"); st_msgs = st_bytes = st_answers = st_changed = st_whole = 0;
    }
    return 0;
}

// Zero means an absent attachment. Never turn a missing nonzero ID into
// an unbound slot. Only buffers have a separate server-side record.
static void *sv_render_ref(uint64_t id, bool buffer) {
    if (!id) return NULL;
    void *p = sv_obj(id);
    if (!p || (sbufs[id] != NULL) != buffer || (buffer && sbufs[id]->buf != p)) {
        sv_bad = true;
        return NULL;
    }
    return p;
}

// Only the runtime knows when the final command and all derived textures
// have retired. sbuf_unref drops the API handle but never unmaps its pages.
static void sv_unmap_shared(void *ptr, uint64_t len, void *ctx) {
    if (munmap(ptr, len)) _exit(2);
    if (getenv("YUDI_M2V_TRACE"))
        fprintf(stderr, "shared unmap token=%lu len=%lu\n", (unsigned long)(uintptr_t)ctx, (unsigned long)len);
}

#ifdef XR_RING
// Optional suffix on OP_BUFFER_SHARED. The descriptor is copied once before
// checking or importing anything. A successful token grants both objects.
struct sv_plane {
    uint64_t id, pitch;
    Xm2vTextureDesc desc;
};
_Static_assert(sizeof(struct sv_plane) == 12 * 8, "shared plane v1");
static bool sv_plane_valid(const struct sv_plane *p, uint64_t id, uint64_t len, uint64_t opts) {
    const Xm2vTextureDesc *d = &p->desc;
    return xr_ring_supports(command_ring, XR_CAP_SHARED_PLANE) &&
           p->id > 1 && p->id != id && p->id < SV_MAX_ID && !sv_obj(p->id) &&
           !opts && !(d->resource_options & 0xf0) && d->texture_type == 2 &&
           (d->pixel_format == 80 || d->pixel_format == 81) && d->depth == 1 &&
           d->mipmap_level_count == 1 && d->sample_count == 1 && d->array_length == 1 &&
           d->width && d->height && p->pitch && !(p->pitch & 3) &&
           d->width <= p->pitch / 4 && d->height <= len / p->pitch && d->height * p->pitch == len;
}
// Decoder-local totals for successful fused imports only. No shared clock
// assumption: host wall and guest intervals are reported independently.
static struct {
    unsigned long calls, grant, bind, create, reply, service, peak;
} plane_times;
static void report_plane(unsigned long now) {
    if (!plane_times.calls) return;
#define PT(name) ((unsigned long)atomic_load_explicit(&command_ring->plane_##name, memory_order_relaxed))
    fprintf(stderr, "m2v_plane pid=%d mono_us=%lu calls=%lu grant_us=%lu bind_us=%lu create_us=%lu reply_us=%lu service_us=%lu peak_us=%lu guest_calls=%lu guest_us=%lu lock_us=%lu map_us=%lu send_us=%lu rx_us=%lu wake_us=%lu reader_lock_us=%lu\n",
            getpid(), now, plane_times.calls, plane_times.grant, plane_times.bind, plane_times.create,
            plane_times.reply, plane_times.service, plane_times.peak,
            PT(calls), PT(us), PT(lock_us), PT(map_us), PT(send_us), PT(rx_us), PT(wake_us), PT(reader_lock_us));
#undef PT
}
#endif

static void sv_new_shared(uint64_t req, uint64_t id, uint64_t dev, uint64_t len, uint64_t opts, uint64_t token
#ifdef XR_RING
                          , const struct sv_plane *plane
#endif
) {
    if (!req || !id || id >= SV_MAX_ID || sv_obj(id) || dev != 1 || !sv_obj(dev) || !xr_shareable(len, opts)) {
        sv_answer_u64(req, 0);
        return;
    }
#ifdef XR_RING
    if (plane && !sv_plane_valid(plane, id, len, opts)) { sv_answer_u64(req, 0); return; }
    const bool timed = plane && trace;
    unsigned long start = timed ? now_us() : 0;
    Xm2vTexture *texture = NULL;
#endif
    struct sbuf *s = calloc(1, sizeof *s);
#ifdef XR_XNU_MAP
    void *base = NULL;
    if (!xr_map_eligible(len, opts) || !s) goto refused;
#ifdef XR_RING
    int fd = take_backing(token, len);
    unsigned long grant = timed ? now_us() : 0;
    s->buf = xr_bind_file(fd, sv_obj(dev), token, len, &base, &s->mapping);
    unsigned long bound = timed ? now_us() : 0;
    if (plane && s->buf) {
        texture = xm2v_buffer_new_iosurface_plane(s->buf, &plane->desc, 0, plane->pitch, false);
        if (!texture) {
            sv_fail(OP_xm2v_buffer_new_iosurface_plane);
            xm2v_buffer_release(s->buf);
            goto refused; // no object has been published yet
        }
    }
    unsigned long created = timed ? now_us() : 0;
#else
    s->buf = xr_maps_bind(session_maps, sv_obj(dev), token, len, &base);
#endif
    if (!s->buf) goto refused;
    s->mem = base;
#else
    (void)token;
    int backing = memfd_create("yudi-m2v", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    if (backing < 0 || !s || ftruncate(backing, (off_t)len) ||
        fcntl(backing, F_ADD_SEALS, XR_SEALS)) goto refused;
    s->mem = xr_map_descriptor(backing, len);
    if (s->mem == MAP_FAILED) goto refused;
    s->buf = xm2v_buffer_new_no_copy_dealloc(sv_obj(dev), s->mem, len, opts,
                                              sv_unmap_shared, (void *)(uintptr_t)req);
    if (!s->buf) {
        // A refusal never consumes the deallocator.
        munmap(s->mem, len);
        goto refused;
    }
#endif
    s->len = len;
    s->opts = opts;
    s->refs = 1;
    s->shared = true;
    if (getenv("YUDI_M2V_TRACE")) yudi_probe_backing(s->buf, token ? token : req);
    sv_set(id, s->buf);
    sbufs[id] = s;
#ifdef XR_RING
    if (texture) {
        sv_set(plane->id, texture);
        object_kind[plane->id] = K_Xm2vTexture;
    }
#endif
    if (getenv("YUDI_M2V_TRACE"))
        fprintf(stderr, "shared map token=%lu len=%lu\n", (unsigned long)(token ? token : req), (unsigned long)len);
#ifdef XR_XNU_MAP
#ifdef XR_RING
    unsigned long queued = timed ? now_us() : 0;
#endif
    sv_answer_u64(req, token);
#ifdef XR_RING
    if (timed) {
        unsigned long complete = now_us();
        ++plane_times.calls;
        plane_times.grant += grant - start;
        plane_times.bind += bound - grant;
        plane_times.create += created - bound;
        plane_times.reply += complete - queued;
        plane_times.service += complete - start;
        if (complete - start > plane_times.peak) plane_times.peak = complete - start;
    }
#endif
#else
    answer_parts(req, NULL, 0, NULL, 0, backing);
    close(backing);
#endif
    return;
refused:
#ifndef XR_XNU_MAP
    if (backing >= 0) close(backing);
#endif
    free(s);
    sv_answer_u64(req, 0);
}

#ifdef XR_RING
// Counters are cumulative. Only the decoder reads its own request counts.
// Worker replies are independent and never have to take a logging lock.
static void report_queries(uint32_t op, bool drain) {
    static uint64_t calls[OP_COUNT], last[OP_COUNT], hits[OP_COUNT], next;
    if (op < OP_COUNT) ++calls[op];
    uint64_t now = now_us();
    if (now < next && !drain) return;
    fprintf(stderr, "m2v_ring pid=%d mono_us=%lu published=%lu tx_direct=%lu consumed=%lu headers=%lu rx_direct=%lu direct_calls=%lu\n",
            getpid(), (unsigned long)now,
            (unsigned long)atomic_load_explicit(&command_ring->lane[0].producer, memory_order_acquire),
            (unsigned long)atomic_load_explicit(&command_ring->direct_tx, memory_order_relaxed),
            st_bytes, (unsigned long)header_bytes(st_msgs, render_compact), (unsigned long)direct_rx, (unsigned long)direct_calls);
    if (coop.enabled || coop.error)
        fprintf(stderr, "m2v_coop pid=%d raised=%lu restored=%lu bytes=%lu errno=%d\n",
                getpid(), coop.raised, coop.restored, coop.bytes, coop.error);
    if (render_runs)
        fprintf(stderr, "m2v_render pid=%d mono_us=%lu runs=%lu calls=%lu\n",
                getpid(), (unsigned long)now, (unsigned long)render_runs, (unsigned long)render_calls);
    if (render8_enabled)
        fprintf(stderr, "m2v_render8 pid=%d mono_us=%lu compact=%lu saved=%lu\n",
                getpid(), (unsigned long)now, (unsigned long)render_compact,
                (unsigned long)(render_compact * sizeof(struct xr_hdr)));
    report_plane(now);
    next = now + 2000000;
    if (push_submitted)
        fprintf(stderr, "m2v_push pid=%d mono_us=%lu submitted=%lu scheduled=%lu terminal=%lu\n",
                getpid(), (unsigned long)now, push_submitted,
                __atomic_load_n(&push_scheduled, __ATOMIC_RELAXED),
                __atomic_load_n(&push_terminal, __ATOMIC_RELAXED));
    for (unsigned i = 1; i < OP_COUNT; ++i) {
        struct xr_query_stats *q = &command_ring->facts.queries[i];
        uint64_t h = atomic_load_explicit(&q->local, memory_order_relaxed);
        if (!drain && last[i] == calls[i] && h == hits[i]) continue;
        if (calls[i] || h)
            fprintf(stderr, "m2v_query pid=%d mono_us=%lu op=%s requests=%lu local=%lu wait_us=%lu\n",
                    getpid(), (unsigned long)now, op_names[i], (unsigned long)calls[i], (unsigned long)h,
                    (unsigned long)atomic_load_explicit(&q->wait_us, memory_order_relaxed));
        last[i] = calls[i]; hits[i] = h;
    }
}
#endif
static void serve(void) {
    bool ready = false;
    trace = getenv("YUDI_M2V_TRACE") != NULL;
#ifdef XR_RING
    xr_coop_init(&coop, getenv("YUDI_M2V_TUNE"));
#endif
    unsigned long next_placement = 0;
    size_t cap = 0; uint8_t *msg = NULL;
    if (stats) { pthread_t t; pthread_create(&t, 0, stats_thread, 0); }
    for (;;) {
        struct xr_hdr h;
#ifdef XR_RING
        uint8_t *m = sv_front(&h, ready);
        result_kind = xr_result_kind(h.op);
#else
        rd(&h, sizeof h);
        uint8_t *m = NULL;
#endif
        if (h.len > XR_MAX_MSG) { fprintf(stderr, "[%d] a message of %llu bytes\n", getpid(), (unsigned long long)h.len); _exit(1); }
        if (!m) {
            if (h.len + 16 > cap) {
                free(msg);
                cap = (h.len + 4096 + 63) & ~63ull;
                msg = aligned_alloc(64, cap);
                if (!msg) { fprintf(stderr, "[%d] a message of %lu bytes\n", getpid(), (unsigned long)h.len); _exit(1); }
            }
            rd(msg, h.len); memset(msg + h.len, 0, 8);
            m = msg;
        }
        uint8_t *end = m + h.len;
        sv_end = end; sv_bad = false;
        st_msgs++; if (h.op < OP_COUNT) st_op[h.op]++;
        if (!ready && (h.op != OP_xm2v_device_open || h.len != 16 || !h.req)) _exit(2);
        bool sync = trace && h.req && h.op != OP_xm2v_command_buffer_wait_until_scheduled &&
                    h.op != OP_xm2v_command_buffer_wait_until_completed && h.op != OP_xm2v_shared_event_wait_until;
        unsigned long start = sync ? now_us() : 0;
        bool drain = false;
        switch (h.op) {
#ifdef XR_RING
        case XR_COMMIT_NOTIFY:
            sync = false; // subscription, not a synchronous query
            commit_notify(h.req, m);
            break;
        case XR_DRAIN:
            if (h.len || !h.req) _exit(2);
            drain = true;
            if (mirror_bound) {
                if (!yudi_host_recovery_mirror(sv_obj(1), NULL)) _exit(2);
                mirror_bound = false;
            }
            if (trace) yudi_probe_placement(sv_obj(1), false);
            if (trace)
                fprintf(stderr, "ring drain token=%lu ops=%lu bytes=%lu answers=%lu failures=%lu\\n",
                        (unsigned long)command_ring->token, st_msgs, st_bytes, st_answers, st_fail);
            sv_answer_u64(h.req, st_fail ? 0 : command_ring->token);
            break;
#endif
        case OP_xm2v_device_open: {
            uint64_t nid = sv_u64(&m), ver = sv_u64(&m);
            if (ready || nid != 1) _exit(2);
            void *d = ver == XR_VERSION && !sv_bad ? xm2v_device_open(loader, icd, cache) : 0;
            if (!d) fprintf(stderr, "[%d] device_open (client version %lu): %s\n", getpid(), (unsigned long)ver, ver == XR_VERSION ? xm2v_last_error() : "version");
            // Test control: compare the first frame against a settled device.
            // Never wait on this probe during ordinary allocation or rendering.
            if (d && getenv("YUDI_M2V_SETTLE") && !yudi_probe_placement(d, true)) _exit(3);
#ifdef XR_RING
            if (d) publish_device(d, trace);
            uint64_t opened = d ? XR_NOTIFY_OPEN : 0;
#else
            uint64_t opened = d != NULL;
#endif
            sv_set(nid, d); sv_answer_u64(h.req, opened);
            if (!d) _exit(2);
            ready = true;
            break; }
        case OP_xm2v_last_error: { const char *e = xm2v_last_error(); sv_answer(h.req, e, e ? strlen(e) : 0); break; }
        case OP_xm2v_device_name: case OP_xm2v_library_function_name_at: case OP_xm2v_library_extern_function_name_at: {
            void *o = sv_obj(sv_u64(&m)); uint64_t i = sv_u64(&m); char s[1024]; size_t l = 0;
            if (o) l = h.op == OP_xm2v_device_name ? xm2v_device_name(o, s, sizeof s) : h.op == OP_xm2v_library_function_name_at ? xm2v_library_function_name_at(o, i, s, sizeof s) : xm2v_library_extern_function_name_at(o, i, s, sizeof s);
            sv_answer(h.req, s, l < sizeof s ? l : sizeof s - 1); break; }
        case OP_xm2v_device_max_threads_per_threadgroup: { uint64_t r[4] = { 0 }; void *o = sv_obj(sv_u64(&m)); r[0] = o && xm2v_device_max_threads_per_threadgroup(o, r + 1); sv_answer(h.req, r, sizeof r); break; }
        case OP_xm2v_pixel_format_is_ycbcr: sv_answer_u64(h.req, xm2v_pixel_format_is_ycbcr(sv_u64(&m))); break;
        case OP_xm2v_buffer_gpu_address: { void *o = sv_obj(sv_u64(&m)); sv_answer_u64(h.req, o ? xm2v_buffer_gpu_address(o) : 0); break; }
        case OP_xm2v_texture_gpu_resource_id: { void *o = sv_obj(sv_u64(&m)); sv_answer_u64(h.req, o ? xm2v_texture_gpu_resource_id(o) : 0); break; }
        case OP_xm2v_sampler_gpu_resource_id: { void *o = sv_obj(sv_u64(&m)); sv_answer_u64(h.req, o ? xm2v_sampler_gpu_resource_id(o) : 0); break; }

        case OP_BUFFER_SHARED: {
            uint64_t id = sv_u64(&m), dev = sv_u64(&m), len = sv_u64(&m), opts = sv_u64(&m);
            uint64_t token = 0;
#ifdef XR_XNU_MAP
            token = sv_u64(&m);
#endif
#ifdef XR_RING
            struct sv_plane plane;
            bool pair = sv_left(m) == sizeof plane;
            if (pair) memcpy(&plane, sv_blob(&m, sizeof plane), sizeof plane);
            if (sv_bad || sv_left(m) || !h.req) _exit(2);
            sv_new_shared(h.req, id, dev, len, opts, token, pair ? &plane : NULL);
#else
            if (sv_bad || sv_left(m) || !h.req) _exit(2);
            sv_new_shared(h.req, id, dev, len, opts, token);
#endif
            break; }
        case OP_xm2v_buffer_new: {
            uint64_t nid = sv_u64(&m), dev = sv_u64(&m), len = sv_u64(&m), opts = sv_u64(&m), aligned = sv_u64(&m), has = sv_u64(&m);
            void *d = sv_obj(dev);
            if (has && sv_left(m) < len) sv_bad = true;
            Xm2vBuffer *b = !d || sv_bad || nid >= SV_MAX_ID ? 0 : aligned ? xm2v_buffer_new_page_aligned(d, len, opts, has ? m : 0) : xm2v_buffer_new(d, len, opts, has ? m : 0);
            sv_set(nid, b);
            if (!b) { sv_fail(h.op); break; }
            struct sbuf *s = calloc(1, sizeof *s);
            s->buf = b; s->len = len; s->opts = opts; s->refs = 1; s->mem = ((opts >> 4) & 15) == 2 ? 0 : xm2v_buffer_contents(b);
            if (s->mem) {
                if (!has) memset(s->mem, 0, len);
                s->hash = malloc(pages(len) * 8);
                for (uint64_t i = 0, np = pages(len); i < np; i++) s->hash[i] = xr_hash(s->mem + i * XR_PAGE, page_len(s, i));
            }
            sbufs[nid] = s; break; }
        case OP_xm2v_buffer_release: {
            uint64_t id = sv_u64(&m); struct sbuf *s = id < nobj ? sbufs[id] : 0;
            if (!s) break;
            if (trace) {
                unsigned long now = now_us();
                if (now >= next_placement) {
                    yudi_probe_placement(sv_obj(1), false);
                    next_placement = now + 2000000;
                }
            }
#ifdef XR_RING
            if (s->mapping && !sv_bad && !h.req && sv_left(m) == 8 &&
                sv_u64(&m) == XR_WINDOW_RELEASE)
                xr_release_window(s->mapping, grants_fd);
#endif
            pthread_mutex_lock(&buf_mu); s->released = true; sbuf_unref(s); pthread_mutex_unlock(&buf_mu);
            sbufs[id] = 0; sv_set(id, 0); break; }
        case OP_BUFFER_WRITE: {
            uint64_t id = sv_u64(&m), off = sv_u64(&m), len = sv_u64(&m); struct sbuf *s = id < nobj ? sbufs[id] : 0;
            if (sv_bad || !s || s->shared || !s->mem || off > s->len || len > s->len - off || sv_left(m) < len) { sv_null(h.op, 0); break; }
            pthread_mutex_lock(&buf_mu);
            memcpy(s->mem + off, m, len);
            for (uint64_t p = off / XR_PAGE; p * XR_PAGE < off + len; p++) s->hash[p] = xr_hash(s->mem + p * XR_PAGE, page_len(s, p));
            pthread_mutex_unlock(&buf_mu);
            if (((s->opts >> 4) & 15) == 1) xm2v_buffer_did_modify_range(s->buf, off, len);
            break; }

        case OP_xm2v_texture_replace_region: {	// the region's rows packed (struct xr_lay), laid out for the bridge here
            uint64_t *a = sv_blob(&m, 104); void *t = sv_bad ? 0 : sv_obj(a[0]); struct xr_lay L;
            if (!t || !xr_layout(&L, a[9], a[10], a[5], a[6], a[11], a[12]) || sv_left(m) < L.packed) { sv_null(h.op, 0); break; }
            uint8_t *mem = L.mem == L.packed && xr_lay_dense(&L) ? m : calloc(1, L.mem + 8);
            if (!mem) { sv_null(h.op, 0); break; }
            if (mem != m) xr_lay_unpack(&L, mem, m);
            if (!xm2v_texture_replace_region(t, a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8], mem, a[9], a[10])) sv_fail(h.op);
            if (mem != m) free(mem);
            break; }
        case OP_xm2v_texture_get_bytes: {
            uint64_t *a = sv_blob(&m, 104); void *t = sv_bad ? 0 : sv_obj(a[0]); uint64_t ok = 0; struct xr_lay L;
            uint8_t *px = t && xr_layout(&L, a[1], a[2], a[7], a[8], a[11], a[12]) ? malloc(L.mem + 8) : 0;
            if (px) ok = xm2v_texture_get_bytes(t, px, a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8], a[9], a[10]);
            if (!ok) sv_fail(h.op);
            else if (L.rowlen) xr_lay_pack(&L, px, px);
            answer2(h.req, &ok, 8, px, ok ? L.packed : 0); free(px); break; }

        case OP_GET_BYTES_CHANGED: {	// the texture's bytes where they are not what the client says it has
            uint64_t *a = sv_blob(&m, 104); void *t = sv_bad ? 0 : sv_obj(a[0]); uint64_t ok = 0; struct xr_lay L;
            static uint8_t *px, *out; static uint64_t cap;
            if (!t || !xr_layout(&L, a[1], a[2], a[7], a[8], a[11], a[12]) || !L.packed || sv_left(m) < (L.packed + XR_PAGE - 1) / XR_PAGE * 8) { sv_null(h.op, 0); sv_answer(h.req, &ok, 8); break; }
            uint64_t n = L.packed, np = (n + XR_PAGE - 1) / XR_PAGE;
            if (L.mem > cap) { free(px); free(out); cap = L.mem; px = malloc(cap + 8); out = malloc(cap + (cap / XR_PAGE + 1) * 24 + 64); }
            if (px && out) ok = xm2v_texture_get_bytes(t, px, a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8], a[9], a[10]);
            if (!ok) { sv_fail(h.op); sv_answer(h.req, &ok, 8); break; }
            if (L.rowlen) xr_lay_pack(&L, px, px);
            uint64_t on = 0, run = ~0ull; const uint64_t *have = (const uint64_t *)m;
            for (uint64_t i = 0; i <= np; i++) {
                uint64_t l = i < np ? (n - i * XR_PAGE < XR_PAGE ? n - i * XR_PAGE : XR_PAGE) : 0;
                if (i < np && xr_hash(px + i * XR_PAGE, l) != have[i]) { if (run == ~0ull) run = i; continue; }
                if (run == ~0ull) continue;
                uint64_t rec[2] = { run * XR_PAGE, (i < np ? i * XR_PAGE : n) - run * XR_PAGE };
                memcpy(out + on, rec, 16); memcpy(out + on + 16, px + rec[0], rec[1]); memset(out + on + 16 + rec[1], 0, -rec[1] & 7);
                on += 16 + ((rec[1] + 7) & ~7ull); run = ~0ull;
            }
            st_changed += on; st_whole += n;
            answer2(h.req, &ok, 8, out, on); break; }

        case OP_xm2v_library_new_with_data: {
            uint64_t nid = sv_u64(&m); void *d = sv_obj(sv_u64(&m));
            void *l = d && !sv_bad ? xm2v_library_new_with_data(d, m, sv_left(m)) : 0;
            sv_set(nid, l); if (!l) sv_fail(h.op);
            sv_answer_u64(h.req, l != 0); break; }
        case OP_xm2v_library_new_function_with_descriptor: {
            uint64_t nid = sv_u64(&m); void *lib = sv_obj(sv_u64(&m)); uint64_t variant = sv_u64(&m), options = sv_u64(&m), count = sv_count(&m, 32);
            const char *name = sv_str(&m), *special = sv_str(&m);
            Xm2vConstant *c = calloc(count + 1, sizeof *c);
            for (uint64_t i = 0; i < count; i++) { c[i].data_type = sv_u64(&m); c[i].index = (uint32_t)sv_u64(&m); c[i].name = sv_str(&m); c[i].length = sv_u64(&m); c[i].bytes = sv_blob(&m, c[i].length); if (!c[i].bytes) sv_bad = true; }
            void *f = !lib || sv_bad ? 0 : variant == 0 ? xm2v_library_new_function_specialized(lib, name, c, count) :
                      variant == 1 ? xm2v_library_new_function_specialized_zero_rest(lib, name, c, count) :
                                     xm2v_library_new_function_with_descriptor(lib, name, special, c, count, options);
            free(c); sv_set(nid, f); if (!f) sv_fail(h.op);
            sv_answer_u64(h.req, f != 0); break; }
        case OP_xm2v_compute_pipeline_new_with_linked: {
            uint64_t nid = sv_u64(&m); void *d = sv_obj(sv_u64(&m)), *fn = sv_obj(sv_u64(&m)); uint32_t nl, np;
            Xm2vFunction **l = fn_list(&m, &nl), **p = fn_list(&m, &np);
            void *o = d && fn && !sv_bad ? xm2v_compute_pipeline_new_with_linked(d, fn, l, nl, p, np) : 0;
            free(l); free(p); sv_set(nid, o); if (!o) sv_fail(h.op);
            sv_answer_u64(h.req, o != 0); break; }
        case OP_xm2v_render_pipeline_new: {
            uint64_t nid = sv_u64(&m); void *d = sv_obj(sv_u64(&m));
            Xm2vRenderPipelineDesc *pd = sv_blob(&m, sizeof *pd);
            if (sv_bad) { sv_short(h.op); sv_set(nid, 0); sv_answer_u64(h.req, 0); break; }
            pd->vertex_function = sv_obj(sv_u64(&m)); pd->fragment_function = sv_obj(sv_u64(&m));
            Xm2vFunction **l0 = fn_list(&m, &pd->vertex_linked_function_count), **l1 = fn_list(&m, &pd->vertex_private_linked_function_count);
            Xm2vFunction **l2 = fn_list(&m, &pd->fragment_linked_function_count), **l3 = fn_list(&m, &pd->fragment_private_linked_function_count);
            pd->vertex_linked_functions = l0; pd->vertex_private_linked_functions = l1; pd->fragment_linked_functions = l2; pd->fragment_private_linked_functions = l3;
            pd->vertex_attribute_count = (uint32_t)sv_count(&m, sizeof(Xm2vVertexAttribute));
            pd->vertex_attributes = pd->vertex_attribute_count ? sv_blob(&m, pd->vertex_attribute_count * sizeof(Xm2vVertexAttribute)) : 0;
            pd->vertex_layout_count = (uint32_t)sv_count(&m, sizeof(Xm2vVertexLayout));
            pd->vertex_layouts = pd->vertex_layout_count ? sv_blob(&m, pd->vertex_layout_count * sizeof(Xm2vVertexLayout)) : 0;
            if (pd->color_attachment_count > 8) sv_bad = true;
            void *o = d && !sv_bad ? xm2v_render_pipeline_new(d, pd) : 0;
            free(l0); free(l1); free(l2); free(l3); sv_set(nid, o); if (!o) sv_fail(h.op);
            sv_answer_u64(h.req, o != 0); break; }

        case OP_xm2v_argument_encoder_set_argument_buffer: case OP_xm2v_argument_encoder_set_argument_buffer_array_element:
        case OP_xm2v_argument_encoder_set_buffer: case OP_xm2v_argument_encoder_set_texture: case OP_xm2v_argument_encoder_set_sampler:
        case OP_xm2v_argument_encoder_set_compute_pipeline: case OP_xm2v_argument_encoder_set_render_pipeline: {
            uint64_t eid = sv_u64(&m), a = sv_u64(&m), b = sv_u64(&m), c = sv_u64(&m), ok = 0; void *e = sv_obj(eid), *o = sv_obj(a);
            uint8_t *out = 0; size_t n = 0;
            if (e && (o || !a) && !sv_bad) {	// (a null handle unbinds, as the bridge takes it)
                uint64_t el = xm2v_argument_encoder_encoded_length(e);
                if (h.op == OP_xm2v_argument_encoder_set_argument_buffer && o) { sargs[eid].buf_id = a; sargs[eid].base = b; }
                if (h.op == OP_xm2v_argument_encoder_set_argument_buffer_array_element && o) { sargs[eid].buf_id = a; sargs[eid].base = b + c * el; }
                struct sbuf *s = sargs[eid].buf_id < nobj ? sbufs[sargs[eid].buf_id] : 0; uint64_t base = sargs[eid].base;
                bool span = s && !s->shared && s->mem && base <= s->len && el <= s->len - base;
                uint8_t *before = span ? malloc(el + 1) : 0;
                if (before) memcpy(before, s->mem + base, el);
                switch (h.op) {
                case OP_xm2v_argument_encoder_set_argument_buffer: ok = xm2v_argument_encoder_set_argument_buffer(e, o, b); break;
                case OP_xm2v_argument_encoder_set_argument_buffer_array_element: ok = xm2v_argument_encoder_set_argument_buffer_array_element(e, o, b, c); break;
                case OP_xm2v_argument_encoder_set_buffer: ok = xm2v_argument_encoder_set_buffer(e, o, b, (uint32_t)c); break;
                case OP_xm2v_argument_encoder_set_texture: ok = xm2v_argument_encoder_set_texture(e, o, (uint32_t)b); break;
                case OP_xm2v_argument_encoder_set_sampler: ok = xm2v_argument_encoder_set_sampler(e, o, (uint32_t)b); break;
                case OP_xm2v_argument_encoder_set_compute_pipeline: ok = xm2v_argument_encoder_set_compute_pipeline(e, o, (uint32_t)b); break;
                default: ok = xm2v_argument_encoder_set_render_pipeline(e, o, (uint32_t)b); break;
                }
                if (before) {	// what the call wrote, by byte: the client has the rest of these pages
                    out = malloc(el * 4 + 64);
                    for (uint64_t i = 0; i < el; ) {
                        if (before[i] == s->mem[base + i]) { i++; continue; }
                        uint64_t j = i; while (j < el && (before[j] != s->mem[base + j] || (j + 8 < el && memcmp(before + j, s->mem + base + j, 8)))) j++;
                        uint64_t rec[3] = { sargs[eid].buf_id, base + i, j - i };
                        memcpy(out + n, rec, 24); memcpy(out + n + 24, s->mem + base + i, j - i); memset(out + n + 24 + (j - i), 0, -(j - i) & 7);
                        n += 24 + ((j - i + 7) & ~7ull); i = j;
                    }
                    free(before);
                }
            }
            if (!ok) sv_fail(h.op);
            answer2(h.req, &ok, 8, out, n); free(out); break; }
        case OP_xm2v_argument_encoder_constant_data: {
            uint64_t eid = sv_u64(&m), index = sv_u64(&m), r = 0; void *e = sv_obj(eid);
            struct sbuf *s = e && sargs[eid].buf_id < nobj ? sbufs[sargs[eid].buf_id] : 0;
            uint8_t *p = s && s->mem && !sv_bad ? xm2v_argument_encoder_constant_data(e, (uint32_t)index) : 0;
            if (p && p >= s->mem && p < s->mem + s->len) r = (uint64_t)(p - s->mem) + 1;
            sv_answer_u64(h.req, r); break; }

        case OP_xm2v_command_buffer_new: { uint64_t nid = sv_u64(&m); void *q = sv_obj(sv_u64(&m)); void *o = q && !sv_bad ? xm2v_command_buffer_new(q) : 0; sv_set(nid, o); if (!o) sv_fail(h.op); break; }
        case OP_xm2v_command_buffer_release: { uint64_t id = sv_u64(&m); void *o = sv_obj(id); sv_set(id, 0); if (o) put_cb(o, NULL); break; }
        case OP_xm2v_command_buffer_commit: { void *o = sv_obj(sv_u64(&m)); if (!o) sv_null(h.op, 0); else if (!xm2v_command_buffer_commit(o)) sv_fail(h.op); break; }
        case OP_xm2v_command_buffer_status: {
            void *o = sv_obj(sv_u64(&m)); uint64_t n = sv_count(&m, 8), nb = 0;
            if (!o || sv_bad) { uint64_t r[2] = { 5, 0 }; sv_answer(h.req, r, 16); break; }
            uint64_t *ids = malloc((n + 1) * 8); struct sbuf **bufs = malloc((n + 1) * sizeof *bufs);
            pthread_mutex_lock(&buf_mu);
            for (uint64_t i = 0; i < n; i++) { uint64_t id = sv_u64(&m); struct sbuf *b = id < nobj ? sbufs[id] : 0; if (b && b->mem && !b->shared) { b->refs++; ids[nb] = id; bufs[nb++] = b; } }
            pthread_mutex_unlock(&buf_mu);
            answer_status(h.req, o, ids, bufs, nb);
            free(ids); free(bufs); break; }
        case OP_xm2v_command_buffer_wait_until_completed: {
            struct wait_job *j = calloc(1, sizeof *j);
            j->req = h.req; j->cb = sv_obj(sv_u64(&m)); j->timeout = sv_u64(&m); uint64_t n = sv_count(&m, 8);
            if (!j->cb || sv_bad) { uint64_t r[2] = { 5, 0 }; sv_answer(h.req, r, 16); free(j); break; }
            j->ids = malloc((n + 1) * 8); j->bufs = malloc((n + 1) * sizeof *j->bufs);
            pthread_mutex_lock(&buf_mu);
            for (uint64_t i = 0; i < n; i++) { uint64_t id = sv_u64(&m); struct sbuf *s = id < nobj ? sbufs[id] : 0; if (s && s->mem && !s->shared) { s->refs++; j->ids[j->nb] = id; j->bufs[j->nb++] = s; } }
            pthread_mutex_unlock(&buf_mu);
            start_wait(j); break; }
        case OP_xm2v_shared_event_wait_until: {
            struct wait_job *j = calloc(1, sizeof *j);
            j->req = h.req; j->ev = sv_obj(sv_u64(&m)); j->value = sv_u64(&m); j->timeout = sv_u64(&m);
            if (!j->ev || sv_bad) { sv_answer_u64(h.req, 0); free(j); break; }
            start_wait(j); break; }
        case OP_xm2v_shared_event_notify: {
            void *ev = sv_obj(sv_u64(&m)); uint64_t value = sv_u64(&m), token = sv_u64(&m);
            if (!ev || sv_bad || !xm2v_shared_event_notify(ev, value, notified, (void *)(uintptr_t)token)) sv_fail(h.op);
            break; }

        case OP_xm2v_render_encoder_new: case OP_xm2v_render_encoder_new_with_target: {
            uint64_t nid = sv_u64(&m);
            Xm2vCommandBuffer *cb = sv_render_ref(sv_u64(&m), false);
            uint64_t n = sv_u64(&m);
            if (sv_bad || !cb || !nid || nid >= SV_MAX_ID || sv_obj(nid) || n > 8) { sv_null(h.op, 0); break; }
            Xm2vRenderPassDesc d = { .color_attachment_count = (uint32_t)n };
            for (uint32_t i = 0; i < n; ++i) {
                Xm2vRenderPassColorAttachment *a = &d.color_attachments[i];
                a->texture = sv_render_ref(sv_u64(&m), false);
                if (!a->texture) continue;
                a->level = sv_u64(&m); a->slice = sv_u64(&m);
                a->load_action = sv_u64(&m); a->store_action = sv_u64(&m);
                a->clear_r = sv_f64(&m); a->clear_g = sv_f64(&m);
                a->clear_b = sv_f64(&m); a->clear_a = sv_f64(&m);
            }
            d.depth_texture = sv_render_ref(sv_u64(&m), false);
            if (d.depth_texture) {
                d.depth_load_action = sv_u64(&m); d.depth_store_action = sv_u64(&m); d.clear_depth = sv_f64(&m);
            }
            d.stencil_texture = sv_render_ref(sv_u64(&m), false);
            if (d.stencil_texture) {
                d.stencil_load_action = sv_u64(&m); d.stencil_store_action = sv_u64(&m);
                uint64_t clear = sv_u64(&m);
                if (clear > UINT32_MAX) sv_bad = true;
                d.clear_stencil = (uint32_t)clear;
            }
            d.visibility_result_buffer = sv_render_ref(sv_u64(&m), true);
            const bool target = h.op == OP_xm2v_render_encoder_new_with_target;
            uint64_t width = 0, height = 0, layers = 0, samples = 0;
            if (target) {
                width = sv_u64(&m); height = sv_u64(&m); layers = sv_u64(&m); samples = sv_u64(&m);
            }
            if (sv_bad || sv_left(m)) { sv_short(h.op); break; }
            void *o = target ? xm2v_render_encoder_new_with_target(cb, &d, width, height, layers, samples)
                             : xm2v_render_encoder_new(cb, &d);
            sv_set(nid, o); if (!o) sv_fail(h.op);
            break; }
        case OP_xm2v_render_encoder_memory_barrier_resources: {
            Xm2vRenderEncoder *enc = sv_render_ref(sv_u64(&m), false);
            uint64_t after = sv_u64(&m), before = sv_u64(&m), n = sv_count(&m, 16);
            Xm2vRenderBarrierResource local[16], *r = local;
            if (sv_bad || !enc || sv_left(m) != n * 16 || n > SIZE_MAX / sizeof *r) { sv_short(h.op); break; }
            if (n > 16 && !(r = malloc(n * sizeof *r))) { sv_fail(h.op); break; }
            for (size_t i = 0; i < n; ++i) {
                uint64_t b = sv_u64(&m), t = sv_u64(&m);
                if (!!b == !!t) { sv_bad = true; break; }
                r[i].buffer = sv_render_ref(b, true);
                r[i].texture = sv_render_ref(t, false);
                if (sv_bad) break;
            }
            if (sv_bad) sv_null(h.op, 1);
            else if (!xm2v_render_encoder_memory_barrier_resources(enc, n ? r : NULL, n, after, before)) sv_fail(h.op);
            if (r != local) free(r);
            break; }
        case OP_xm2v_render_encoder_set_viewports: case OP_xm2v_render_encoder_set_scissor_rects: {
            void *e = sv_obj(sv_u64(&m));
            uint64_t n = sv_count(&m, h.op == OP_xm2v_render_encoder_set_viewports ? sizeof(Xm2vViewport) : sizeof(Xm2vScissorRect));
            if (sv_bad || !e) { sv_null(h.op, 0); break; }
            if (!(h.op == OP_xm2v_render_encoder_set_viewports ? xm2v_render_encoder_set_viewports(e, (void *)m, n)
                                                               : xm2v_render_encoder_set_scissor_rects(e, (void *)m, n))) sv_fail(h.op);
            break; }
        case OP_xm2v_compute_encoder_set_bytes: case OP_xm2v_render_encoder_set_vertex_bytes: case OP_xm2v_render_encoder_set_fragment_bytes: {
            void *e = sv_obj(sv_u64(&m)); uint64_t index = sv_u64(&m), len = sv_u64(&m);
            if (sv_bad || !e || sv_left(m) < len) { sv_null(h.op, 0); break; }
            bool ok = h.op == OP_xm2v_compute_encoder_set_bytes ? xm2v_compute_encoder_set_bytes(e, m, len, (uint32_t)index) :
                      h.op == OP_xm2v_render_encoder_set_vertex_bytes ? xm2v_render_encoder_set_vertex_bytes(e, m, len, (uint32_t)index) :
                                                                        xm2v_render_encoder_set_fragment_bytes(e, m, len, (uint32_t)index);
            if (!ok) sv_fail(h.op);
            break; }

#include "gen_server.inc"
        default:
            fprintf(stderr, "[%d] message %u is not a call\n", getpid(), h.op);
            if (h.req) sv_answer_u64(h.req, 0);
        }
#ifdef XR_RING
        // Invalid handles can break out before the generated unpin.
        sv_unpin();
#endif
        if (sync) trace_sync(SYNC_CALL, h.op, start, drain);
#ifdef XR_RING
        if (trace && h.req) report_queries(h.op, drain);
#endif
    }
}

#ifdef XR_RING
void xr_render(struct xr_ring *r, int grant_socket, char **args) {
    command_ring = r;
    grants_fd = grant_socket;
    loader = args[0]; icd = args[1]; cache = args[2];
    serve();
    _exit(0);
}
#else
int main(int argc, char **argv) {
    if (argc != 4 || (fd = xr_local_fd()) < 0) {
        fprintf(stderr, "usage: XM2V_LOCAL_FD=... %s LOADER ICD_JSON CACHE_DIR\n", argv[0]);
        return 2;
    }
    loader = argv[1]; icd = argv[2]; cache = argv[3];
#ifdef XR_MAP_TEST
    if (!(session_maps = xr_test_start())) return 2;
#endif
    stats = getenv("XM2V_STATS") != 0;
    serve();
    return 0;
}
#endif
