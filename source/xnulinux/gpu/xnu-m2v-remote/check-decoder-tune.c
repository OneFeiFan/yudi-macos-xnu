// SPDX-License-Identifier: GPL-2.0-or-later
// Device-side B13 check in a private process. No XNU, guest ring or display.
#include "server.c"
#include <assert.h>
#include <sys/wait.h>

static struct xr_ring ring;
static struct xr_coop_attr attrs(void) {
    struct xr_coop_attr a = {0};
    assert(syscall(SYS_sched_getattr, 0, &a, sizeof a, 0) == 0);
    return a;
}

static void check_scope(void) {
    struct xr_coop local;
    xr_coop_init(&local, NULL);
    assert(!xr_coop_begin(&local, XR_CHANNEL));
    xr_coop_init(&local, "coop");
    struct xr_coop_attr before = attrs();
    assert(!xr_coop_begin(&local, XR_COOP_PREFIX - 1));
    if (!xr_coop_begin(&local, XR_COOP_PREFIX)) {
        fprintf(stderr, "scheduler unavailable errno=%d\n", local.error);
        exit(77);
    }
    struct xr_coop_attr during = attrs();
    assert(during.sched_util_min == XR_COOP_MIN && during.sched_flags == SCHED_FLAG_RESET_ON_FORK);
    assert(during.sched_policy == before.sched_policy && during.sched_nice == before.sched_nice);
    assert(during.sched_util_max == before.sched_util_max);
    pid_t pid = fork();
    assert(pid >= 0);
    if (!pid) _exit(attrs().sched_util_min == before.sched_util_min ? 0 : 1);
    int status;
    assert(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && !WEXITSTATUS(status));
    xr_coop_end(&local, XR_COOP_PREFIX);
    struct xr_coop_attr after = attrs();
    assert(!memcmp(&after, &before, sizeof before) && local.restored == 1 && !local.error);
    printf("uclamp_min=%u/%u/%u policy=%u nice=%d child=default\n",
           before.sched_util_min, during.sched_util_min, after.sched_util_min,
           after.sched_policy, after.sched_nice);
}

static void bind_slot(uint32_t op, uint64_t id, uint64_t offset) {
    uint64_t words[] = { (UINT64_C(1) << 32) | XR_RENDER8 | op, id, offset, 0 };
    assert(xr_ring_write(&ring, false, words, sizeof words));
}

static void drain_ring(void) {
    struct xr_hdr tail = { .op = XR_DRAIN, .req = 81 }, got;
    assert(xr_ring_write(&ring, false, &tail, sizeof tail));
    assert(!sv_front(&got, true));
    assert(got.op == tail.op && got.req == tail.req && !got.len && !st_fail);
    assert(atomic_load(&ring.lane[0].consumer) == atomic_load(&ring.lane[0].producer));
}

int main(int argc, char **argv) {
    if (argc == 1) { check_scope(); return 0; }
    if (argc != 4) return 2;
    const char *mode = getenv("YUDI_M2V_TUNE");
    const char *extra = getenv("YUDI_M2V_COOP");
    bool hint = mode && (!strcmp(mode, "coop") ||
                         (!strcmp(mode, "offset") && extra && !strcmp(extra, "1")));
    xr_coop_init(&coop, mode);
    assert(hint == coop.enabled);
    assert(yudi_host_render_v1 && supports_render8());
    xr_ring_init(&ring, 17);
    command_ring = &ring;
    render8_enabled = true;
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
    Xm2vBuffer *buf[2];
    result_kind = K_Xm2vBuffer;
    for (unsigned i = 0; i < 2; i++) {
        buf[i] = xm2v_buffer_new(dev, 4096, 0, NULL);
        assert(buf[i]);
        sv_set(i + 2, buf[i]);
    }
    uint32_t vertex = OP_xm2v_render_encoder_set_vertex_buffer;
    uint32_t fragment = OP_xm2v_render_encoder_set_fragment_buffer;
    bind_slot(vertex, 2, 0);
    bind_slot(fragment, 3, 0);
    drain_ring();
    assert(!coop.raised);
    struct xr_coop_attr before = attrs();
    for (unsigned i = 1; i <= 1024; i++) {
        uint64_t id = 2 + (i / 128) % 2;
        bind_slot(vertex, id, (i % 16) * 256);
        bind_slot(fragment, 5 - id, (i % 8) * 256);
    }
    bind_slot(vertex, 0, 0);
    bind_slot(fragment, 0, 0);
    drain_ring();
    struct xr_coop_attr after = attrs();
    assert(!memcmp(&before, &after, sizeof before));
    assert(!coop.error && coop.raised == hint && coop.restored == coop.raised);
    assert(render_calls == 2052);
    assert(xm2v_render_encoder_set_vertex_buffer(enc, buf[0], 0, 0));
    assert(!xm2v_render_encoder_set_vertex_buffer(enc, buf[0], 4097, 0));
    assert(xm2v_render_encoder_set_vertex_buffer(enc, buf[0], 256, 0));
    assert(xm2v_render_encoder_end(enc));
    assert(xm2v_command_buffer_commit(cb));
    assert(xm2v_command_buffer_wait_until_completed(cb, 5000));
    uint8_t pixels[5][32];
    memset(pixels, 0x5a, sizeof pixels);
    assert(xm2v_texture_get_bytes(tex, pixels, 32, 0, 0, 0, 0, 7, 5, 1, 0, 0));
    for (int y = 0; y < 5; y++) {
        for (int x = 0; x < 7; x++)
            assert(!memcmp(&pixels[y][4*x], (uint8_t[]){0, 0, 255, 255}, 4));
        for (int k = 28; k < 32; k++) assert(pixels[y][k] == 0x5a);
    }
    xm2v_command_buffer_release(cb);
    for (unsigned i = 0; i < 2; i++) xm2v_buffer_release(buf[i]);
    xm2v_texture_release(tex);
    xm2v_queue_release(q);
    xm2v_device_release(dev);
    printf("mode=%s raised=%lu restored=%lu bytes=%lu commands=%lu bounds=ok clear=35 padding=ok\n",
           mode ? mode : "off", coop.raised, coop.restored, coop.bytes, (unsigned long)render_calls);
    return 0;
}
