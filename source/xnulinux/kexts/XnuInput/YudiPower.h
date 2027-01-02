// SPDX-License-Identifier: GPL-2.0-only
// The tablet's battery in the input stream, next to keys and pen. Linux owns
// the charger and the gauge, macOS only shows what they say. Values come one
// record each and count once the last one, commit, has come. See power.go.
#pragma once
#include <stdint.h>

enum {
    YUDI_POWER_TYPE = 0x5951,
    YUDI_POWER_PERCENT = 1,  // 0..100
    YUDI_POWER_ONLINE,       // a charger is connected
    YUDI_POWER_CHARGING,
    YUDI_POWER_MINUTES,      // to empty, or to full while charging, 0: unknown
    YUDI_POWER_MILLIVOLT,
    YUDI_POWER_MILLIAMP,     // negative while it drains
    YUDI_POWER_FULL_MAH,
    YUDI_POWER_DESIGN_MAH,
    YUDI_POWER_CYCLES,
    YUDI_POWER_DECIKELVIN,
    YUDI_POWER_COMMIT,       // the number of values before it
    YUDI_POWER_SLEEP = 32,   // by itself: the power key, with the panel lit
};

struct YudiPower {
    int32_t value[YUDI_POWER_COMMIT];
    uint32_t seen;

    // True when a whole and sensible state has arrived.
    bool feed(uint16_t code, int32_t v, YudiPower &out)
    {
        static const int32_t limit[YUDI_POWER_COMMIT][2] = {
            {0, 0}, {0, 100}, {0, 1}, {0, 1}, {0, 5999}, {0, 20000}, {-20000, 20000}, {0, 30000}, {0, 30000}, {0, 10000}, {0, 4000}};
        if (code > 0 && code < YUDI_POWER_COMMIT) {
            if (v < limit[code][0] || v > limit[code][1]) v = 0, seen |= 1u << 31;
            value[code] = v;
            seen |= 1u << code;
            return false;
        }
        const bool whole = code == YUDI_POWER_COMMIT && v == YUDI_POWER_COMMIT - 1 && seen == (1u << YUDI_POWER_COMMIT) - 2;
        if (whole) out = *this;
        *this = {};
        return whole;
    }
};
