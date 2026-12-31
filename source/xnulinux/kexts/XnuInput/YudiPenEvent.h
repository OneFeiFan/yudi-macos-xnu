// SPDX-License-Identifier: GPL-2.0-only
// The pen's report as the values of a digitizer event.
//
// WindowServer's translation takes the pressure and tilt of a digitizer event
// as integers in the domain of NXTabletPointData, 0..65535 and -32767..32767.
// Apple's HID driver fills in 0..1 and degrees, so a pen that is only described
// by a report descriptor always arrives there without pressure. See
// https://developer.apple.com/forums/thread/845787 (FB24785043).
#pragma once
#include "YudiPenHID.h"

struct YudiPenEvent {
    int32_t x, y;            // 16.16, 0..1 across the screen
    int32_t pressure;        // 0..65535, at least 1 while the tip is down
    int32_t tiltX, tiltY;    // -32767..32767 for -90..90 degrees
    uint32_t buttons;        // tip, barrel, second barrel
    bool inRange, touch;

    static YudiPenEvent from(const uint8_t (&r)[10])
    {
        YudiPenEvent e{};
        e.inRange = r[0] & YUDI_PEN_IN_RANGE;
        e.touch = e.inRange && (r[0] & YUDI_PEN_TIP);
        e.buttons = e.inRange ? r[0] & (YUDI_PEN_TIP | YUDI_PEN_BARREL | YUDI_PEN_SECONDARY) : 0;
        e.x = (int32_t)(((uint32_t)(r[1] | r[2] << 8) * 65536u) / YUDI_PEN_COORD_MAX);
        e.y = (int32_t)(((uint32_t)(r[3] | r[4] << 8) * 65536u) / YUDI_PEN_COORD_MAX);
        if (e.touch) {
            e.pressure = (int32_t)(((uint32_t)(r[5] | r[6] << 8) * 65535u) / YUDI_PEN_PRESSURE_MAX);
            if (!e.pressure) e.pressure = 1;
        }
        if (e.inRange) {
            e.tiltX = (int8_t)r[7] * 32767 / 90;
            e.tiltY = (int8_t)r[8] * 32767 / 90;
        }
        return e;
    }
};
