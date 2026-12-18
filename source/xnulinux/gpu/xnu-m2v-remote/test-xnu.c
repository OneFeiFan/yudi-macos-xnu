// SPDX-License-Identifier: GPL-2.0-or-later
// Linux-only IOKit / DMA16 stand-in. This second socket is the test kernel,
// not the M2V stream. Never link it into a device build.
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
    return fd >= 3 && !getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &len) &&
           kind == SOCK_SEQPACKET ? fd : -1;
}

#ifdef XR_TEST_HOST
static int current = -1;
int xr_test_alloc(int heap, size_t size) {
    int fd = memfd_create("model-xnu", MFD_ALLOW_SEALING | MFD_CLOEXEC);
    if (fd < 0) return -errno;
    if (ftruncate(fd, size) || fcntl(fd, F_ADD_SEALS, XR_SEALS)) {
        int error = errno; close(fd); return -error;
    }
    return fd;
}
int xr_test_translate(int hc, int fd, size_t size, uint64_t *pages) {
    for (size_t i = 0; i < size / 4096; i++) pages[i] = 0x10000 + i * 4096;
    current = fd;
    return 0;
}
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
    struct xr_maps *s = xr_maps_open(TEST_OWNER, 0, 1);
    pthread_t t;
    if (!s || pthread_create(&t, NULL, model, s)) { xr_maps_close(s); return NULL; }
    pthread_detach(t);
    return s;
}
#else
uint32_t xr_guest_connection(void) { return TEST_OWNER; }
// Keep the alignment and slot teardown order of the 16 KiB guest.
static struct { void *base; uint64_t id, size; } slots[16];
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
    if (conn != TEST_OWNER || fd < 0 || !in) return -1;
    struct xnudrm_hdr h = { .magic = XNUDRM_MAGIC, .arg0 = in[0] };
    unsigned i = 0;
    if (selector == 1 && count == 2 && out && n && *n == 2) {
        while (i < 16 && slots[i].base) ++i;
        if (i == 16) return -1;
        h.op = XNUDRM_MAP; h.arg1 = in[1];
    } else if (selector == 2 && count == 1 && !out && !n) {
        while (i < 16 && slots[i].id != in[0]) ++i;
        if (i == 16 || munmap(slots[i].base, slots[i].size)) return -1;
        memset(&slots[i], 0, sizeof slots[i]);
        h.op = XNUDRM_UNMAP;
    } else return -1;
    if (send(fd, &h, sizeof h, MSG_NOSIGNAL) != sizeof h ||
        recv(fd, &h, sizeof h, 0) != sizeof h || h.status) return -1;
    if (selector == 2) {
        fprintf(stderr, "guest unmap token=%lu\n", (unsigned long)in[0]);
        return 0;
    }
    int backing = xr_receive_descriptor(fd);
    if (backing < 0) return -1;
    void *p = model_map(backing, in[1]);
    close(backing);
    if (!p) return -1;
    slots[i].base = p; slots[i].size = in[1]; slots[i].id = h.arg0;
    out[0] = (uintptr_t)p; out[1] = h.arg0;
    fprintf(stderr, "guest map token=%lu bytes=%lu\n", (unsigned long)out[1], (unsigned long)in[1]);
    return 0;
}
#endif
