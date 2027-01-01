// SPDX-License-Identifier: MIT
#pragma once
#include "GpuDevice.h"
#include "ScanoutWriter.h"

// Same surface index and ordering as GpuDevice::waitSurface(). The display
// workloop must not take a sleeping lock or wait for a GPU interrupt.
struct YudiScanoutProbe {
    static YudiWriter read(GpuDevice &device, const void *surface, void **pin = nullptr,
                           const uint32_t *accepted = nullptr, GpuMoment *waiting = nullptr)
    {
        if (pin) *pin = nullptr;
        YudiWriter state{};
        if (device.lost()) {
            state.state = YudiWriter::Lost;
            return state;
        }
        if (!device.lock_.tryLock()) {
            state.state = YudiWriter::Busy;
            return state;
        }
        for (GpuSurface *s = device.surfaces_; s; s = s->next) {
            if (s->surface != surface)
                continue;
            if (s->written.timeline) {
                state.state = YudiWriter::Tracked;
                state.stamp = s->scanout_stamp;
                state.target = s->written.value;
                state.completed = s->written.timeline->reached();
                const unsigned seq=s->panel_seq;
                const bool inflight=state.completed<state.target;
                // Only a placed writer whose exact KGSL sync_file has already
                // been retained may be handed off before its timeline advances.
                if (pin && accepted && seq && inflight &&
                    __atomic_load_n(accepted+seq%64,__ATOMIC_ACQUIRE)==seq)
                    state.producer=seq;
                if (pin && (!inflight || state.producer) && s->pages == GpuSurfacePages::Wired) {
                    // The last writer check and install share the scheduler
                    // lock. Another writer can be submitted, but not placed.
                    unsigned free = 0;
                    if (__atomic_compare_exchange_n(&s->panel_lease, &free, 1, false,
                                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
                        *pin = s;
                }
                if (waiting && pin && !*pin && inflight) {
                    *waiting=s->written;
                    waiting->timeline->retain();
                }
            }
            break;
        }
        device.lock_.unlock();
        if (device.lost()) {
            if (pin && *pin) {
                unpin(device, *pin);
                *pin = nullptr;
            }
            state.state = YudiWriter::Lost;
        }
        return state;
    }

    static void unpin(GpuDevice &device, void *pin)
    {
        auto *s = static_cast<GpuSurface *>(pin);
        // The sweeper can reclaim s immediately after this exchange.
        // The CAS in ringFor either observes 0 or has registered the wakeup.
        if (__atomic_exchange_n(&s->panel_lease, 0, __ATOMIC_ACQ_REL) == 2)
            GpuCallEnter(device.worker_);
    }
};
