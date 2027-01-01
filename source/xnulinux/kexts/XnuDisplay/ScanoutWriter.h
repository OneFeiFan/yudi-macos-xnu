// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>

// The snapshot is copied by value. No GPU object or reference crosses the gate.
struct YudiWriter {
    enum : uint32_t { Unknown, Tracked, Busy, Lost };
    uint64_t stamp, target, completed;
    uint32_t state;
    uint32_t producer = 0;

    bool defer() const { return state == Busy || state == Lost || completed < target; }
    bool changed(const YudiWriter &later) const {
        return later.defer() || stamp != later.stamp || state != later.state;
    }
};

extern "C" void yudi_gpu_scanout_writer(const void *surface, YudiWriter *out);

// A panel pin is an opaque, single-owner token. It prevents both a later
// GPU write and destruction of the corresponding GpuSurface until unpin.
// Neither call waits for the scheduler or the display controller.
extern "C" void *yudi_gpu_panel_pin(const void *surface, YudiWriter *out);
extern "C" void yudi_gpu_panel_unpin(void *pin);

class IOTimerEventSource;
extern "C" bool yudi_gpu_panel_listen(IOTimerEventSource *, unsigned *);
extern "C" void yudi_gpu_panel_arm();
extern "C" bool yudi_gpu_panel_due();
extern "C" bool yudi_gpu_panel_written(unsigned seq);
extern "C" void yudi_gpu_panel_ring(unsigned);
