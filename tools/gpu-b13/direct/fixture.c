// SPDX-License-Identifier: GPL-2.0-or-later
// Offline producer only. Reuse the actual B13 client, IDs and compact encoder.
// No new commands, socket or transport. A real desktop session is never opened.
struct xr_ring;
static void xr_fold_private(struct xr_ring *, unsigned long long);
#include "client.c"
#include "select.h"
#include <assert.h>

static struct xr_ring ring;
static uint8_t staging[XR_OUT];
static const uint64_t token = 17;
static struct xr_fixed_pass pass;
static bool read_pass(struct xr_draw *out)
{
    return xr_try_triangles(&ring, token, pass, out);
}

// This short-lived capability belongs only to our known test PSO. Its numeric
// ID is not a portable shader identity. Never infer eligibility from IDs alone.
static bool known_pass;

static void xr_fold_private(struct xr_ring *r, unsigned long long pos)
{
    struct xr_draw draw;
    if (!known_pass || xr_dead || xr_outn <= 64 ||
        !xr_triangle_prefix(r, token, pass, pos, xr_outn, &draw) ||
        draw.consumed != xr_outn || draw.draws < 2) return;
    // All records are still private and contiguous. Retain the pipeline,
    // the first binding and the existing end marker. First vertex is folded
    // into the byte offset only for this shader with no vertex/draw builtins.
    uint8_t *p = r->bytes[0] + (pos & (XR_CHANNEL - 1));
    xr_u64(p + 32, draw.offset);
    xr_u64(p + 48, (uint64_t)draw.count << 32);
    memcpy(p + 56, p + xr_outn - 8, 8);
    xr_outn = xr_batch.staged = xr_batch.direct = 64;
    xr_batch.vertex_end = 0;
}

static void produce(bool eligible, bool gap)
{
    xr_ring_init(&ring, token);
    command_view.base = &ring;
    xr_out = staging;
    atomic_store(&ring.render_schema, XR_RENDER8_SCHEMA);
    atomic_store(&ring.capabilities, XR_CAP_TAG | XR_CAP_RENDER8);
    struct xh *enc = xr_new(K_Xm2vRenderEncoder, NULL);
    struct xh *pso = xr_new(K_Xm2vRenderPipeline, NULL);
    struct xh *vb = xr_new(K_Xm2vBuffer, NULL);
    pass = (struct xr_fixed_pass){enc->id, pso->id, vb->id, 108};
    Xm2vRenderEncoder *e = (void *)enc;
    if (!xm2v_render_encoder_set_pipeline(e, (void *)pso)) abort();
    for (uint64_t i = 0; i < 3; i++) {
        if (!xm2v_render_encoder_set_vertex_buffer(e, (void *)vb, i == 2 ? (gap ? 68 : 72) : 0, 0) ||
            !xm2v_render_encoder_draw_primitives(e, 3, i == 1 ? 3 : 0, 3, 1, 0)) abort();
    }
    if (!xm2v_render_encoder_end(e)) abort();
    xr_lock();
    known_pass = eligible;
    xr_flush();
    known_pass = false;
    xr_unlock();
    // xr_free only recycles the test client's local handles after encoding.
    xr_free(pso);
    xr_free(vb);
}

#ifdef XR_CHECK_DIRECT
static void refuse(void)
{
    struct xr_draw out = {.consumed = 91};
    uint64_t before = atomic_load(&ring.lane[0].consumer);
    assert(!read_pass(&out) && out.consumed == 91);
    assert(atomic_load(&ring.lane[0].consumer) == before);
}

static void change(unsigned off, uint64_t bad)
{
    uint8_t *p = ring.bytes[0] + off;
    uint64_t old = xr_field(p);
    memcpy(p, &bad, 8);
    refuse();
    memcpy(p, &old, 8);
}

int main(void)
{
    produce(false, false);
    struct xr_draw draw;
    struct xr_lane *lane = &ring.lane[0];
    uint64_t bytes = atomic_load(&lane->producer);
    assert(bytes == 144 && read_pass(&draw) && draw.consumed == bytes);
    assert(draw.offset == 0 && draw.count == 9 && draw.draws == 3);
    assert(!atomic_load(&lane->consumer));
    // Reference fetch addresses from all three unmerged records.
    for (unsigned i = 0; i < 9; i++) {
        const uint8_t *record = ring.bytes[0] + 16 + (i / 3) * 40;
        uint64_t offset = xr_field(record + 16);
        uint32_t first = xr_field(record + 32);
        assert(draw.offset + 12 * i == offset + 12 * (first + i % 3));
    }
    for (unsigned i = 0; i < bytes; i++) {
        atomic_store(&lane->producer, i);
        refuse();
    }
    atomic_store(&lane->producer, XR_CHANNEL + 1);
    refuse();
    atomic_store(&lane->producer, bytes);
    change(0, 0); change(8, pass.pipeline + 8);
    change(16, xr_field(ring.bytes[0] + 16) + (1ull << 32));
    change(24, pass.vertex + 1);
    change(32, UINT64_MAX - 3);
    change(40, (1u << 16) | (4u << 8));
    change(40, (2u << 16) | (3u << 8));
    change(40, (1u << 16) | (3u << 8) | 1);
    change(48, 2ull << 32);
    change(48, UINT64_MAX);
    change(88, 3ull << 32); // Earlier triangles overlap.
    change(112, 68);
    change(136, 0);
    pass.capacity--;
    refuse();
    pass.capacity++;
    atomic_store(&ring.render_schema, 0);
    refuse();
    atomic_store(&ring.render_schema, XR_RENDER8_SCHEMA);
    atomic_store(&ring.capabilities, 0);
    refuse();
    atomic_store(&ring.capabilities, XR_CAP_TAG | XR_CAP_RENDER8);
    uint8_t snapshot[144];
    memcpy(snapshot, ring.bytes[0], bytes);
    // A pass straddling the ring tail goes to the unchanged decoder.
    memcpy(ring.bytes[0] + XR_CHANNEL - 64, snapshot, 64);
    atomic_store(&lane->consumer, XR_CHANNEL - 64);
    atomic_store(&lane->producer, XR_CHANNEL - 64 + bytes);
    refuse();
    // Previous payloads can leave this record unaligned. Leave the next
    // record to its owner even when part of it is already available.
    memcpy(ring.bytes[0] + 3, snapshot, bytes);
    atomic_store(&lane->consumer, 3);
    atomic_store(&lane->producer, 3 + bytes + 4);
    assert(read_pass(&draw) && draw.cursor == 3 && draw.consumed == bytes);
    xr_ring_stop(&ring);
    refuse();
    produce(true, true);
    assert(atomic_load(&lane->producer) == 144);
    refuse();
    produce(true, false);
    assert(atomic_load(&lane->producer) == 64 && read_pass(&draw));
    assert(draw.consumed == 64 && draw.draws == 1 && draw.count == 9 && draw.offset == 0);
    assert(xr_field(ring.bytes[0] + 48) == (9ull << 32));
    puts("B13 client: 144 -> 64 published bytes, 3 draws + 3 bindings -> 1 draw + 1 binding; "
         "9 fetch addresses equal; partial, mixed, overflow, wrap and stop rejected");
    return 0;
}
#else
#include "air-pass.inc"
extern int yudi_run_triangles(uint64_t offset, uint32_t count);
int main(int argc, char **argv)
{
#ifdef XR_CPU_AIR
    return yudi_air_test(argc, argv);
#else
    if (argc > 1) return yudi_air_test(argc, argv);
    produce(true, false);
    struct xr_draw draw;
    if (!read_pass(&draw) || draw.draws != 1 || draw.count != 9 ||
        draw.consumed != atomic_load(&ring.lane[0].producer)) return 2;
    int ret = yudi_run_triangles(draw.offset, draw.count);
    if (!ret) atomic_store_explicit(&ring.lane[0].consumer, draw.cursor + draw.consumed, memory_order_release);
    return ret;
#endif
}
#endif
