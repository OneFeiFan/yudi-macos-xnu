// SPDX-License-Identifier: MIT
// Trackpad scrolling from the REC display. The phase arrives in the otherwise
// free "discrete" field, the value is already in XnuInput's hi-res unit (one
// third of a pixel). BTN_TOUCH brackets the gesture for macOS.
#pragma once
#include <stdint.h>

enum { BRIDGE_SCROLL_BEGIN = 0x59540001, BRIDGE_SCROLL_MOVE, BRIDGE_SCROLL_END };

// Returns 0 for an ordinary mouse wheel, which keeps its own path.
static inline int bridge_scroll(uint32_t axis, float value, int32_t phase,
                                void (*emit)(uint16_t type, uint16_t code, int32_t value))
{
    if (phase < BRIDGE_SCROLL_BEGIN || phase > BRIDGE_SCROLL_END || axis > 1) return 0;
    const int32_t units = value >= -30000 && value <= 30000 ? (int32_t)value : 0;
    if (phase == BRIDGE_SCROLL_BEGIN) emit(1, 0x14a, 1); // BTN_TOUCH
    if (units) emit(2, axis ? 0x0c : 0x0b, units);        // REL_(H)WHEEL_HI_RES
    if (phase == BRIDGE_SCROLL_END) emit(1, 0x14a, 0);
    emit(0, 0, 0);                                       // SYN_REPORT
    return 1;
}
