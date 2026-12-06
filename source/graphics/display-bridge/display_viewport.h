/* SPDX-License-Identifier: GPL-3.0 */
#pragma once

#include <stdint.h>

struct display_viewport {
    uint32_t x, y, width, height;
};

static inline struct display_viewport display_viewport(uint32_t source_width,
    uint32_t source_height, uint32_t dest_width, uint32_t dest_height)
{
    uint32_t width = dest_width;
    uint32_t height = dest_height;
    if ((uint64_t)source_width * dest_height > (uint64_t)source_height * dest_width) {
        height = (uint64_t)source_height * dest_width / source_width;
        if (!height)
            height = 1;
    } else {
        width = (uint64_t)source_width * dest_height / source_height;
        if (!width)
            width = 1;
    }
    return (struct display_viewport) {
        .x = (dest_width - width) / 2, .y = (dest_height - height) / 2,
        .width = width, .height = height,
    };
}
