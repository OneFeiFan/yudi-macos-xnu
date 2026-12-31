// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstdio>
#include <cstring>
#include "../source/xnulinux/kexts/XnuInput/YudiPenHID.h"
#include "../source/xnulinux/kexts/XnuInput/YudiPenEvent.h"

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
// What WindowServer reads as integers: 0..65535 and -32767..32767.
static void events() {
    auto of=[](unsigned flags,unsigned x,unsigned y,unsigned pressure,int tx,int ty) {
        const uint8_t r[10]={(uint8_t)flags,(uint8_t)x,(uint8_t)(x>>8),(uint8_t)y,(uint8_t)(y>>8),
            (uint8_t)pressure,(uint8_t)(pressure>>8),(uint8_t)(int8_t)tx,(uint8_t)(int8_t)ty,0};
        return YudiPenEvent::from(r);
    };
    auto e=of(9,32767,0,16383,90,-90);
    assert(e.inRange && e.touch && e.buttons==1 && e.x==65536 && !e.y && e.pressure==65535 && e.tiltX==32767 && e.tiltY==-32767);
    assert(of(9,0,0,0,0,0).pressure==1);                      // touching is never nothing
    assert(!of(8,1,1,0,5,0).pressure && of(8,1,1,0,5,0).tiltX==1820 && !of(8,1,1,0,5,0).touch);
    e=of(0,100,100,0,0,0);
    assert(!e.inRange && !e.touch && !e.buttons && !e.pressure && !e.tiltX);
    int last=0;
    for (unsigned p=1;p<=16383;p++) { const int now=of(9,0,0,p,0,0).pressure; assert(now>last && now<=65535); last=now; }
}
static void pointer() {
    YudiPenPointer p;
    int32_t x=0,y=0;
    auto pen=[&](uint8_t flags, bool other=false) {
        const uint8_t r[10]={flags,0x57,0x13,0x68,0x24,0,0,0,0,0};
        return p.update(r,other,x,y);
    };
    assert(!pen(0) && !x && !y);
    assert(pen(8) && !p.down && x==0x1357 && y==0x2468);
    assert(pen(9) && p.down && !p.allowOther(false));
    assert(!p.allowOther(true));             // finger arrived during pen drag
    assert(pen(8,true) && !p.down);
    assert(!p.allowOther(true) && p.allowOther(false));
    x=702; y=303;
    assert(!pen(9,true) && !p.down && x==702 && y==303);
    assert(!pen(9));                         // a finger drag ended under the tip
    assert(pen(8) && !p.down);
    assert(pen(9) && p.down);
    assert(pen(0) && !p.down && !pen(0));   // loss/idle produces a single lift
    assert(pen(10) && !p.down);              // hovering with side key only
    assert(p.allowOther(true));
}
int main() {
    pointer();
    descriptor();
    events();
    replay_host();
    dropped();
    std::puts("PEN-2 PASS: 2 NVT profiles, 4 Anland packets -> 3 records -> 10-byte HID, loss/release and touch isolation");
}
