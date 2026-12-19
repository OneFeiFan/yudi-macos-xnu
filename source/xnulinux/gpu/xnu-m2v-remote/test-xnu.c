// SPDX-License-Identifier: GPL-2.0-or-later
// Linux-only IOKit / DMA16 stand-in. XR_MODEL_FD stands for the test kernel.
// In ring mode it is the only socket. Never link it into a device build.
#define _GNU_SOURCE
#ifndef XR_MAP_TEST
#error test only
#endif
#include "xnu-map.h"
#include "shared_fd.h"
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>

enum { TEST_OWNER = 17 };
static int channel(void) {
    const char *name = getenv("XR_MODEL_FD");
    if (!name) return -1;
    int fd = atoi(name), kind;
    socklen_t len = sizeof kind;
    struct sockaddr_storage peer;
    socklen_t n = sizeof peer;
    return fd >= 3 && !getpeername(fd, (struct sockaddr *)&peer, &n) &&
           peer.ss_family == AF_UNIX && !getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &len) &&
           kind == SOCK_SEQPACKET ? fd : -1;
}

#ifdef XR_RING
// Deliberately out of physical order and never contiguous, including between
// consecutive 16 KiB groups. The model only ever maps a normal memfd.
static uint64_t model_frame(size_t i) {
    static const unsigned offset[] = { 9, 1, 12, 4 };
    return 0x10000 + 0x10000 * (i / 4) + 4096 * offset[i % 4];
}
static bool scatter_enabled(void) {
    const char *mode = getenv("XR_TEST_SCATTER");
    return mode && !strcmp(mode, "1");
}
#endif

#ifdef XR_TEST_HOST
static int current = -1;
#ifdef XR_RING
static bool scattered;
#endif
int xr_test_alloc(int heap, size_t size) {
#ifdef XR_RING
    // The serial dispatcher allocates and translates one slot at a time.
    // Its test system heap is 0. DMA16 uses the model channel (fd >= 3).
    scattered = heap == 0 && scatter_enabled();
#endif
    int fd = memfd_create("model-xnu", MFD_ALLOW_SEALING | MFD_CLOEXEC);
    if (fd < 0) return -errno;
    if (ftruncate(fd, size) || fcntl(fd, F_ADD_SEALS, XR_SEALS)) {
        int error = errno; close(fd); return -error;
    }
    return fd;
}
int xr_test_translate(int hc, int fd, size_t size, uint64_t *pages) {
    for (size_t i = 0; i < size / 4096; i++) {
        pages[i] = 0x10000 + i * 4096;
#ifdef XR_RING
        if (scattered) pages[i] = model_frame(i);
#endif
    }
    current = fd;
    return 0;
}
#ifdef XR_RING
int xr_test_channel(void) { return channel(); }
int xr_test_current_fd(void) { return current; } // borrowed until the dispatcher drops the slot
void xr_test_released(uint64_t token, size_t size) {
    fprintf(stderr, "slot released token=%lu len=%zu\n", (unsigned long)token, size);
}
#else
void xr_test_released(uint64_t token, size_t size) {
    fprintf(stderr, "shared unmap token=%lu len=%zu\n", (unsigned long)token, size);
}
static void *model(void *arg) {
    int fd = channel();
    struct xnudrm_hdr h;
    while (recv(fd, &h, sizeof h, 0) == sizeof h) {
        struct xnudrm_range range;
        h.client = TEST_OWNER;
        current = -1;
        int rc = xr_maps_dispatch(arg, &h, &range, 1);
        if (send(fd, &h, sizeof h, MSG_NOSIGNAL) != sizeof h) _exit(2);
        if (!rc && h.op == XNUDRM_MAP && (current < 0 || xr_send_descriptor(fd, current))) _exit(2);
    }
    return NULL; // process-scoped model, no concurrent close with the worker
}
struct xr_maps *xr_test_start(void) {
    if (channel() < 0) return NULL;
    struct xr_maps *s = xr_maps_open(TEST_OWNER, 0, -1, 1);
    pthread_t t;
    if (!s || pthread_create(&t, NULL, model, s)) { xr_maps_close(s); return NULL; }
    pthread_detach(t);
    return s;
}
#endif
#else
// Keep the alignment and slot teardown order of the 16 KiB guest.
static struct { void *base; uint64_t id, size; bool ring; } slots[16];
#ifdef XR_RING
static uint32_t owner;
static uint64_t sequence;

// Match the FKI envelope, including its sequence word and every MAP range.
// A valid 16 KiB guest mapping need not have a single physical extent.
static int model_call(int fd, struct xnudrm_hdr *h) {
    struct frame { uint64_t seq; struct xnudrm_hdr header; };
    _Static_assert(sizeof(struct frame) == 48, "FKI model header");
    struct frame request = { ++sequence, *h };
    bool scatter = h->op == XNUDRM_MAP && scatter_enabled();
    size_t ranges = h->op == XNUDRM_MAP ? (scatter ? h->arg1 / 4096 : 1) : 0;
    if (ranges > XR_MAP_MAX / 4096) return -1;
    struct reply { struct frame envelope; struct xnudrm_range range[]; };
    size_t expected = sizeof(struct reply) + ranges * sizeof(struct xnudrm_range);
    struct reply *response = malloc(expected);
    if (!response) return -1;
    int rc = -1;
    ssize_t sent, got;
    do sent = send(fd, &request, sizeof request, MSG_NOSIGNAL); while (sent < 0 && errno == EINTR);
    if (sent != sizeof request) goto done;
    do got = recv(fd, response, expected, MSG_TRUNC); while (got < 0 && errno == EINTR);
    if (got != (ssize_t)expected) goto done;
    const struct xnudrm_hdr *r = &response->envelope.header;
    if (response->envelope.seq != request.seq || r->magic != XNUDRM_MAGIC || r->op != h->op ||
        !r->client || (h->op != XNUDRM_OPEN && r->client != h->client) ||
        r->payload_len != expected - sizeof request || r->status || r->pad) goto done;
    if (h->op == XNUDRM_MAP) {
        if (!r->arg0 || !ranges || r->arg1 != h->arg1) goto done;
        for (size_t i = 0; i < ranges; ++i) {
            const struct xnudrm_range *piece = &response->range[i];
            if (piece->pa != (scatter ? model_frame(i) : 0x10000) ||
                piece->len != (scatter ? 4096 : h->arg1)) goto done;
        }
    }
    *h = *r;
    rc = 0;
done:
    free(response);
    return rc;
}

uint32_t xr_test_open(void) {
    int fd = channel();
    struct xnudrm_hdr h = { .magic = XNUDRM_MAGIC, .op = XNUDRM_OPEN,
        .arg0 = XNUDRM_VERSION, .arg1 = XNUDRM_OPEN_ALIAS_16K };
    if (owner || fd < 0 || model_call(fd, &h)) return 0;
    owner = h.client;
    return owner;
}

void xr_test_close(uint32_t conn) {
    if (!owner || conn != owner) return;
    for (unsigned i = 0; i < 16; ++i) {
        if (slots[i].base) munmap(slots[i].base, slots[i].size);
        memset(&slots[i], 0, sizeof slots[i]);
    }
    struct xnudrm_hdr h = { .magic = XNUDRM_MAGIC, .op = XNUDRM_CLOSE, .client = owner };
    if (model_call(channel(), &h)) fprintf(stderr, "model CLOSE failed\n");
    owner = 0;
}
#else
uint32_t xr_guest_connection(void) { return TEST_OWNER; }
#endif
static void *model_map(int fd, size_t size) {
    void *p = mmap(NULL, size + XR_MAP_PAGE, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return NULL;
    size_t skip = -(uintptr_t)p & (XR_MAP_PAGE - 1);
    void *base = (char *)p + skip;
    // MAP_FIXED only over our own reserved anonymous range.
    if (mmap(base, size, PROT_READ | PROT_WRITE, MAP_FIXED | MAP_SHARED, fd, 0) == MAP_FAILED) {
        munmap(p, size + XR_MAP_PAGE);
        return NULL;
    }
    if (skip) munmap(p, skip);
    munmap((char *)base + size, XR_MAP_PAGE - skip);
    return base;
}
int xr_test_scalar(uint32_t conn, uint32_t selector, const uint64_t *in, uint32_t count,
                   uint64_t *out, uint32_t *n) {
    int fd = channel();
    if (fd < 0 || !in || !count) return -1;
    struct xnudrm_hdr h = { .magic = XNUDRM_MAGIC, .arg0 = in[0] };
    bool ring = false;
#ifdef XR_RING
    if (!owner || conn != owner) return -1;
    h.client = owner;
    ring = in[0] == XR_RING_MAP;
#else
    if (conn != TEST_OWNER) return -1;
#endif
    unsigned i = 0;
    if (selector == 1 && count == 2 && out && n && *n == 2) {
        while (i < 16 && slots[i].base) ++i;
        if (i == 16 || !in[1] || in[1] != xr_map_size(in[1])) return -1;
        h.op = XNUDRM_MAP; h.arg1 = in[1];
    } else if (selector == 2 && count == 1 && !out && !n) {
        while (i < 16 && slots[i].id != in[0]) ++i;
        if (i == 16 || !slots[i].base || munmap(slots[i].base, slots[i].size)) return -1;
        ring = slots[i].ring;
        memset(&slots[i], 0, sizeof slots[i]);
        h.op = XNUDRM_UNMAP;
    } else return -1;
#ifdef XR_RING
    if (model_call(fd, &h)) return -1;
#else
    if (send(fd, &h, sizeof h, MSG_NOSIGNAL) != sizeof h ||
        recv(fd, &h, sizeof h, 0) != sizeof h || h.status) return -1;
#endif
    if (selector == 2) {
        fprintf(stderr, "%s unmap token=%lu\n", ring ? "ring" : "guest", (unsigned long)in[0]);
        return 0;
    }
    int backing = xr_receive_descriptor(fd);
    if (backing < 0) return -1;
    void *p = model_map(backing, in[1]);
    close(backing);
    if (!p) return -1;
    slots[i].base = p; slots[i].size = in[1]; slots[i].id = h.arg0; slots[i].ring = ring;
    out[0] = (uintptr_t)p; out[1] = h.arg0;
    fprintf(stderr, "%s map token=%lu bytes=%lu\n", ring ? "ring" : "guest", (unsigned long)out[1], (unsigned long)in[1]);
    return 0;
}
#endif
