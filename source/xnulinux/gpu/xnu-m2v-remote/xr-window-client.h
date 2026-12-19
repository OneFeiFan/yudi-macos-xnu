// SPDX-License-Identifier: GPL-2.0-or-later
// Called only by the XR_RING Metal plugin. No image bytes travel on the ring.
static struct xr_window_box *xr_window_mailbox(void) {
    struct xr_ring *r = command_view.base;
    if (!xr_ring_valid(r, command_view.token) ||
        atomic_load_explicit(&r->window.version, memory_order_acquire) != XR_WINDOW_V1)
        return NULL;
    return &r->window;
}

bool xr_surface_publish(Xm2vBuffer *buffer, uint64_t hi, uint64_t lo,
                        uint64_t bytes, uint64_t row, uint64_t pitch, uint64_t height) {
    struct xr_window_key key = { hi, lo, row, pitch, height };
    if (!buffer || !xr_window_valid(&key, bytes)) return false;
    xr_lock();
    struct xh *b = (struct xh *)buffer;
    bool ok = b->kind == K_Xm2vBuffer && b->shared && b->view.token &&
              b->len == bytes && !b->window && xr_window_mailbox();
    if (ok) {
        b->window = malloc(sizeof key);
        if ((ok = b->window != NULL)) *b->window = key;
    }
    xr_unlock();
    return ok;
}

// The mapper consumes the mailbox synchronously under xr_mu. The guest
// view is gone before UNMAP reaches the host. A different renderer also
// has to release the actual Vulkan allocation before transfer is possible.
static void xr_window_retire(struct xh *b) {
    struct xr_window_box *box = xr_window_mailbox();
    if (!box) return;
    box->key = *b->window;
    atomic_store_explicit(&box->token, b->view.token, memory_order_release);
}

Xm2vBuffer *xr_surface_consume(Xm2vDevice *dev, uint64_t hi, uint64_t lo, uint64_t bytes,
                              const void *pixels, uint64_t row, uint64_t pitch, uint64_t height) {
    struct xr_window_key key = { hi, lo, row, pitch, height };
    if (!dev || !pixels || !xr_window_valid(&key, bytes)) return NULL;
    xr_lock();
    struct xr_window_box *box = xr_window_mailbox();
    struct xr_view view = {0};
    if (!box) { xr_unlock(); return NULL; }
    box->key = key;
    atomic_store_explicit(&box->token, XR_SURFACE_MAP, memory_order_release);
    bool mapped = xr_view_window(xr_guest_connection(), bytes, &view);
    atomic_store_explicit(&box->token, 0, memory_order_release);
    if (!mapped) { xr_unlock(); return NULL; }
    // No copy. Verify actual bytes while the caller holds the IOSurface read lock.
    for (uint64_t y = 0; y < height; ++y) {
        if (memcmp((const uint8_t *)pixels + y * pitch, (const uint8_t *)view.base + y * pitch, row)) {
            if (!xr_view_drop(xr_guest_connection(), &view)) xr_die("window discard");
            xr_unlock();
            return NULL;
        }
    }
    struct xh *b = xr_new(K_Xm2vBuffer, 0);
    b->len = bytes;
    b->view = view;
    return xr_new_shared(dev, b, NULL);
}
