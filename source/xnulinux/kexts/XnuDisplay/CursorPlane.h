// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// After console handoff in fixed shared mode the boot scanout is idle.
// Its first 65560 bytes carry UI1, under the existing xnufb sequence.
// This is independent of the three leased desktop DMA-BUFs.
enum { YC_MAGIC = 0x31435559, YC_WIDTH = 1280, YC_HEIGHT = 800, YC_SIDE = 128 };
struct yc_header {
    uint32_t magic, serial, visible, surface;
    int32_t x, y;
};
struct yc_frame {
    struct yc_header header;
    uint32_t bgra[YC_SIDE * YC_SIDE];
};

static inline int yc_valid(const struct yc_header *h)
{
    return h->magic == YC_MAGIC && h->serial && h->visible <= 1 &&
           (!h->visible || (h->surface && h->x >= 0 && h->x <= YC_WIDTH - YC_SIDE &&
                            h->y >= 0 && h->y <= YC_HEIGHT - YC_SIDE));
}

static inline int yc_layout_ok(uint64_t width, uint64_t height, uint64_t stride,
                               uint64_t base, uint64_t length)
{
    return width == YC_SIDE && height == YC_SIDE && stride >= YC_SIDE * 4 &&
           base <= length && stride <= (length - base) / YC_SIDE;
}
