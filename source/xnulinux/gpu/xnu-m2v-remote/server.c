// SPDX-License-Identifier: GPL-2.0-or-later
// One rendering device per renderer. No listener.
// Calls are made in the order they arrive, on one thread; the two that wait for the GPU (wait_until_completed, a shared
// event's wait) run on a thread of their own, so that what they wait for can still arrive.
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

struct sbuf { Xm2vBuffer *buf; uint8_t *mem; uint64_t len, opts, *hash; int refs; bool released, shared; };	// what the client has of a buffer
struct sarg { uint64_t buf_id, base; };	// an argument encoder's argument buffer

#ifdef XR_RING
static struct xr_ring *command_ring;
static int grants_fd;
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
static bool stats;

#ifdef XR_RING
static void rd(void *p, size_t n) {
    if (!xr_ring_read(command_ring, false, p, n)) _exit(0);
    st_bytes += n;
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
static void sv_answer_u64(uint64_t req, uint64_t v) { sv_answer(req, &v, 8); }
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
static uint64_t sv_u64(uint8_t **m) { uint64_t v = 0; if (sv_left(*m) < 8) { sv_bad = true; return 0; } memcpy(&v, *m, 8); *m += 8; return v; }
static double sv_f64(uint8_t **m) { double v = 0; if (sv_left(*m) < 8) { sv_bad = true; return 0; } memcpy(&v, *m, 8); *m += 8; return v; }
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
        nobj = n;
    }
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
struct wait_job { uint64_t req, timeout, nb, *ids; struct sbuf **bufs; Xm2vCommandBuffer *cb; const Xm2vSharedEvent *ev; uint64_t value; };
static void *wait_thread(void *p) {
    struct wait_job *j = p;
    if (j->cb) { xm2v_command_buffer_wait_until_completed(j->cb, j->timeout); answer_status(j->req, j->cb, j->ids, j->bufs, j->nb); }
    else sv_answer_u64(j->req, xm2v_shared_event_wait_until(j->ev, j->value, j->timeout));
    free(j->ids); free(j->bufs); free(j);
    return 0;
}
static void start_wait(struct wait_job *j) {
    pthread_t t; pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, 256 << 10); pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    // Blocking this decoder can deadlock a wait on a command not decoded yet.
    if (pthread_create(&t, &a, wait_thread, j)) {
        fprintf(stderr, "wait worker unavailable: closing the connection\n");
        _exit(2);
    }
    pthread_attr_destroy(&a);
}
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

static void sv_new_shared(uint64_t req, uint64_t id, uint64_t dev, uint64_t len, uint64_t opts, uint64_t token) {
    if (!req || !id || id >= SV_MAX_ID || sv_obj(id) || dev != 1 || !sv_obj(dev) || !xr_shareable(len, opts)) {
        sv_answer_u64(req, 0);
        return;
    }
    struct sbuf *s = calloc(1, sizeof *s);
#ifdef XR_XNU_MAP
    void *base = NULL;
    if (!xr_map_eligible(len, opts) || !s) goto refused;
#ifdef XR_RING
    s->buf = xr_bind_file(take_backing(token, len), sv_obj(dev), token, len, &base);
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
    if (getenv("YUDI_M2V_TRACE"))
        fprintf(stderr, "shared map token=%lu len=%lu\n", (unsigned long)(token ? token : req), (unsigned long)len);
#ifdef XR_XNU_MAP
    sv_answer_u64(req, token);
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

static void serve(void) {
    bool ready = false;
    size_t cap = 1 << 20; uint8_t *msg = aligned_alloc(64, cap);
    if (stats) { pthread_t t; pthread_create(&t, 0, stats_thread, 0); }
    for (;;) {
        struct xr_hdr h; rd(&h, sizeof h);
        if (h.len > XR_MAX_MSG) { fprintf(stderr, "[%d] a message of %llu bytes\n", getpid(), (unsigned long long)h.len); _exit(1); }
        if (h.len + 16 > cap) { free(msg); cap = (h.len + 4096 + 63) & ~63ull; msg = aligned_alloc(64, cap); if (!msg) { fprintf(stderr, "[%d] a message of %lu bytes\n", getpid(), (unsigned long)h.len); _exit(1); } }
        rd(msg, h.len); memset(msg + h.len, 0, 8);
        uint8_t *m = msg, *end = msg + h.len;
        sv_end = end; sv_bad = false;
        st_msgs++; if (h.op < OP_COUNT) st_op[h.op]++;
        if (!ready && (h.op != OP_xm2v_device_open || h.len != 16 || !h.req)) _exit(2);
        switch (h.op) {
#ifdef XR_RING
        case XR_DRAIN:
            if (h.len || !h.req) _exit(2);
            if (getenv("YUDI_M2V_TRACE"))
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
            sv_set(nid, d); sv_answer_u64(h.req, d != 0);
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
            if (sv_bad || sv_left(m) || !h.req) _exit(2);
            sv_new_shared(h.req, id, dev, len, opts, token);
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
            if (getenv("YUDI_M2V_TRACE")) yudi_probe_placement(sv_obj(1), false);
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
        case OP_xm2v_command_buffer_release: { uint64_t id = sv_u64(&m); void *o = sv_obj(id); if (o) xm2v_command_buffer_release(o); sv_set(id, 0); break; }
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
