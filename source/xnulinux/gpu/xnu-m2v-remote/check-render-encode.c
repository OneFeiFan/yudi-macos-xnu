// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only test of the generated guest encoder. Link xnu-view.c and
// test-xnu.c as in build-ring-host.sh --model. No process or GPU needed.
#include "client.c"
#include <assert.h>

static struct xr_ring ring;
static uint8_t staging[XR_OUT];

static void check_wire(uint64_t start, uint64_t caps, uint64_t schema, uint64_t id,
                       size_t available, bool compact) {
    xr_ring_init(&ring, 17);
    command_view.base = &ring;
    xr_out = staging;
    assert(!xr_batch.staged && !xr_outn);
    atomic_store(&ring.lane[0].consumer, start + available - XR_CHANNEL);
    atomic_store(&ring.lane[0].producer, start);
    atomic_store(&ring.render_schema, schema);
    atomic_store(&ring.capabilities, caps);
    struct xh enc = {.kind = K_Xm2vRenderEncoder, .id = id};
    assert(xm2v_render_encoder_set_scissor((void *)&enc, 9, 11, 13, 15));
    assert(atomic_load(&ring.lane[0].producer) == start);
    size_t len = compact ? 40 : 64;
    assert(xr_outn == len);
    // Simulate retirement of prior records before publishing a private tail.
    atomic_store(&ring.lane[0].consumer, start);
    xr_flush();
    assert(atomic_load(&ring.lane[0].producer) == start + len);
    uint8_t bytes[64];
    assert(xr_ring_read(&ring, false, bytes, len));
    if (compact) {
        uint32_t prefix[] = {XR_RENDER8 | OP_xm2v_render_encoder_set_scissor, (uint32_t)id};
        assert(!memcmp(bytes, prefix, sizeof prefix));
    } else {
        struct xr_hdr old = {OP_xm2v_render_encoder_set_scissor, 0, 40, 0};
        assert(!memcmp(bytes, &old, sizeof old));
        assert(!memcmp(bytes + sizeof old, &id, sizeof id));
    }
    uint64_t expected[] = {9, 11, 13, 15};
    assert(!memcmp(bytes + len - sizeof expected, expected, sizeof expected));
    assert(atomic_load(&ring.lane[0].consumer) == start + len);
}

int main(void) {
    uint64_t mask = XR_CAP_TAG | XR_CAP_RENDER8, schema = XR_RENDER8_SCHEMA;
    check_wire(7, mask, schema, 123, XR_CHANNEL, true);
    check_wire(XR_CHANNEL - 40, mask, schema, 123, XR_CHANNEL, true);
    check_wire(9, mask, schema, UINT32_MAX, 40, true);
    check_wire(7, mask, schema, UINT64_C(1) << 32, XR_CHANNEL, false);
    check_wire(9, mask, schema, 123, 39, false);
    check_wire(XR_CHANNEL - 39, mask, schema, 123, XR_CHANNEL, false);
    check_wire(0, 0, 0, 123, XR_CHANNEL, false);
    check_wire(0, XR_CAP_RENDER8, schema, 123, XR_CHANNEL, false);
    check_wire(0, XR_CAP_TAG | XR_CAP_SHARED_PLANE, schema, 123, XR_CHANNEL, false);
    check_wire(0, mask, schema ^ 1, 123, XR_CHANNEL, false);
    assert(xr_fixed_bytes(OP_BUFFER_SHARED) == 0);
    assert(offsetof(struct xr_ring, bytes) == 16384 && sizeof ring == 540672);
    puts("PASS 3 compact encodings, 7 v4 fallbacks, delayed publication and unchanged ring ABI");
    return 0;
}
