// SPDX-License-Identifier: BSD-2-Clause-Patent
// The host's input_in relay transports complete 8-byte records. A pen sample
// occupies three consecutive private records. No EV_KEY or EV_ABS fragments
// can leak into the existing mouse path, including on a non-pen guest.
#pragma once
#include <stdint.h>

enum {
    YUDI_PEN_TYPE=0x5950, YUDI_PEN_SEQ_MASK=0x3fff, YUDI_PEN_PART_SHIFT=14,
    YUDI_PEN_TIP=1, YUDI_PEN_BARREL=2, YUDI_PEN_SECONDARY=4, YUDI_PEN_IN_RANGE=8,
    YUDI_PEN_COORD_MAX=32767, YUDI_PEN_PRESSURE_MAX=16383,
    YUDI_PEN_REFRESH_MS=1000, YUDI_PEN_TIMEOUT_MS=3000
};

struct yudi_pen_record {
    uint16_t type, code; // high two bits of code are the part, low 14 the sequence
    uint32_t data;
};
struct yudi_pen_sample {
    uint16_t x, y, pressure;
    int8_t tilt_x, tilt_y;
    uint8_t flags, distance;
};

// Keep the whole sample in one append. Readers may split on any record.
static inline void yudi_pen_encode(const struct yudi_pen_sample *s, uint16_t seq,
                                   struct yudi_pen_record records[3]) {
    for (unsigned i=0;i<3;i++) {
        records[i].type=YUDI_PEN_TYPE;
        records[i].code=(uint16_t)((i<<YUDI_PEN_PART_SHIFT)|(seq & YUDI_PEN_SEQ_MASK));
    }
    records[0].data=(uint32_t)s->x | ((uint32_t)s->y<<16);
    records[1].data=(uint32_t)s->pressure | ((uint32_t)(uint8_t)s->tilt_x<<16) |
                    ((uint32_t)(uint8_t)s->tilt_y<<24);
    records[2].data=(uint32_t)s->flags | ((uint32_t)s->distance<<8);
}
