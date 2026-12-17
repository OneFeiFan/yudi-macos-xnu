// SPDX-License-Identifier: GPL-2.0-or-later
// The offline transport owns copies of ordinary data. It cannot export a live
// IOSurface mapping, run caller callbacks on the host or confirm its retirement.
// Refuse such imports before acquiring a mapping. The yudi ABI transfers the
// context even on refusal. No host command can have referenced this backing.
static Xm2vBuffer *xr_refuse_external(Xm2vHostCopyReleaseFn release, void *ctx) {
    if (release) release(ctx);
    return NULL;
}
Xm2vBuffer *xm2v_buffer_new_seeded_host_copy(Xm2vDevice *dev, void *ptr, uint64_t len,
    uint64_t opts, Xm2vHostCopyAccessFn begin, Xm2vHostCopyAccessFn end,
    Xm2vHostCopyReleaseFn release, void *ctx) {
    return xr_refuse_external(release, ctx);
}
Xm2vBuffer *xm2v_buffer_new_seeded_retained_host_copy(Xm2vDevice *dev, void *ptr, uint64_t len,
    uint64_t opts, Xm2vHostCopyAccessFn begin, Xm2vHostCopyAccessFn end,
    Xm2vHostCopyReleaseFn release, void *ctx) {
    return xr_refuse_external(release, ctx);
}
Xm2vBuffer *xm2v_buffer_new_versioned_retained_host_copy(Xm2vDevice *dev, void *ptr, uint64_t len,
    uint64_t opts, Xm2vHostCopyAccessFn begin, Xm2vHostCopyAccessFn end,
    Xm2vHostCopyRevisionFn revision, Xm2vHostCopyReleaseFn release, void *ctx) {
    return xr_refuse_external(release, ctx);
}
// Return false to require explicit waits. Never manufacture a completion.
bool xm2v_command_buffer_add_scheduled_handler(const Xm2vCommandBuffer *cb,
    void (*callback)(void *), void *ctx, void (*release)(void *)) {
    if (release) release(ctx);
    return false;
}
bool xm2v_command_buffer_add_completed_handler(const Xm2vCommandBuffer *cb,
    void (*callback)(void *), void *ctx, void (*release)(void *)) {
    if (release) release(ctx);
    return false;
}
void xm2v_command_buffer_keep_failed_external_backing(const Xm2vCommandBuffer *cb,
    void *ctx, void (*release)(void *)) {
    if (release) release(ctx);
}
