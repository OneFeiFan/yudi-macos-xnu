// SPDX-License-Identifier: GPL-2.0-or-later
// One-shot handoff. MAP/UNMAP are serialized by the dispatcher. The renderer
// reports the last Vulkan reference independently on its private grant socket.
// Lock order: session -> windows. No guest address or fd is accepted here.
#include <sys/socket.h>
#include <time.h>
enum { XR_MAX_WINDOWS = 8, XR_WINDOW_LIMIT = 32u << 20 };
struct xr_offered {
    struct xr_window_key key;
    uint64_t token, expires;
    uint32_t owner;
    size_t size;
    int fd;
    bool retired;
};
static pthread_mutex_t xr_windows_lock = PTHREAD_MUTEX_INITIALIZER;
static struct xr_offered xr_windows[XR_MAX_WINDOWS];
static size_t xr_pinned;
static uint64_t xr_offers, xr_granted, xr_misses;
static atomic_uint xr_pending;
static void xr_window_report(void) {
    fprintf(stderr, "window handoff offers=%lu granted=%lu misses=%lu pinned=%zu\n",
            (unsigned long)xr_offers, (unsigned long)xr_granted, (unsigned long)xr_misses, xr_pinned);
}
static uint64_t xr_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static void xr_discard(struct xr_offered *e) {
    if (!e->token) return;
    if (e->fd >= 0) close(e->fd);
    xr_pinned -= e->size;
    atomic_fetch_sub_explicit(&xr_pending, 1, memory_order_relaxed);
    *e = (struct xr_offered){0};
}
static void xr_expire_locked(uint64_t now, uint32_t owner) {
    for (size_t i = 0; i < XR_MAX_WINDOWS; ++i) {
        struct xr_offered *e = &xr_windows[i];
        if (e->token && (e->expires <= now || e->owner == owner)) xr_discard(e);
    }
}
static void xr_sweep(uint32_t owner) {
    if (!owner && !atomic_load_explicit(&xr_pending, memory_order_relaxed)) return;
    pthread_mutex_lock(&xr_windows_lock);
    xr_expire_locked(xr_ms(), owner);
    pthread_mutex_unlock(&xr_windows_lock);
}
// Called with the session lock held after the XnuDrm slot was unmapped.
static void xr_window_offer(struct xr_maps *s, struct backing *b) {
    if (!s->control || b == s->control || !b->bound || !b->ordinary) return;
    struct xr_ring *r = s->control->va;
    if (!xr_ring_valid(r, s->control->token) ||
        atomic_load_explicit(&r->window.token, memory_order_acquire) != b->token) return;
    struct xr_window_key k = r->window.key;
    atomic_store_explicit(&r->window.token, 0, memory_order_release);
    if (!xr_window_valid(&k, b->logical) || xr_map_size(b->logical) != b->size) return;
    int fd = fcntl(b->fd, F_DUPFD_CLOEXEC, 3);
    if (fd < 0) return;
    uint64_t now = xr_ms();
    pthread_mutex_lock(&xr_windows_lock);
    xr_expire_locked(now, 0);
    struct xr_offered *slot = NULL;
    for (size_t i = 0; i < XR_MAX_WINDOWS; ++i) {
        struct xr_offered *e = &xr_windows[i];
        if (!e->token) slot = e;
        else if (e->key.hi == k.hi && e->key.lo == k.lo) { slot = NULL; break; }
    }
    if (slot && b->size <= XR_WINDOW_LIMIT - xr_pinned) {
        *slot = (struct xr_offered){ k, b->token, now + 250, s->owner, b->size, fd, b->retired };
        xr_pinned += b->size;
        atomic_fetch_add_explicit(&xr_pending, 1, memory_order_relaxed);
        ++xr_offers;
        if (xr_offers == 1 || !(xr_offers % 128)) xr_window_report();
    } else close(fd);
    pthread_mutex_unlock(&xr_windows_lock);
}
static int xr_take_window(struct xr_maps *s, size_t size, struct xr_window_key *key) {
    struct xr_ring *r = s->control->va;
    if (atomic_load_explicit(&r->window.token, memory_order_acquire) != XR_SURFACE_MAP) return -EINVAL;
    *key = r->window.key;
    if (!xr_window_valid(key, key->pitch * key->height) ||
        xr_map_size(key->pitch * key->height) != size) return -EINVAL;
    int fd = -ENOENT;
    pthread_mutex_lock(&xr_windows_lock);
    xr_expire_locked(xr_ms(), 0);
    for (size_t i = 0; i < XR_MAX_WINDOWS; ++i) {
        struct xr_offered *e = &xr_windows[i];
        if (!e->token || !e->retired || e->owner == s->owner || e->size != size ||
            memcmp(&e->key, key, sizeof *key)) continue;
        fd = e->fd;
        e->fd = -1;
        xr_discard(e);
        break;
    }
    if (fd >= 0) ++xr_granted; else ++xr_misses;
    if (xr_granted + xr_misses == 1 || (fd >= 0 && xr_granted == 1) ||
        !((xr_granted + xr_misses) % 128))
        xr_window_report();
    pthread_mutex_unlock(&xr_windows_lock);
    return fd;
}
// Never expose the previous client's row padding or page tail.
static void xr_clear_padding(void *base, size_t size, const struct xr_window_key *k) {
    unsigned char *p = base;
    if (k->pitch > k->row)
        for (uint64_t y = 0; y < k->height; y++)
            memset(p + y*k->pitch + k->row, 0, k->pitch - k->row);
    memset(p + k->height*k->pitch, 0, size - k->height*k->pitch);
}
void xr_maps_retired(struct xr_maps *s, uint64_t token) {
    if (!s || !token) return;
    pthread_mutex_lock(&s->lock);
    for (struct backing *b = s->head; b; b = b->next)
        if (b->token == token) {
            if (b->bound && b->ordinary) b->retired = true;
            pthread_mutex_unlock(&s->lock);
            return;
        }
    pthread_mutex_lock(&xr_windows_lock);
    for (size_t i = 0; i < XR_MAX_WINDOWS; ++i)
        if (xr_windows[i].token == token && xr_windows[i].owner == s->owner)
            xr_windows[i].retired = true;
    pthread_mutex_unlock(&xr_windows_lock);
    pthread_mutex_unlock(&s->lock);
}
void xr_release_window(struct backing *b, int grants) {
    // A reference to the owning API buffer is still held by the server.
    if (b && grants >= 0) atomic_store_explicit(&b->notify, grants + 1, memory_order_release);
}
