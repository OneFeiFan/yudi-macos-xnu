// SPDX-License-Identifier: MIT
#pragma once

#define YUDI_SURFACE_WIDTH 1280U
#define YUDI_SURFACE_HEIGHT 800U
#define YUDI_SURFACE_STRIDE (YUDI_SURFACE_WIDTH * 4U)
#define YUDI_SURFACE_BYTES (YUDI_SURFACE_STRIDE * YUDI_SURFACE_HEIGHT)
#define YUDI_SURFACE_PAGE 16384U
#define YUDI_SURFACE_GROUPS (YUDI_SURFACE_BYTES / YUDI_SURFACE_PAGE)
#define YUDI_SURFACE_PROBE_OP 0x59445110U
#define YUDI_SURFACE_PROBE_SELECTOR 3U
#define YUDI_SURFACE_VERIFY_LEASE_OP 5U

#ifdef _IOW
struct yudi_surface_export {
    unsigned long long positions;
    unsigned int count;
    unsigned int reserved;
};
#define YUDI_SURFACE_EXPORT _IOW('X', 14, struct yudi_surface_export)
#endif

static inline unsigned int yudi_surface_color(unsigned int frame, unsigned int quadrant, unsigned int channel)
{
    return (17U + frame * (7U + channel * 3U) +
            quadrant * (31U + channel * 9U) + channel * 51U) & 255U;
}
