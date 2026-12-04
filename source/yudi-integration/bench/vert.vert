// SPDX-License-Identifier: MIT
#version 450
layout(push_constant) uniform PC { float t; } pc;
void main() {
  uint vid = uint(gl_VertexIndex);
  uint tri = vid / 3u;
  uint vi  = vid % 3u;
  uint h = tri * 2654435761u;
  float x = float((h >> 8) & 0xffffu) / 65535.0;
  float y = float((h >> 24) & 0xffu) / 255.0;
  x = x * 2.0 - 1.0;
  y = y * 2.0 - 1.0;
  float s = 0.03;
  vec2 off = vi == 0u ? vec2(0.0, s) : (vi == 1u ? vec2(-s, -s) : vec2(s, -s));
  float wob = 0.05 * sin(pc.t * 0.1 + float(tri & 255u) * 0.3);
  gl_Position = vec4(x + off.x + wob, y + off.y, 0.0, 1.0);
}
