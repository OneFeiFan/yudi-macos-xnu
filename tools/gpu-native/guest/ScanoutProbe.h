// SPDX-License-Identifier: MIT
#pragma once
#include "GpuDevice.h"
#include "ScanoutWriter.h"

// Same surface index and ordering as GpuDevice::waitSurface(). The display
// workloop must not take a sleeping lock or wait for a GPU interrupt.
struct YudiScanoutProbe {
    static YudiWriter read(GpuDevice &device, const void *surface)
    {
        YudiWriter state{};
        if (device.lost()) {
            state.state = YudiWriter::Lost;
            return state;
        }
        if (!device.lock_.tryLock()) {
            state.state = YudiWriter::Busy;
            return state;
        }
        for (const GpuSurface *s = device.surfaces_; s; s = s->next) {
            if (s->surface != surface)
                continue;
            if (s->written.timeline) {
                state.state = YudiWriter::Tracked;
                state.stamp = s->scanout_stamp;
                state.target = s->written.value;
                state.completed = s->written.timeline->reached();
            }
            break;
        }
        device.lock_.unlock();
        if (device.lost())
            state.state = YudiWriter::Lost;
        return state;
    }
};
