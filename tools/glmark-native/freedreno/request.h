// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "proto.h"
#include "mesh.h"
#define FDGL_MESH_FEATURE UINT64_C(0x4000)
#define FDGL_DRAW_MESH UINT32_C(0x46444732)
// Local experiment only. Use an unassigned optional bit in a fresh v4
// session. Never send an unknown op to the production Metal worker.
#define FDGL_FEATURE UINT64_C(0x8000)
#define FDGL_DRAW2 UINT32_C(0x46444731)
struct fdgl_ink { unsigned char rgba[2][4]; };
struct fdgl_pixels { unsigned char rgba[2][2][4]; };
struct fdgl_request { struct xr_hdr header; struct fdgl_ink ink; };
struct fdgl_response { struct xr_ans header; struct fdgl_pixels pixels; };
_Static_assert(sizeof(struct fdgl_request)==32 && sizeof(struct fdgl_response)==32,
               "v4 test ABI");
struct fdgl_batch { struct fdgl_request q; struct fdgl_mesh mesh; };
_Static_assert(sizeof(struct fdgl_batch)==336,"v4 mesh batch");
int fdgl_draw(const struct fdgl_ink *, const struct fdgl_mesh *, struct fdgl_pixels *);
