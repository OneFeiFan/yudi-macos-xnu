// SPDX-License-Identifier: GPL-2.0-or-later
// Host-side candidate for ONE known position + color triangle pipeline.
// Never use this with an arbitrary Metal PSO. Vertex/primitive IDs, queries,
// side effects, multiple streams or a state change invalidate the merge.
#pragma once
#include <stdint.h>
#include <stdbool.h>
// Include after the existing client protocol headers.

struct xr_fixed_pass {
    uint32_t encoder;
    uint64_t pipeline, vertex, capacity;
};
struct xr_draw {
    uint64_t cursor, consumed, offset;
    uint32_t count, draws;
};

static inline uint64_t xr_field(const uint8_t *p)
{
    uint64_t value;
    memcpy(&value, p, sizeof(value));
    return value;
}

// Scan an immutable prefix owned by just one side. No object lookup per draw,
// no extra command array. Never step into the first record of the next pass.
static inline bool xr_triangle_prefix(struct xr_ring *ring, uint64_t token,
                                      struct xr_fixed_pass pass, uint64_t cursor,
                                      uint64_t ready, struct xr_draw *result)
{
    if (!pass.encoder || !pass.pipeline || !pass.vertex || pass.pipeline == pass.vertex ||
        pass.encoder == pass.pipeline || pass.encoder == pass.vertex ||
        !xr_ring_valid(ring, token) || !xr_ring_supports(ring, XR_CAP_RENDER8) ||
        atomic_load_explicit(&ring->render_schema, memory_order_relaxed) != XR_RENDER8_SCHEMA)
        return false;

    size_t pos = cursor & (XR_CHANNEL - 1);
    if (ready > XR_CHANNEL || ready < 64) return false;
    if (ready > XR_CHANNEL - pos) ready = XR_CHANNEL - pos;
    if (ready < 64) return false;

    const uint8_t *p = ring->bytes[0] + pos;
    const uint64_t key = ((uint64_t)pass.encoder << 32) | XR_RENDER8;
    if (xr_field(p) != (key | OP_xm2v_render_encoder_set_pipeline) ||
        xr_field(p + 8) != pass.pipeline) return false;

    struct xr_draw draw = {.cursor = cursor, .consumed = 16};
    // Exact layout of xr_join_vertex_draw. Only slot zero, triangle list,
    // one instance, base instance zero. 2 floats + 4 normalized color bytes.
    const uint64_t options = (3u << 8) | (1u << 16);
    const unsigned stride = 12;
    uint64_t limit = 0;
    while (ready - draw.consumed >= 8) {
        const uint8_t *record = p + draw.consumed;
        uint64_t op = xr_field(record);
        if (op == (key | OP_xm2v_render_encoder_end)) {
            if (!draw.draws || !xr_ring_valid(ring, token)) return false;
            draw.consumed += 8;
            *result = draw;
            return true;
        }
        if (op != (key | XR_VERTEX_DRAW) || ready - draw.consumed < 40 ||
            xr_field(record + 8) != pass.vertex || xr_field(record + 24) != options)
            return false;

        uint64_t base = xr_field(record + 16), range = xr_field(record + 32);
        uint32_t first = (uint32_t)range, n = range >> 32;
        if ((base & 3) || base > pass.capacity || !n || n % 3 ||
            n > UINT32_MAX - draw.count ||
            (uint64_t)first + n > (pass.capacity - base) / stride)
            return false;
        uint64_t start = base + (uint64_t)first * stride;
        if (!draw.draws) draw.offset = start;
        else if (limit != start) return false;
        limit = start + (uint64_t)n * stride;
        draw.draws++;
        draw.count += n;
        draw.consumed += 40;
    }
    return false;
}

// The sole consumer never advances the cursor on rejection. That leaves
// ordinary commands, complete with callbacks, for the existing renderer.
static inline bool xr_try_triangles(struct xr_ring *ring, uint64_t token,
                                    struct xr_fixed_pass pass, struct xr_draw *result)
{
    if (!ring) return false;
    struct xr_lane *lane = &ring->lane[0];
    uint64_t cursor = atomic_load_explicit(&lane->consumer, memory_order_relaxed);
    uint64_t ready = atomic_load_explicit(&lane->producer, memory_order_acquire) - cursor;
    return xr_triangle_prefix(ring, token, pass, cursor, ready, result);
}
