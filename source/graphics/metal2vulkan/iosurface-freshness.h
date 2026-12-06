#pragma once

#include <stdint.h>

constexpr uint64_t XcmInvalidIOSurfaceGeneration = UINT64_MAX;

inline bool xcmIOSurfaceSameGeneration(uint64_t before, uint64_t after) {
    return before != XcmInvalidIOSurfaceGeneration && before == after;
}
