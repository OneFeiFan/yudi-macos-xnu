// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>

// The snapshot is copied by value. No GPU object or reference crosses the gate.
struct YudiWriter {
    enum : uint32_t { Unknown, Tracked, Busy, Lost };
    uint64_t stamp, target, completed;
    uint32_t state;

    bool defer() const { return state == Busy || state == Lost || completed < target; }
    bool changed(const YudiWriter &later) const {
        return later.defer() || stamp != later.stamp || state != later.state;
    }
};

extern "C" void yudi_gpu_scanout_writer(const void *surface, YudiWriter *out);
