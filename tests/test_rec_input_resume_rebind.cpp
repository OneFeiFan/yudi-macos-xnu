// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include "YudiPenHID.h"

static YudiPenHID guest;

extern "C" int hid_flags(const yudi_pen_record *sample) {
    if (sample) {
        for (unsigned i=0; i<3; ++i) {
            assert(sample[i].type==YUDI_PEN_TYPE);
            assert(sample[i].code>>YUDI_PEN_PART_SHIFT==i);
            guest.feed(sample[i].type,sample[i].code,sample[i].data);
        }
        assert(!guest.next);
    }
    return guest.report[0];
}
