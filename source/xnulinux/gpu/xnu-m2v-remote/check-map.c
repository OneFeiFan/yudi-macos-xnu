// SPDX-License-Identifier: GPL-2.0-or-later
// Deterministic lifetime and failure tests. A fake DMA heap never yields a
// physical address, and the fake M2V callback can be delayed past CLOSE.
#define _GNU_SOURCE
#include "xnu-map.h"
#include "xnu_m2v.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
#include <stdint.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "check-map:%d: %s\n", __LINE__, #x); exit(1); } } while (0)
static int allocations, freed, failure, attempts, expected_heap = 6;
static Xm2vDeallocatorFn drop;
static void *arg, *mem;
static uint64_t len;
static Xm2vDevice *dev = (Xm2vDevice *)&allocations;

int xr_test_alloc(int heap, size_t bytes) {
    CHECK(heap == expected_heap);
    ++attempts;
    if (failure == 1) return -ENOMEM;
    int fd = memfd_create("model-dma", MFD_CLOEXEC);
    CHECK(fd >= 0 && !ftruncate(fd, bytes));
    ++allocations;
    return fd;
}
int xr_test_translate(int hc, int fd, size_t bytes, uint64_t *pages) {
    CHECK(hc == 7 && fd >= 0);
    if (failure == 2) return -EIO;
    for (unsigned i = 0; i < bytes / 4096; ++i)
        pages[i] = 0x10000 + 4096 * i + (i < 8 ? 0 : 0x8000);
    if (expected_heap == 8) {
        CHECK(bytes == 16384);
        pages[0] = 0x19000; pages[1] = 0x11000; pages[2] = 0x1c000; pages[3] = 0x14000;
        if (failure == 7) pages[1]++;             // unaligned middle frame
        if (failure == 8) pages[3] = 0;           // invalid last frame
        if (failure == 9) pages[3] = 1ull << 44;  // outside guest physical space
        if (failure == 10) pages[2] = 0x12000;    // merge only 1 and 2
    }
    if (failure == 3) pages[2] += 1; // invalid 4 KiB alignment
    if (failure == 4) pages[0] = 0;
    if (failure == 5) pages[0] = 1ull << 44;
    return 0;
}
void xr_test_released(uint64_t token, size_t size) {
    CHECK(size && size % XR_MAP_PAGE == 0);
    ++freed;
}
Xm2vBuffer *xm2v_buffer_new_no_copy_dealloc(Xm2vDevice *d, void *ptr, uint64_t n, uint64_t opts,
                                             Xm2vDeallocatorFn fn, void *ctx) {
    CHECK(d == dev && !opts && !drop);
    if (failure == 6) return NULL;
    drop = fn; arg = ctx; mem = ptr; len = n;
    return (Xm2vBuffer *)ptr;
}
static void retire(void) {
    CHECK(drop);
    drop(mem, len, arg);
    drop = NULL;
}
static struct xnudrm_range rg[2];
static struct xnudrm_hdr req(uint32_t op, uint32_t client, uint64_t a, uint64_t b) {
    return (struct xnudrm_hdr){ .magic = XNUDRM_MAGIC, .op = op, .client = client, .arg0 = a, .arg1 = b };
}
static int release(struct xr_maps *s, uint32_t client, uint64_t id) {
    struct xnudrm_hdr h = req(XNUDRM_UNMAP, client, id, 0);
    return xr_maps_dispatch(s, &h, NULL, 0);
}
static uint64_t create(struct xr_maps *s, uint64_t bytes, int cap, int expect) {
    struct xnudrm_hdr h = req(XNUDRM_MAP, 3, XR_ALLOCATE_MAP, bytes);
    CHECK(xr_maps_dispatch(s, &h, rg, cap) == expect && h.status == expect);
    if (expect) { CHECK(!h.payload_len); return 0; }
    CHECK(h.arg0 && !(uint32_t)h.arg0);
    CHECK(h.payload_len == (bytes <= 32768 ? 1 : 2)*sizeof(*rg));
    CHECK(rg[0].pa == 0x10000 && rg[0].len == (bytes < 32768 ? bytes : 32768));
    if (bytes > 32768) CHECK(rg[1].pa == 0x20000 && rg[1].len == bytes - 32768);
    return h.arg0;
}
static void check_scatter(void) {
    struct xr_maps *s = xr_maps_open(3,8,7);
    struct xnudrm_range out[4];
    CHECK(s && allocations == freed);
    expected_heap = 8;
    int before = attempts;
    struct xnudrm_hdr h = req(XNUDRM_MAP, 3, XR_ALLOCATE_MAP, 4096);
    CHECK(xr_maps_dispatch(s, &h, out, 4) == -EINVAL && !h.payload_len);
    h = req(XNUDRM_MAP, 4, XR_ALLOCATE_MAP, 16384);
    CHECK(xr_maps_dispatch(s, &h, out, 4) == -EINVAL && attempts == before);
    const int errors[] = { 1, 2, 7, 8, 9, 0 };
    for (unsigned i = 0; i < sizeof errors / sizeof *errors; ++i) {
        failure = errors[i];
        h = req(XNUDRM_MAP, 3, XR_ALLOCATE_MAP, 16384);
        int expected = !failure ? -E2BIG : failure == 1 ? -ENOMEM : failure == 2 ? -EIO : -EINVAL;
        CHECK(xr_maps_dispatch(s, &h, out, failure ? 4 : 3) == expected);
        CHECK(!h.payload_len && h.status == expected && allocations == freed);
        ++before;
        CHECK(attempts == before); // no retry or fallback to DMA16
    }
    h = req(XNUDRM_MAP, 3, XR_ALLOCATE_MAP, 16384);
    CHECK(!xr_maps_dispatch(s, &h, out, 4) && h.payload_len == 4*sizeof *out);
    CHECK(out[0].pa == 0x19000 && out[1].pa == 0x11000 && out[2].pa == 0x1c000 && out[3].pa == 0x14000);
    for (int i = 0; i < 4; ++i) CHECK(out[i].len == 4096);
    CHECK(release(s, 4, h.arg0) == -EINVAL && allocations == freed+1);
    CHECK(!release(s, 3, h.arg0) && allocations == freed);
    failure = 10;
    h = req(XNUDRM_MAP, 3, XR_ALLOCATE_MAP, 16384);
    CHECK(!xr_maps_dispatch(s, &h, out, 3) && h.payload_len == 3*sizeof *out);
    CHECK(out[0].pa == 0x19000 && out[0].len == 4096 && out[1].pa == 0x11000 &&
          out[1].len == 8192 && out[2].pa == 0x14000 && out[2].len == 4096);
    xr_maps_close(s); // also reclaim the unbound slot with no UNMAP
    CHECK(allocations == freed);
    failure = 0; expected_heap = 6;
    puts("PASS system heap: four disjoint frames, ordered coalescing, invalid frames, no fallback");
}
int main(void) {
    struct xr_maps *s = xr_maps_open(3,6,7), *other = xr_maps_open(4,6,7);
    CHECK(s && other && !xr_maps_open(0,6,7) && !xr_maps_open(3,-1,7) && !xr_maps_open(3,6,-1));
    CHECK(!xr_map_size(0) && !xr_map_size(UINT64_MAX) && !xr_map_size(XR_MAP_MAX+1ull));
    CHECK(xr_map_size(XR_MAP_MAX) == XR_MAP_MAX && xr_map_size(4096) == 16384);
    CHECK(xr_map_eligible(XR_MAP_MAX, 0) && !xr_map_eligible(XR_MAP_MAX+1ull,0));
    CHECK(!xr_map_eligible(16384, 16) && !xr_map_eligible(16384, 32) && !xr_map_eligible(0, 0));
    create(s, 0, 2, -EINVAL);
    create(s, 1, 2, -EINVAL);
    create(s, XR_MAP_MAX+1ull, 2, -EINVAL);
    struct xnudrm_hdr bad = req(XNUDRM_MAP, 3, 1, 16384);
    CHECK(xr_maps_dispatch(s, &bad, rg, 2) == -EINVAL);
    bad = req(XNUDRM_MAP, 4, XR_ALLOCATE_MAP, 16384);
    CHECK(xr_maps_dispatch(s, &bad, rg, 2) == -EINVAL && !allocations);
    for (failure = 1; failure <= 5; ++failure) {
        create(s, 16384, 2, failure == 1 ? -ENOMEM : failure == 2 ? -EIO : -EINVAL);
        CHECK(freed == allocations);
    }
    failure = 0;
    create(s, 49152, 1, -E2BIG);
    uint64_t id = create(s, 49152, 2, 0);
    void *p = NULL;
    CHECK(release(s, 4, id) == -EINVAL && release(other, 4, id) == -ENOENT);
    CHECK(!xr_maps_bind(other,dev,id,49152,&p) && !xr_maps_bind(s,dev,id,16384,&p));
    CHECK(xr_maps_bind(s, dev, id, 32769, &p) && len == 32769 && p == mem);
    CHECK(!xr_maps_bind(s, dev, id, 32769, &p));
    CHECK(!release(s, 3, id) && release(s, 3, id) == -ENOENT);
    CHECK(allocations == freed + 1);
    ((unsigned char *)p)[len-1] = 1; // XNU unmap before GPU release
    retire();
    CHECK(allocations == freed);
    uint64_t next = create(s, 16384, 2, 0);
    CHECK(next != id && !xr_maps_bind(s, dev, id, 16384, &p));
    CHECK(xr_maps_bind(s, dev, next, 4096, &p));
    retire();
    CHECK(allocations == freed + 1); // GPU release before XNU unmap
    CHECK(!release(s, 3, next) && freed == allocations);
    failure = 6;
    id = create(s, 16384, 2, 0);
    CHECK(!xr_maps_bind(s, dev, id, 16384, &p));
    CHECK(!release(s, 3, id) && allocations == freed);
    failure = 0;
    id = create(s, 16384, 2, 0);
    CHECK(xr_maps_bind(s, dev, id, 16384, &p));
    create(s, 16384, 2, 0);
    xr_maps_close(s);
    xr_maps_close(other);
    CHECK(allocations == freed + 1);
    retire();
    CHECK(allocations == freed);
    check_scatter();
    printf("PASS mappings=%d released=%d owners, sizes, 4K groups, range capacity, stale tokens, both release orders, late callback\n", allocations, freed);
}
