// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <new>
#include <utility>

static bool xcmIsPartialTexture2DRegion(size_t width, size_t height, size_t x, size_t y,
                                  size_t patchWidth, size_t patchHeight) {
    return x < width && y < height && patchWidth && patchHeight &&
        patchWidth <= width - x && patchHeight <= height - y &&
        (x || y || patchWidth != width || patchHeight != height);
}

struct XcmBGRAPatch {
    std::unique_ptr<uint8_t[]> bytes;
    size_t rowBytes = 0;
    size_t rows = 0;
};

static XcmBGRAPatch xcmSnapshotBGRAPatch(const void *source, size_t rowStride, size_t imageStride,
                                         size_t width, size_t height) {
    if (!source || !width || !height || width > SIZE_MAX / 4) return {};
    const size_t rowBytes = width * 4;
    if (rowStride < rowBytes || height - 1 > (SIZE_MAX - rowBytes) / rowStride) return {};
    const size_t sourceBytes = (height - 1) * rowStride + rowBytes;
    if ((imageStride && imageStride < sourceBytes) ||
        reinterpret_cast<uintptr_t>(source) > UINTPTR_MAX - (sourceBytes - 1)) return {};

    const size_t length = rowBytes * height;
    if (length > PTRDIFF_MAX) return {};
    auto packed = std::unique_ptr<uint8_t[]>(new (std::nothrow) uint8_t[length]);
    if (!packed) return {};
    const auto *src = static_cast<const uint8_t *>(source);
    for (size_t row = 0; row < height; ++row)
        std::memcpy(packed.get() + row * rowBytes, src + row * rowStride, rowBytes);
    return {std::move(packed), rowBytes, height};
}

// Destination is the full plane returned by the already-validated IOSurface layout.
static bool xcmCopyBGRAPatch(const XcmBGRAPatch &patch, void *destination, size_t rowStride,
                             size_t width, size_t height, size_t x, size_t y) {
    if (!patch.bytes || !destination || !xcmIsPartialTexture2DRegion(width, height, x, y, patch.rowBytes / 4, patch.rows))
        return false;
    auto *target = static_cast<uint8_t *>(destination) + y * rowStride + x * 4;
    for (size_t row = 0; row < patch.rows; ++row)
        std::memcpy(target + row * rowStride, patch.bytes.get() + row * patch.rowBytes, patch.rowBytes);
    return true;
}
