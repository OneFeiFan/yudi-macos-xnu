// SPDX-License-Identifier: GPL-2.0-or-later
// One isolated B13 producer and renderer, not a second desktop decoder.
// No IDs are accepted from argv. The only allowed pass is the three-vertex,
// opaque fullscreen red oracle with a BGRA8 target and no resource bindings.
#include "air.h"
#include "shared_fd.h"
#include <sys/wait.h>
#include <linux/dma-buf.h>
#define xr_pending pending_windows
#include "xnu-map.c"
#undef xr_pending

enum { WIDTH = 67, HEIGHT = 41, ROW = 4 * WIDTH, PITCH = 320,
       SPAN = PITCH * HEIGHT, SLOT = 16384, LIMIT = 16 << 20 };
static unsigned released, allocated;
static const struct xr_window_key generation = {0xabc, 0x123, ROW, PITCH, HEIGHT};

// The standalone probe has no XNU slot. Only the offline transport substitutes
// pages. These sample ranges never leave this process and cannot be mapped.
int xr_test_alloc(int heap, size_t size)
{
    allocated++;
#ifdef XR_CPU_AIR
    (void)heap;
    int fd = memfd_create("tu-air", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    if (fd < 0) return -errno;
    if (ftruncate(fd, size) || fcntl(fd, F_ADD_SEALS, XR_SEALS)) {
        int err = errno; close(fd); return -err;
    }
    return fd;
#else
    struct dma_heap_allocation_data req = { .len = size, .fd_flags = O_CLOEXEC | O_RDWR };
    return ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &req) ? -errno : (int)req.fd;
#endif
}
int xr_test_translate(int hc, int fd, size_t size, uint64_t *frames)
{
    (void)hc; (void)fd;
    for (size_t i = 0; i < size / 4096; i++) frames[i] = 0x10000 + i * 8192;
    return 0;
}
void xr_test_released(uint64_t id, size_t size)
{
    assert(id && (size == XR_RING_BYTES || size == SLOT));
    ++released;
}
static int sync_access(int fd, uint64_t flags)
{
#ifdef XR_CPU_AIR
    (void)fd; (void)flags;
    return 0;
#else
    struct dma_buf_sync sync = { .flags = flags };
    int r;
    do r = ioctl(fd, DMA_BUF_IOCTL_SYNC, &sync); while (r && errno == EINTR);
    return r;
#endif
}

static uint64_t map_slot(struct xr_maps *s, uint64_t type)
{
    struct xnudrm_hdr h = {.magic = XNUDRM_MAGIC, .client = s->owner, .op = XNUDRM_MAP,
                           .arg0 = type, .arg1 = type == XR_RING_MAP ? XR_RING_BYTES : SLOT};
    struct xnudrm_range ranges[XR_RING_BYTES / 4096];
    assert(!xr_maps_dispatch(s, &h, ranges, sizeof ranges / sizeof ranges[0]));
    assert(!h.status && !!h.arg0 == !!h.payload_len);
    return h.arg0;
}
static void drop_slot(struct xr_maps *s, uint64_t id)
{
    struct xnudrm_hdr h = {.magic = XNUDRM_MAGIC, .client = s->owner,
                           .op = XNUDRM_UNMAP, .arg0 = id};
    assert(!xr_maps_dispatch(s, &h, NULL, 0));
}
static uint64_t claim(struct xr_maps *s, struct xr_window_key key)
{
    struct xr_window_box *box = &xr_maps_ring(s)->window;
    box->key = key;
    atomic_store_explicit(&box->token, XR_SURFACE_MAP, memory_order_release);
    uint64_t token = map_slot(s, XR_SURFACE_MAP);
    atomic_store_explicit(&box->token, 0, memory_order_release);
    return token;
}

static bool reply_ok(struct xr_ring *r, struct xr_hdr h)
{
    uint64_t words[] = {h.req, 8, 1};
    return h.req && xr_ring_write(r, true, words, sizeof words);
}
static bool read_exact(struct xr_ring *r, uint32_t op, void *bytes, size_t len, bool sync)
{
    struct xr_hdr h;
    return xr_ring_read(r, false, &h, sizeof h) && h.op == op && !h.pad &&
           h.len == len && !!h.req == sync && xr_ring_read(r, false, bytes, len) &&
           (!sync || reply_ok(r, h));
}

static bool read_entry(struct xr_ring *r, uint64_t lib, const char *name, uint64_t *id)
{
    uint64_t data[8];
    size_t n = strlen(name) + 1;
    if (n > sizeof(data) - 24 || !read_exact(r, OP_xm2v_library_new_function, data,
                                            24 + ((n+7)&~7ull), true)) return false;
    *id = data[0];
    return *id && data[1] == lib && data[2] == n && !memcmp(data+3, name, n);
}
static bool render_stream(struct xr_ring *r, int fd)
{
    struct xr_hdr h;
    uint64_t objects[2], v, f;
    if (!xr_ring_read(r, false, &h, sizeof h) || h.op != OP_xm2v_library_new_with_data ||
        h.pad || !h.req || h.len <= 16 || h.len > LIMIT + 16 ||
        !xr_ring_read(r, false, objects, sizeof objects) ||
        !objects[0] || !objects[1] || objects[0] == objects[1]) return false;
    size_t len = h.len - 16;
    void *lib = malloc(len);
    if (!lib) return false;
    const char *vs = "cfb_dn_full", *fs = "cfb_dn_red_early";
    bool ok = false;
    struct yudi_tu_pass *pass = NULL;
    // The ordinary v4 client sends opaque function pointers as part of the
    // descriptor. Use only the following wire IDs, never those pointers.
    struct {
        uint64_t id, dev;
        Xm2vRenderPipelineDesc desc;
        uint64_t vertex, fragment, counts[6];
    } p;
    uint64_t bind[2], draw[6], end;
    if (!xr_ring_read(r, false, lib, len) || !reply_ok(r, h) ||
        !read_entry(r, objects[0], vs, &v) || !read_entry(r, objects[0], fs, &f) || v == f ||
        !xr_ring_read(r, false, &h, sizeof h) || h.op != OP_xm2v_render_pipeline_new ||
        h.pad || !h.req || h.len != sizeof p || !xr_ring_read(r, false, &p, sizeof p) ||
        !p.id || p.dev != objects[1] || p.vertex != v || p.fragment != f ||
        p.desc.color_attachment_count != 1 || p.desc.color_attachments[0].pixel_format != 80 ||
        p.desc.color_attachments[0].blending_enabled || p.desc.color_attachments[0].write_mask != 15 ||
        p.desc.depth_attachment_pixel_format || p.desc.stencil_attachment_pixel_format ||
        p.desc.sample_count != 1 || p.desc.vertex_attribute_count || p.desc.vertex_layout_count ||
        memcmp(p.counts, (uint64_t[6]){0}, sizeof p.counts)) goto done;
    struct air_source vertex = {lib, len, vs, strlen(vs)}, fragment = {lib, len, fs, strlen(fs)};
    pass = yudi_tu_prepare(WIDTH, HEIGHT, PITCH, &vertex, &fragment);
    free(lib);
    lib = NULL;
    if (!pass) {
        uint64_t refused[] = {h.req, 8, 0};
        xr_ring_write(r, true, refused, sizeof refused);
        goto done;
    }
    if (!reply_ok(r, h) ||
        !read_exact(r, OP_xm2v_render_encoder_set_pipeline, bind, sizeof bind, false) ||
        !bind[0] || bind[1] != p.id ||
        !read_exact(r, OP_xm2v_render_encoder_draw_primitives, draw, sizeof draw, false) ||
        memcmp(draw, (uint64_t[]){bind[0],3,0,3,1,0}, sizeof draw) ||
        !read_exact(r, OP_xm2v_render_encoder_end, &end, sizeof end, false) || end != bind[0])
        goto done;
    ok = yudi_tu_surface(pass, fd);
done:
    yudi_tu_release(pass);
    free(lib);
    return ok;
}

static void worker(struct xr_ring *r, int grants, uint64_t id)
{
    int fd = xr_receive_descriptor(grants);
    bool ok = fd >= 0 && render_stream(r, fd);
    if (fd >= 0 && close(fd)) ok = false;
#ifdef XR_CPU_AIR
    // A worker that vanishes after drawing but before signalling must not
    // make its pages available to any consumer.
    if (ok && getenv("YUDI_TEST_DROP_RECEIPT")) _exit(7);
#endif
    // Same grant socket and single retirement word as gpu_drop(). No
    // publication on submit error, worker exit, failed import or timeout.
    if (!ok || send(grants, &id, 8, MSG_NOSIGNAL) != 8) {
        xr_ring_stop(r);
        _exit(3);
    }
    _exit(0);
}

static void encode_air(struct xr_ring *r, const void *data, size_t size)
{
    command_view = (struct xr_view){r, r->token};
    xr_out = staging;
    struct xh *dev = xr_new(K_Xm2vDevice, NULL);
    struct xh *enc = xr_new(K_Xm2vRenderEncoder, NULL);
    pthread_t reader;
    assert(!pthread_create(&reader, NULL, xr_reader, NULL));
    Xm2vLibrary *lib = xm2v_library_new_with_data((void *)dev, data, size);
    assert(lib);
    Xm2vFunction *v = xm2v_library_new_function(lib, "cfb_dn_full");
    Xm2vFunction *f = xm2v_library_new_function(lib, "cfb_dn_red_early");
    assert(v && f);
    Xm2vRenderPipelineDesc desc = {.vertex_function = v, .fragment_function = f,
        .color_attachment_count = 1, .sample_count = 1,
        .color_attachments = {{.pixel_format = 80, .write_mask = 15}}};
    Xm2vRenderPipeline *pso = xm2v_render_pipeline_new((void *)dev, &desc);
    if (!pso) {
        xr_free(enc);
        goto cleanup;
    }
    assert(xm2v_render_encoder_set_pipeline((void *)enc, pso));
    assert(xm2v_render_encoder_draw_primitives((void *)enc, 3, 0, 3, 1, 0));
    assert(xm2v_render_encoder_end((void *)enc));
    xr_lock();
    xr_flush();
    xr_unlock();
    // Keep the reader through the last answer. The fire-and-forget draw has
    // no answer. Shut the reader down only once the worker has exited.
cleanup:
    reader_thread = reader;
    xr_free((void *)pso);
    xr_free((void *)f);
    xr_free((void *)v);
    xr_free((void *)lib);
    xr_free(dev);
}

static bool check_pixels(int fd, struct stat before, unsigned padding)
{
    struct stat after;
    if (fstat(fd, &after) || before.st_dev != after.st_dev || before.st_ino != after.st_ino)
        return false;
    const uint8_t *p = mmap(NULL, SLOT, PROT_READ, MAP_SHARED, fd, 0);
    if (p == MAP_FAILED) return false;
    if (sync_access(fd, DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ)) {
        munmap((void *)p, SLOT);
        return false;
    }
    bool ok = true;
    for (unsigned i = 0; i < SLOT; ++i) {
        unsigned want = i < SPAN && i%PITCH < ROW ? (i%4 >= 2 ? 255 : 0) : padding;
        if (p[i] != want) { fprintf(stderr, "BGRA mismatch at %u\n", i); ok = false; break; }
    }
    int status = sync_access(fd, DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ);
    return !munmap((void *)p, SLOT) && !status && ok;
}

int yudi_air_test(int argc, char **argv)
{
    if (argc != 3 || strcmp(argv[1], "--air")) return 2;
    FILE *input = fopen(argv[2], "rb");
    if (!input || fseek(input, 0, SEEK_END)) return 2;
    long size = ftell(input);
    if (size < 4 || size > LIMIT || fseek(input, 0, SEEK_SET)) return 2;
    void *data = malloc(size);
    assert(data && fread(data, 1, size, input) == (size_t)size && !fclose(input));
    alarm(45);
#ifdef XR_CPU_AIR
    int heap = 0;
#else
    int heap = open("/dev/dma_heap/system", O_RDWR | O_CLOEXEC);
    if (heap < 0) { perror("DMA heap"); return 2; }
#endif
    struct xr_maps *s = xr_maps_open(17, heap, 0), *peer = xr_maps_open(18, heap, 0);
    assert(s && peer && map_slot(s, XR_RING_MAP) && map_slot(peer, XR_RING_MAP));
    struct xr_ring *r = xr_maps_ring(s);
    uint64_t id = map_slot(s, XR_ALLOCATE_MAP);
    assert(id);
    int grant = xr_maps_take_fd(s, id, SPAN);
    assert(grant >= 0 && xr_maps_take_fd(s, id, SPAN) < 0);
    struct stat inode;
    assert(!fstat(grant, &inode));
    assert(!sync_access(grant, DMA_BUF_SYNC_START | DMA_BUF_SYNC_WRITE));
    memset(s->head->va, 0xa5, SLOT);
    assert(!sync_access(grant, DMA_BUF_SYNC_END | DMA_BUF_SYNC_WRITE));
    int pair[2];
    assert(!socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair));
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        alarm(40);
        close(pair[0]);
        close(grant);
        // Do not inherit a second way to touch the target.
        close(s->head->fd);
        assert(!munmap(s->head->va, SLOT));
        worker(r, pair[1], id);
    }
    close(pair[1]);
    assert(!xr_send_descriptor(pair[0], grant));
    close(grant);
    encode_air(r, data, size);
    free(data);
    // The mailbox is short lived. Like the plugin, hold the original
    // mapping through compilation and completion, then offer at final release.
    assert(!claim(peer, generation));
    uint64_t receipt = 0;
    ssize_t received = recv(pair[0], &receipt, sizeof receipt, MSG_TRUNC);
    int status;
    assert(waitpid(child, &status, 0) == child);
    close(pair[0]);
    if (received == 8 && receipt == id && WIFEXITED(status) && !WEXITSTATUS(status)) {
        assert(check_pixels(s->head->fd, inode, 0xa5));
        struct xh b = {.kind = K_Xm2vBuffer, .shared = true, .len = SPAN, .view = {.token = id}};
        assert(xr_surface_publish((void *)&b, generation.hi, generation.lo, SPAN, ROW, PITCH, HEIGHT));
        xr_window_retire(&b);
        free(b.window);
        drop_slot(s, id);
        assert(!claim(peer, generation)); // no retirement yet
        xr_maps_retired(s, receipt);
        assert(!claim(s, generation));
        struct xr_window_key stale = generation;
        stale.lo++;
        assert(!claim(peer, stale));
        uint64_t next = claim(peer, generation);
        assert(next && next != id && !claim(peer, generation));
        int copy = xr_maps_take_fd(peer, next, SPAN);
        assert(copy >= 0 && check_pixels(copy, inode, 0));
        close(copy);
        drop_slot(peer, next);
    } else {
        assert(!claim(peer, generation));
        drop_slot(s, id);
        assert(!claim(peer, generation));
        fprintf(stderr, "lost renderer, no retirement\n");
        receipt = 0;
    }
    xr_dead = true;
    xr_ring_stop(r);
    assert(!pthread_join(reader_thread, NULL));
    command_view = (struct xr_view){0};
    xr_maps_close(peer);
    xr_maps_close(s);
    assert(!xr_pinned && !atomic_load(&pending_windows) && allocated == 3);
    assert(released == (receipt ? 4 : 3));
#ifndef XR_CPU_AIR
    close(heap);
#endif
    alarm(0);
    if (!receipt) {
#ifdef XR_CPU_AIR
        if (getenv("YUDI_TEST_DROP_RECEIPT") && WIFEXITED(status) && WEXITSTATUS(status) == 7) {
            puts("lost worker after fence: no handoff, 0 pinned");
            return 0;
        }
#endif
        return 3;
    }
#ifdef XR_CPU_AIR
    puts("B13 AIR software render: two processes, same memfd, 2747 BGRA pixels, 0 pinned");
#else
    puts("B13 AIR: KGSL fence, DMA-BUF BGRA handoff, 0 pinned; XNU slot modeled");
#endif
    return 0;
}
