// SPDX-License-Identifier: MIT
#include <cassert>
#include <cstdint>
#include <cstring>
using IOReturn=int;
enum {kIOReturnSuccess, kIOReturnBadArgument, kIOReturnNotReady, kIOReturnUnsupported};
struct apple80211_opmode_data { uint32_t version, mode; };
struct apple80211_sup_channel_data { unsigned char bytes[0x12d8]; };

struct YudiStationProbe {
    bool inactive=false, session=true;
    bool isInactive() const {return inactive;}
    IOReturn getOP_MODE(apple80211_opmode_data *);
    IOReturn getSUPPORTED_CHANNELS(apple80211_sup_channel_data *);
};

static uint32_t yw_u32(const unsigned char *p)
{
    uint32_t v;
    std::memcpy(&v,p,sizeof v);
    return v;
}
#include "station.inc"

int main()
{
    YudiStationProbe station;
    struct { unsigned char left; apple80211_sup_channel_data body; unsigned char right; } record;
    std::memset(&record,0xa5,sizeof record);
    unsigned char *b=record.body.bytes;
    std::memset(b+0x12c8,0,16);
    apple80211_opmode_data op{};
    assert(station.getOP_MODE(&op)==kIOReturnSuccess && op.version==1 && op.mode==1);
    assert(station.getSUPPORTED_CHANNELS(&record.body)==kIOReturnSuccess);
    assert(record.left==0xa5 && record.right==0xa5);
    const unsigned expected[]={1,2,3,4,5,6,7,8,9,10,11,12,13,36,40,44,48,149,153,157,161,165};
    assert(yw_u32(b)==1 && yw_u32(b+4)==22);
    for (unsigned i=0;i<22;i++) {
        const unsigned char *row=b+8+12*i;
        assert(yw_u32(row)==1 && yw_u32(row+4)==expected[i]);
        assert(yw_u32(row+8)==(i<13?0x8a:0x92));
    }
    for (unsigned i=8+22*12;i<sizeof record.body;i++) assert(b[i]==0);
    std::memset(b+0x12c8,0xff,4);
    assert(station.getSUPPORTED_CHANNELS(&record.body)==kIOReturnSuccess);
    assert(yw_u32(b+0x12c8)==0xffffffffu);
    for (unsigned i=0x12c8;i<sizeof record.body;i++) {
        unsigned char old=b[i];
        b[i]=1;
        const auto saved=record;
        assert(station.getSUPPORTED_CHANNELS(&record.body)==kIOReturnUnsupported);
        assert(!std::memcmp(&record,&saved,sizeof record));
        b[i]=old;
    }
    assert(station.getOP_MODE(nullptr)==kIOReturnBadArgument);
    assert(station.getSUPPORTED_CHANNELS(nullptr)==kIOReturnBadArgument);
    const auto saved=record;
    for (int i=0;i<2;i++) {
        station.inactive=i;
        station.session=i;
        op={0,0};
        assert(station.getOP_MODE(&op)==kIOReturnNotReady && !op.version && !op.mode);
        assert(station.getSUPPORTED_CHANNELS(&record.body)==kIOReturnNotReady);
        assert(!std::memcmp(&record,&saved,sizeof record));
    }
}
