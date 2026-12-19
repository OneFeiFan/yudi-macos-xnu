// SPDX-License-Identifier: GPL-2.0-or-later
// The DMA-BUF owns its pages throughout XNU and GPU use. XLATE only
// looks up their physical addresses, it does not pin or copy the pages.
#define _GNU_SOURCE
#include "xnu-map.h"
#ifdef XR_RING
#include "ring.h"
#endif
#include "xnu_m2v.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/dma-heap.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#define HOST_PAGE 4096u
struct xnu_hostcall_xlate { uint64_t va, len, out, max; };
#define XNU_HOSTCALL_XLATE _IOWR('X', 1, struct xnu_hostcall_xlate)
_Static_assert(sizeof(struct xnudrm_range) == 16 && sizeof(struct xnudrm_hdr) == 40, "XnuDrm ABI");

struct backing {
    struct backing *next;
    uint64_t token;
    void *va;
    size_t size;
    int fd;
    bool bound;
#ifdef XR_RING
    uint64_t logical;
    bool ordinary, retired;
    _Atomic int notify;
#endif
#if defined(XR_MAP_TEST) && defined(XR_RING)
    bool renderer;
#endif
    atomic_uint refs; // one for the XNU slot, one for M2V until its deallocator
};
struct xr_maps {
    uint32_t owner;
    int heap, system_heap, hc;
    pthread_mutex_t lock;
    struct backing *head;
#ifdef XR_RING
    struct backing *control; // retained past UNMAP until the worker exits
#endif
};
#ifdef XR_RING
#include "xr-window-host.h"
#endif
#ifdef XR_MAP_TEST
extern int xr_test_alloc(int heap, size_t size);
extern int xr_test_translate(int hc, int fd, size_t size, uint64_t *frames);
extern void xr_test_released(uint64_t token, size_t size);
#define allocate xr_test_alloc
#define translate xr_test_translate
#else
extern Xm2vBuffer *yudi_host_buffer_dma16(Xm2vDevice *, void *, uint64_t, int, uint64_t,
                                          Xm2vDeallocatorFn, void *);
static int allocate(int heap, size_t size) {
    struct dma_heap_allocation_data req = { .len = size, .fd_flags = O_CLOEXEC | O_RDWR };
    return ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &req) ? -errno : (int)req.fd;
}
static int translate(int hc, const struct backing *b, uint64_t *frames) {
    struct xnu_hostcall_xlate req = { (uintptr_t)b->va, b->size, (uintptr_t)frames, b->size / HOST_PAGE };
    return ioctl(hc, XNU_HOSTCALL_XLATE, &req) ? -errno : 0;
}
#endif

struct xr_maps *xr_maps_open(uint32_t owner, int dma16, int system_heap, int hostcall) {
    if (!owner || dma16 < 0 || hostcall < 0) return NULL;
    struct xr_maps *s = calloc(1, sizeof *s);
    if (!s || pthread_mutex_init(&s->lock, NULL)) { free(s); return NULL; }
    s->owner = owner;
    s->heap = dma16;
    s->system_heap = system_heap;
    s->hc = hostcall;
    return s;
}

static void put(struct backing *b) {
    if (atomic_fetch_sub_explicit(&b->refs, 1, memory_order_acq_rel) != 1) return;
    munmap(b->va, b->size);
    close(b->fd);
#ifdef XR_MAP_TEST
#ifdef XR_RING
    if (b->renderer)
        fprintf(stderr, "shared unmap token=%lu len=%zu\\n", (unsigned long)b->token, b->size);
    else
#endif
        xr_test_released(b->token, b->size);
#endif
    free(b);
}

static void gpu_drop(void *ptr, uint64_t bytes, void *ctx) {
    (void)ptr; (void)bytes;
#ifdef XR_RING
    struct backing *b = ctx;
    int notify = atomic_load_explicit(&b->notify, memory_order_acquire);
    if (notify) {
        // A missing retirement only forfeits a handoff, never blocks the GPU.
        (void)send(notify - 1, &b->token, sizeof b->token, MSG_NOSIGNAL | MSG_DONTWAIT);
    }
#endif
    put(ctx); // can run after CLOSE, never refers to the session
}

void xr_maps_close(struct xr_maps *s) {
    if (!s) return;
    while (s->head) {
        struct backing *b = s->head;
        s->head = b->next;
        put(b);
    }
#ifdef XR_RING
    xr_sweep(s->owner);
    if (s->control) put(s->control);
#endif
    pthread_mutex_destroy(&s->lock);
    free(s);
}

// Return physical runs in buffer order. XnuDrm builds aliases only for
// runs that cannot be mapped directly as guest pages. Verify the stronger
// alignment guarantee separately for sessions using DMA16.
static int ranges_for(struct xr_maps *s, struct backing *b, struct xnudrm_range *out,
                      size_t capacity, bool system) {
    size_t count = b->size / HOST_PAGE;
    uint64_t *frames = calloc(count, sizeof *frames);
    if (!frames) return -ENOMEM;
#ifdef XR_MAP_TEST
    int status = translate(s->hc, b->fd, b->size, frames);
#else
    int status = translate(s->hc, b, frames);
#endif
    int n = 0;
    for (size_t i = 0; !status && i < count; ++i) {
        uint64_t pa = frames[i];
        if (!pa || pa >= (UINT64_C(1) << 44) || (pa & (HOST_PAGE - 1))) {
            status = -EINVAL; break;
        }
        if (!system && ((i % (XR_MAP_PAGE / HOST_PAGE)) ?
                         pa != frames[i-1] + HOST_PAGE : (pa & (XR_MAP_PAGE - 1)) != 0)) {
            status = -EINVAL; break;
        }
        if (n && out[n-1].pa + out[n-1].len == pa) {
            out[n-1].len += HOST_PAGE;
        } else {
            if ((size_t)n >= capacity) { status = -E2BIG; break; }
            out[n++] = (struct xnudrm_range){pa, HOST_PAGE};
        }
    }
    free(frames);
    return status ? status : n;
}

static int new_map(struct xr_maps *s, struct xnudrm_hdr *h, struct xnudrm_range *out, size_t capacity) {
    size_t size = xr_map_size(h->arg1);
    if (!size || size != h->arg1 || !out || !capacity) return -EINVAL;
#ifdef XR_RING
    bool control = h->arg0 == XR_RING_MAP;
    bool window = h->arg0 == XR_SURFACE_MAP;
    struct xr_window_key key = {0};
    xr_sweep(0);
    if (control) {
        if (size != XR_RING_BYTES || s->control) return -EINVAL;
    } else if ((!window && h->arg0 != XR_ALLOCATE_MAP) || !s->control ||
               !xr_ring_valid(s->control->va, s->control->token)) return -EINVAL;
#else
    if (h->arg0 != XR_ALLOCATE_MAP) return -EINVAL;
#endif
    struct backing *b = calloc(1, sizeof *b);
    if (!b) return -ENOMEM;
    // OPEN negotiated 16 KiB aliases before passing a system heap. The
    // CPU-only control ring uses the same ordered pages as a data slot.
    bool system = s->system_heap >= 0;
#ifdef XR_RING
    b->ordinary = h->arg0 == XR_ALLOCATE_MAP;
    if (window) {
        b->fd = xr_take_window(s, size, &key);
        if (b->fd == -ENOENT) {
            // No allocation attempted. Do not manufacture an XnuDrm slot.
            free(b);
            h->arg0 = 0;
            return 0;
        }
    }
    else
#endif
        b->fd = allocate(system ? s->system_heap : s->heap, size);
    if (b->fd < 0) { int err = b->fd; free(b); return err; }
    b->va = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, b->fd, 0);
    if (b->va == MAP_FAILED) { int err = errno; close(b->fd); free(b); return -err; }
    b->size = size;
    atomic_init(&b->refs, 1);
#ifdef XR_RING
    if (window) xr_clear_padding(b->va, size, &key);
#endif
    int n = ranges_for(s, b, out, capacity, system);
    if (n <= 0) { put(b); return n ? n : -EINVAL; }

    // Never reuse a token in this process. The low word stays zero, so
    // truncation in a legacy daemon cannot target one of its live slots.
    static atomic_uint_fast64_t serial;
    uint64_t id = atomic_fetch_add(&serial, 1) + 1;
    if (id > UINT32_MAX) { put(b); return -EOVERFLOW; }
    b->token = h->arg0 = id << 32;
    h->payload_len = n * sizeof(*out);
    pthread_mutex_lock(&s->lock);
#ifdef XR_RING
    if (control) {
        b->bound = true;
        atomic_fetch_add(&b->refs, 1);
        xr_ring_init(b->va, b->token);
        s->control = b;
    }
#endif
    b->next = s->head;
    s->head = b;
    pthread_mutex_unlock(&s->lock);
    return 0;
}

static int unmap(struct xr_maps *s, uint64_t id) {
    pthread_mutex_lock(&s->lock);
    struct backing **p = &s->head;
    while (*p && (*p)->token != id) p = &(*p)->next;
    struct backing *b = *p;
    if (b) *p = b->next;
#ifdef XR_RING
    if (b && b == s->control) xr_ring_stop(b->va);
    else if (b) xr_window_offer(s, b);
#endif
    pthread_mutex_unlock(&s->lock);
    if (!b) return -ENOENT;
    put(b);
    return 0;
}

int xr_maps_dispatch(struct xr_maps *s, struct xnudrm_hdr *h, struct xnudrm_range *out, size_t capacity) {
    if (!h) return -EINVAL;
    bool valid = s && h->magic == XNUDRM_MAGIC && h->client == s->owner && !h->payload_len &&
                 !h->status && !h->pad;
    h->payload_len = 0;
    int rc = -EINVAL;
    if (valid && h->op == XNUDRM_MAP) rc = new_map(s, h, out, capacity);
    if (valid && h->op == XNUDRM_UNMAP && h->arg0 && !h->arg1) rc = unmap(s, h->arg0);
    h->status = rc;
    return rc;
}

static Xm2vBuffer *bind_pages(struct backing *b, Xm2vDevice *dev, uint64_t bytes, void **base);
#ifdef XR_RING
struct xr_ring *xr_maps_ring(struct xr_maps *s) {
    return s && s->control ? s->control->va : NULL;
}

// Borrowed by the sole dispatcher only while spawning this ring's worker.
int xr_maps_ring_fd(struct xr_maps *s) {
    return s && s->control ? s->control->fd : -1;
}

// Grant a renderer reference without transferring the guest's reference.
int xr_maps_take_fd(struct xr_maps *s, uint64_t token, uint64_t bytes) {
    if (!s || !token || !xr_map_size(bytes)) return -1;
    pthread_mutex_lock(&s->lock);
    struct backing *b = s->head;
    while (b && b->token != token) b = b->next;
    int fd = -1;
    if (b && !b->bound && b->size == xr_map_size(bytes)) {
        fd = fcntl(b->fd, F_DUPFD_CLOEXEC, 3);
        if (fd >= 0) { b->bound = true; b->logical = bytes; }
    }
    pthread_mutex_unlock(&s->lock);
    return fd;
}

Xm2vBuffer *xr_bind_file(int fd, Xm2vDevice *dev, uint64_t token, uint64_t bytes, void **base, struct backing **mapping) {
    size_t size = xr_map_size(bytes);
    if (fd < 0) return NULL;
    struct backing *b = (dev && base && token && size) ? calloc(1, sizeof *b) : NULL;
    if (!b) { close(fd); return NULL; }
    b->va = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (b->va == MAP_FAILED) { free(b); close(fd); return NULL; }
    b->fd = fd;
    b->size = size;
    b->token = token;
#ifdef XR_MAP_TEST
    b->renderer = true;
#endif
    atomic_init(&b->refs, 1);
    atomic_init(&b->notify, 0);
    Xm2vBuffer *buf = bind_pages(b, dev, bytes, base);
    if (mapping) *mapping = buf ? b : NULL;
    return buf;
}
#else
Xm2vBuffer *xr_maps_bind(struct xr_maps *s, Xm2vDevice *dev, uint64_t token, uint64_t bytes, void **base) {
    if (!s || !dev || !base || !xr_map_size(bytes)) return NULL;
    pthread_mutex_lock(&s->lock);
    struct backing *b = s->head;
    while (b && b->token != token) b = b->next;
    if (!b || b->bound || b->size != xr_map_size(bytes)) {
        pthread_mutex_unlock(&s->lock);
        return NULL;
    }
    b->bound = true;
    atomic_fetch_add(&b->refs, 1);
    pthread_mutex_unlock(&s->lock);
    return bind_pages(b, dev, bytes, base);
}
#endif

static Xm2vBuffer *bind_pages(struct backing *b, Xm2vDevice *dev, uint64_t bytes, void **base) {
    // No GPU operation under the table lock or on the hostcall thread.
#ifdef XR_MAP_TEST
    // Regular files are never advertised as hardware DMA-BUFs.
    Xm2vBuffer *buf = xm2v_buffer_new_no_copy_dealloc(dev, b->va, bytes, 0, gpu_drop, b);
#else
    Xm2vBuffer *buf = yudi_host_buffer_dma16(dev, b->va, bytes, b->fd, b->size, gpu_drop, b);
#endif
    if (!buf) { put(b); return NULL; } // failure consumes the token, the guest still unmaps
    *base = b->va;
    return buf;
}
