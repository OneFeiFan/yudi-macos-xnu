// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstdio>
#include <cstring>
#include "../source/xnulinux/kexts/XnuInput/YudiPenHID.h"

extern "C" void replay_host(void);
static YudiPenHID guest;

extern "C" void guest_record(const yudi_pen_record *r, int changed, const uint8_t *want) {
    assert(guest.feed(r->type,r->code,r->data)==bool(changed));
    if (want && std::memcmp(want,guest.report,sizeof(guest.report))) {
        for (unsigned i=0;i<sizeof(guest.report);i++)
            std::fprintf(stderr,"report[%u] got %u expected %u\n",i,guest.report[i],want[i]);
        assert(false);
    }
}

static void descriptor() {
    // Interpret short HID report size/count and global PUSH/POP, not just bytes[].
    unsigned size=0,count=0,bits=0,oldSize=0,oldCount=0,depth=0;
    unsigned expected[]={4,4,32,16,16,8},fields=0;
    assert(yudiPenDescriptor[1]==0x0d && yudiPenDescriptor[3]==2);
    for (unsigned i=0;i<sizeof(yudiPenDescriptor);) {
        uint8_t tag=yudiPenDescriptor[i++];
        unsigned n=tag&3;
        if (n==3) n=4;
        assert(i+n<=sizeof(yudiPenDescriptor));
        switch (tag) {
        case 0x75: size=yudiPenDescriptor[i]; break;
        case 0x95: count=yudiPenDescriptor[i]; break;
        case 0xa4: oldSize=size; oldCount=count; break;
        case 0xb4: size=oldSize; count=oldCount; break;
        case 0xa1: ++depth; break;
        case 0xc0: assert(depth); --depth; break;
        case 0x81:
            assert(depth==2 && fields<6 && expected[fields++]==size*count);
            bits+=size*count;
            break;
        }
        i+=n;
    }
    assert(!depth && fields==6 && bits==sizeof(guest.report)*8);
}
static void dropped() {
    YudiPenHID pen;
    yudi_pen_sample stroke={123,234,999,-30,41,9,0};
    yudi_pen_record r[3];
    auto feed=[&](unsigned i){ return pen.feed(r[i].type,r[i].code,r[i].data); };
    auto send=[&](uint16_t seq) {
        yudi_pen_encode(&stroke,seq,r);
        assert(!feed(0) && !feed(1));
        return feed(2);
    };
    assert(send(51) && pen.report[0]==9);
    assert(!pen.idle(2999) && pen.idle(1) && !pen.report[0]);
    assert(!send(52)); // idle timeout requires lift before writing
    stroke.flags=8;
    stroke.pressure=0;
    assert(send(53));
    yudi_pen_encode(&stroke,55,r); // lost whole sample
    assert(feed(0) && !feed(1) && !feed(2) && !pen.report[0]);
    assert(send(56));
    yudi_pen_encode(&stroke,57,r);
    assert(!feed(0) && feed(2) && !pen.report[0]);
    assert(send(58));
    yudi_pen_encode(&stroke,59,r);
    ++r[1].code;
    assert(!feed(0) && feed(1) && !pen.report[0]);
    assert(send(60));
    yudi_pen_encode(&stroke,61,r);
    assert(!feed(0) && pen.feed(1,0x110,1) && !pen.report[0]);
    assert(send(62));
    stroke.pressure=999; // no pressure on hover
    assert(send(63) && !pen.report[0]);
    stroke.flags=9;
    assert(send(64));
    stroke.x=65535;
    assert(send(65) && !pen.report[0]);
    assert(!pen.release());
}
int main() {
    descriptor();
    replay_host();
    dropped();
    std::puts("PEN-2 PASS: 2 NVT profiles, 4 Anland packets -> 3 records -> 10-byte HID, loss/release and touch isolation");
}
