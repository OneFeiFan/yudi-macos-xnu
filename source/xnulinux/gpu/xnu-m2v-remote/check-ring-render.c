// SPDX-License-Identifier: GPL-2.0-or-later
// Feed the real Linux renderer and Rust bridge without a guest or a device.
// A tail at a record boundary must be returned to the original C decoder.
#include "server.c"
#include <assert.h>
#include <sys/wait.h>

static struct xr_ring ring;
static uint64_t published;

static void begin_at(uint64_t start) {
    xr_ring_init(&ring, 17);
    command_ring = &ring;
    atomic_store(&ring.lane[0].consumer, start);
    atomic_store(&ring.lane[0].producer, start);
    published = start;
}
static void put(uint32_t op, uint64_t req, const uint64_t *args, size_t n) {
    struct xr_hdr h = { .op = op, .len = n * 8, .req = req };
    assert(xr_ring_write(&ring, false, &h, sizeof h));
    assert(xr_ring_write(&ring, false, (void *)args, h.len));
    published += sizeof h + h.len;
}
#define SEND(op, ...) do { \
    const uint64_t args[] = { __VA_ARGS__ }; \
    put(OP_xm2v_render_encoder_##op, 0, args, sizeof args / 8); \
} while (0)
static void compact(uint32_t op, uint32_t encoder, const uint64_t *args, size_t n) {
    uint32_t prefix[] = {op | XR_RENDER8, encoder};
    assert(xr_ring_write(&ring, false, prefix, sizeof prefix));
    assert(!n || xr_ring_write(&ring, false, (void *)args, n * 8));
    published += 8 + n * 8;
}
#define SEND8(op, id, ...) do { \
    const uint64_t args[] = { __VA_ARGS__ }; \
    compact(OP_xm2v_render_encoder_##op, id, args, sizeof args / 8); \
} while (0)

// A compact header never wraps or publishes before its arguments.
// A truncated command or a non-render opcode must stop the session.
static void rejected_record(uint32_t op, bool negotiated) {
    pid_t pid = fork();
    assert(pid >= 0);
    if (!pid) {
        alarm(2);
        begin_at(13);
        render8_enabled = negotiated;
        compact(op, 1, NULL, 0);
        struct xr_hdr h;
        sv_front(&h, true);
        _exit(3);
    }
    int status;
    assert(waitpid(pid, &status, 0) == pid);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 2);
}

static uint64_t bits(double v) {
    uint64_t x;
    memcpy(&x, &v, 8);
    return x;
}
static void tail(void) {
    put(XR_DRAIN, 987, NULL, 0);
    struct xr_hdr h;
    assert(!sv_front(&h, true));
    assert(h.op == XR_DRAIN && h.req == 987 && !h.len);
    assert(atomic_load(&ring.lane[0].consumer) == published);
}
static void expect_error(void) {
    unsigned long before = st_fail;
    tail();
    assert(st_fail == before + 1);
}

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    assert(yudi_host_render_v1);
    assert(supports_render8());
    rejected_record(OP_xm2v_render_encoder_set_scissor, true);
    rejected_record(OP_xm2v_command_buffer_release, true);
    rejected_record(OP_xm2v_render_encoder_end, false);
    Xm2vDevice *dev = xm2v_device_open(argv[1], argv[2], argv[3]);
    assert(dev);
    Xm2vQueue *q = xm2v_queue_new(dev);
    assert(q);
    Xm2vCommandBuffer *cb = xm2v_command_buffer_new(q);
    assert(cb);
    const Xm2vTextureDesc desc = { 2, 80, 7, 5, 1, 1, 1, 1, 16, 5 };
    Xm2vTexture *tex = xm2v_texture_new(dev, &desc);
    assert(tex);
    Xm2vRenderPassDesc pass = { .color_attachment_count = 1 };
    pass.color_attachments[0] = (Xm2vRenderPassColorAttachment){
        .texture = tex, .load_action = 2, .store_action = 1, .clear_r = 1, .clear_a = 1,
    };
    Xm2vRenderEncoder *enc = xm2v_render_encoder_new(cb, &pass);
    assert(enc);
    result_kind = xr_result_kind(OP_xm2v_render_encoder_new);
    sv_set(1, enc);
    result_kind = xr_result_kind(OP_xm2v_texture_new);
    sv_set(2, tex);
    assert(xr_result_kind(OP_BUFFER_SHARED) == K_Xm2vBuffer);

    // New library / incompatible host. No header, cursor or object mutation.
    begin_at(5);
    struct render_run mismatch = {0};
    yudi_host_render_v1(XR_RENDER_SCHEMA ^ 1, &mismatch, NULL, 0, 0,
                        NULL, NULL, NULL, NULL, 0);
    assert(!mismatch.calls && !mismatch.bytes);
    SEND(set_viewport, 1, bits(0), bits(0), bits(7), bits(5), bits(0), bits(1));
    SEND(set_scissor, 1, 0, 0, 7, 5);
    SEND(set_vertex_buffer, 1, 0, 0, 0); // valid unbind
    SEND(set_blend_color, 1, bits(.5), bits(.25), bits(0), bits(1));
    tail();
    assert(render_runs == 1 && render_calls == 4 && !st_fail);

    // A request or malformed size after a valid prefix belongs to C.
    SEND(set_cull_mode, 1, 0);
    put(OP_xm2v_render_encoder_set_cull_mode, 19, (uint64_t[]){1, 0}, 2);
    struct xr_hdr h;
    uint8_t *p = sv_front(&h, true);
    assert(p && h.req == 19 && render_calls == 5);
    sv_unpin();
    SEND(set_cull_mode, 1, 0);
    SEND(set_scissor, 1, 0);
    assert(!sv_front(&h, true) && h.len == 16 && h.op == OP_xm2v_render_encoder_set_scissor);
    uint64_t payload[2];
    rd(payload, sizeof payload);
    assert(payload[0] == 1 && payload[1] == 0 && render_calls == 6);

    // Header or body wraps. sv_front returns the old snapshot path.
    for (int i = 0; i < 2; i++) {
        begin_at(XR_CHANNEL - (i ? 32 : 9));
        SEND(set_cull_mode, 1, 0);
        assert(!sv_front(&h, true) && h.len == 16);
        rd(payload, sizeof payload);
        assert(payload[0] == 1 && render_calls == 6);
    }

    begin_at(13);
    SEND(set_vertex_buffer, 1, 2, 0, 0); // texture ID where a buffer is expected
    expect_error();
    SEND(set_cull_mode, UINT64_MAX, 0);
    expect_error();
    SEND(set_cull_mode, 0, 0);
    expect_error();
    SEND(set_cull_mode, 1, UINT64_MAX);
    expect_error();
    assert(sv_obj(1) == enc);
    // One mixed run, unaligned, then a complete request-bearing header.
    // 3 compact records save exactly 72 bytes. Unbinding still uses id 0.
    render8_enabled = true;
    begin_at(11);
    uint64_t prior = render_calls, runs = render_runs;
    SEND8(set_scissor, 1, 0, 0, 7, 5);
    SEND(set_cull_mode, 1, 0);
    SEND8(set_vertex_buffer, 1, 0, 0, 0);
    SEND8(set_blend_color, 1, bits(.5), bits(.25), bits(0), bits(1));
    assert(published - 11 == 40 + 40 + 32 + 40);
    put(OP_xm2v_render_encoder_set_cull_mode, 19, (uint64_t[]){1, 0}, 2);
    p = sv_front(&h, true);
    assert(p && h.req == 19 && h.len == 16);
    assert(render_calls == prior + 4 && render_runs == runs + 1 && render_compact == 3);
    sv_unpin();
    assert(atomic_load(&ring.lane[0].consumer) == published);

    // A different encoder id after a hit cannot borrow the cached object.
    SEND8(set_cull_mode, 1, 0);
    SEND8(set_cull_mode, 2, 0);
    expect_error();
    SEND8(set_cull_mode, 0, 0);
    expect_error();
    SEND8(set_cull_mode, UINT32_MAX, 0);
    expect_error();
    SEND8(set_vertex_buffer, 1, 2, 0, 0);
    expect_error();
    SEND8(set_cull_mode, 1, UINT64_MAX);
    expect_error();
    assert(sv_obj(1) == enc);
    // The last eight bytes must progress without waiting for a v4 header.
    begin_at(XR_CHANNEL - 8);
    SEND8(end, 1);
    tail();
    assert(!sv_obj(1) && !object_kind[1] && st_fail == 9 && render_compact == 10);
    SEND(end, 1); // stale ID must not call end_encoding twice
    expect_error();
    SEND8(end, 1);
    expect_error();
    assert(render_compact == 11 && st_fail == 11);
    assert(xm2v_command_buffer_commit(cb));
    assert(xm2v_command_buffer_wait_until_completed(cb, 5000));
    uint8_t pixels[5][32];
    memset(pixels, 0x5a, sizeof pixels);
    assert(xm2v_texture_get_bytes(tex, pixels, 32, 0, 0, 0, 0, 7, 5, 1, 0, 0));
    for (int y = 0; y < 5; ++y) {
        for (int x = 0; x < 7; ++x)
            assert(!memcmp(&pixels[y][4*x], (uint8_t[]){0, 0, 255, 255}, 4));
        for (int k = 28; k < 32; ++k) assert(pixels[y][k] == 0x5a);
    }
    xm2v_command_buffer_release(cb);
    xm2v_texture_release(tex);
    xm2v_queue_release(q);
    xm2v_device_release(dev);
    printf("compact=%lu saved=%lu rejected_records=3\n",
           (unsigned long)render_compact, (unsigned long)(24 * render_compact));
    printf("render runs=%lu commands=%lu expected_failures=%lu pixels=35 padding=ok\n",
           (unsigned long)render_runs, (unsigned long)render_calls, st_fail);
    return 0;
}
