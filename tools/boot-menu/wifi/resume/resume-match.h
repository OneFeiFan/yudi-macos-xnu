// SPDX-License-Identifier: MIT
#pragma once
#include "scan-client.h"

// Bound once at the end of a successful IOResources start. No pointers,
// service retains or extra timers persist between Ethernet worker polls.
struct YwRadioBinding {
    yw_station id{};
    unsigned valid = 0;
    void bind(const yw_station &station)
    {
        id = station;
        __atomic_store_n(&valid, 1u, __ATOMIC_RELEASE);
    }
    bool current(const yw_station &station, bool &ready) const
    {
        ready = __atomic_load_n(&valid, __ATOMIC_ACQUIRE) != 0;
        return ready && yw_same_station(&id, &station);
    }
};

struct YwMatchWatch {
    UInt64 next = 0, second = 0;
    yw_station observed{};
    unsigned attempts = 0;
    bool confirmed = false;
    void poll(IOService *);
    void close(IOService *);
};
