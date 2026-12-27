// SPDX-License-Identifier: GPL-2.0-or-later
// Fullscreen triangle. The entry names also select the public AIR fixture.
#include <metal_stdlib>
using namespace metal;
struct Clip { float4 position [[position]]; };
vertex Clip cfb_dn_full(uint id [[vertex_id]]) {
    float2 xy = float2((id << 1u) & 2u, id & 2u) * 2.0f - 1.0f;
    return Clip{float4(xy, 0.5f, 1.0f)};
}
[[early_fragment_tests]]
fragment float4 cfb_dn_red_early() { return float4(1.0f, 0.0f, 0.0f, 1.0f); }
fragment float4 yudi_blue() { return float4(0.0f, 0.0f, 1.0f, 1.0f); }
