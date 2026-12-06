#pragma once

#include <stdint.h>

struct YudiScanoutFingerprint {
    uint32_t hash;
    uint32_t lit;
};

static inline bool yudi_scanout_sample_seed(uint32_t seed)
{
    return seed <= 12 || seed % 16 == 0;
}

static inline uint64_t yudi_scanout_sample_coordinate(uint64_t extent, uint64_t cell)
{
    const uint64_t factor = 2 * cell + 1;
    return extent / 16 * factor + extent % 16 * factor / 16;
}

// Both callers have already validated the backing extent and row stride.
static inline YudiScanoutFingerprint yudi_scanout_fp(const uint8_t *bytes, uint64_t width,
                                                     uint64_t height, uint64_t stride)
{
    YudiScanoutFingerprint result{2166136261u, 0};
    for (uint64_t row = 0; row < 8; ++row) {
        const auto *line = bytes + yudi_scanout_sample_coordinate(height, row) * stride;
        for (uint64_t col = 0; col < 8; ++col) {
            const auto *pixel = line + yudi_scanout_sample_coordinate(width, col) * 4;
            const uint32_t rgb = uint32_t(pixel[0]) | uint32_t(pixel[1]) << 8 | uint32_t(pixel[2]) << 16;
            result.hash = (result.hash ^ rgb) * 16777619u;
            result.lit += rgb != 0;
        }
    }
    return result;
}
