#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <mutex>

namespace yudi::composition {

class Budget {
    std::mutex lock_;
    uint64_t epoch_ = 0;
    unsigned used_ = 0;

public:
    bool take(uint64_t epoch, unsigned limit) {
        if (!epoch) return false;
        std::lock_guard<std::mutex> guard(lock_);
        if (epoch < epoch_) return false;
        if (epoch != epoch_) {
            epoch_ = epoch;
            used_ = 0;
        }
        if (used_ >= limit) return false;
        ++used_;
        return true;
    }
};

inline uint64_t object_id(std::atomic<uint64_t> &identity, std::atomic<uint64_t> &sequence) {
    auto known = identity.load(std::memory_order_relaxed);
    if (known) return known;
    const auto made = sequence.fetch_add(1, std::memory_order_relaxed) + 1;
    return identity.compare_exchange_strong(known, made, std::memory_order_relaxed) ? made : known;
}

struct SurfacePixels {
    uint32_t hash = 2166136261u;
    uint32_t transparent = 0;
    uint32_t opaque = 0;
    uint32_t marked[7] = {};
    bool valid = false;
};

static inline uint32_t bgra(const uint8_t *pixel) {
    return uint32_t(pixel[0]) | uint32_t(pixel[1]) << 8 |
           uint32_t(pixel[2]) << 16 | uint32_t(pixel[3]) << 24;
}

inline SurfacePixels sample(const uint8_t *base, size_t width, size_t height,
                            size_t pitch, size_t available) {
    SurfacePixels out;
    if (!base || !width || !height || width > SIZE_MAX / 4) return out;
    const auto row_bytes = width * 4;
    if (pitch < row_bytes || row_bytes > available ||
        height - 1 > (available - row_bytes) / pitch) return out;
    const auto scale = [](size_t extent, size_t numerator, size_t denominator) {
        return extent / denominator * numerator + (extent % denominator) * numerator / denominator;
    };
    const auto at = [=](size_t x, size_t y) { return bgra(base + y * pitch + x * 4); };
    for (size_t y = 0; y < 8; ++y) {
        for (size_t x = 0; x < 8; ++x) {
            const auto pixel = at(scale(width, x * 2 + 1, 16), scale(height, y * 2 + 1, 16));
            out.hash = (out.hash ^ pixel) * 16777619u;
            const auto alpha = pixel >> 24;
            out.transparent += alpha == 0;
            out.opaque += alpha == 255;
        }
    }
    // Normalized positions for the observed top toolbar material. Midcrop alpha
    // also makes the wider grid informative on differently sized IOSurfaces.
    const size_t cols[] = {228, 255, 312, 379, 400, 520, 745};
    for (size_t i = 0; i < 7; ++i) {
        out.marked[i] = at(scale(width, cols[i], 1280), scale(height, 42, 800));
    }
    out.valid = true;
    return out;
}

} // namespace yudi::composition

