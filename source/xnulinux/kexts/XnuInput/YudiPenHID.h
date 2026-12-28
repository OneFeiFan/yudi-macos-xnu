// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "YudiPenWire.h"

static_assert(sizeof(yudi_pen_record)==8, "input_in record size");

// USB HID Usage Tables 1.5, Digitizers page. Independent application
// collection, no report ID. Z is normalized distance, not millimetres.
static constexpr uint8_t yudiPenDescriptor[] = {
    0x05,0x0d, 0x09,0x02, 0xa1,0x01, 0x09,0x20, 0xa1,0x00, // Pen, Stylus
    0x09,0x42, 0x09,0x44, 0x09,0x5a, 0x09,0x32, // tip, two barrels, in range
    0x15,0x00, 0x25,0x01, 0x75,0x01, 0x95,0x04, 0x81,0x02,
    0x75,0x04, 0x95,0x01, 0x81,0x03, // padding
    0x05,0x01, 0x09,0x30, 0x09,0x31, 0x26,0xff,0x7f, 0x75,0x10, 0x95,0x02, 0x81,0x02,
    0x05,0x0d, 0x09,0x30, 0x26,0xff,0x3f, 0x95,0x01, 0x81,0x02, // tip pressure
    0xa4, 0x09,0x3d, 0x09,0x3e, 0x15,0xa6, 0x25,0x5a, 0x35,0xa6, 0x45,0x5a,
    0x65,0x14, 0x75,0x08, 0x95,0x02, 0x81,0x02, 0xb4, // signed tilt in degrees
    0x05,0x01, 0x09,0x32, 0x26,0xff,0x00, 0x75,0x08, 0x81,0x02, // Z
    0xc0,0xc0
};

// No floating point or allocation in the decoder. A true return means one
// complete changed report. An unrelated event must still reach the old path.
struct YudiPenHID {
    uint8_t report[10]={};
    uint32_t words[2]={};
    uint16_t seq=0;
    unsigned next=0, idleMs=0;
    bool received=false, waitForLift=false;

    bool release() {
        next=0;
        received=false;
        idleMs=0;
        waitForLift=waitForLift || (report[0]&YUDI_PEN_TIP);
        if (!(report[0]&YUDI_PEN_IN_RANGE)) return false;
        report[0]=0;
        for (unsigned i=5;i<sizeof(report);i++) report[i]=0;
        return true;
    }

    // Only elapsed sleep time counts. Never time out during a busy read split.
    bool idle(unsigned ms) {
        if (!next && !(report[0]&YUDI_PEN_IN_RANGE)) return false;
        if (ms>=YUDI_PEN_TIMEOUT_MS-idleMs) return release();
        idleMs+=ms;
        return false;
    }

    bool feed(uint16_t type,uint16_t code,uint32_t data) {
        if (type!=YUDI_PEN_TYPE) return next && release();
        const unsigned part=code>>YUDI_PEN_PART_SHIFT;
        const uint16_t serial=code&YUDI_PEN_SEQ_MASK;
        if (part!=next || (part && serial!=seq)) return release();
        if (!part) {
            if (received && serial!=((seq+1)&YUDI_PEN_SEQ_MASK)) return release();
            seq=serial;
        }
        if (part<2) {
            words[next++]=data;
            return false;
        }
        const uint8_t flags=(uint8_t)data;
        const uint16_t x=(uint16_t)words[0], y=(uint16_t)(words[0]>>16);
        const uint16_t pressure=(uint16_t)words[1];
        const int8_t tx=(int8_t)(words[1]>>16), ty=(int8_t)(words[1]>>24);
        if ((data&0xffff00f0u) || x>YUDI_PEN_COORD_MAX || y>YUDI_PEN_COORD_MAX ||
            pressure>YUDI_PEN_PRESSURE_MAX || tx < -90 || tx>90 || ty < -90 || ty>90 ||
            (!(flags&YUDI_PEN_TIP) && pressure) ||
            (!(flags&YUDI_PEN_IN_RANGE) && (flags || tx || ty || (data>>8)))) return release();

        next=0;
        received=true;
        idleMs=0;
        if (waitForLift && (flags&YUDI_PEN_TIP)) return false;
        waitForLift=false;
        const uint8_t bytes[]={flags,(uint8_t)x,(uint8_t)(x>>8),(uint8_t)y,(uint8_t)(y>>8),
            (uint8_t)pressure,(uint8_t)(pressure>>8),(uint8_t)tx,(uint8_t)ty,(uint8_t)(data>>8)};
        static_assert(sizeof(bytes)==sizeof(report), "pen report size");
        bool changed=false;
        for (unsigned i=0;i<sizeof(report);i++) {
            if (report[i]!=bytes[i]) changed=true;
            report[i]=bytes[i];
        }
        return changed;
    }
};
