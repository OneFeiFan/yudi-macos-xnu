// SPDX-License-Identifier: MIT
#pragma once
// One bounded, pointer-free input for the offscreen experiment. Draws source
// vertices 0..2, then 3..5. Each readback returns both framebuffer halves.
struct fdgl_mesh {
    float xy[6][2];
    char vertex[128], fragment[128];
};
_Static_assert(sizeof(float)==4 && sizeof(struct fdgl_mesh)==304,"mesh layout");
