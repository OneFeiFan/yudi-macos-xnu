// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>

// Existing input_in record ABI, never an EV_KEY, EV_ABS or pen event.
enum {
    YP_TYPE=0x5942, YP_UNKNOWN_PERCENT=127, YP_WAKE=1<<14,
    YP_CHARGING=1, YP_DRAINING=2, YP_FULL=3, YP_NOT_CHARGING=4,
    YP_NONE=0, YP_NO=1, YP_YES=2,
    YP_TAG=0x5955, YP_SECONDS=15, YP_TTL=3*YP_SECONDS
};
struct yp_record { uint16_t type,code; uint32_t value; };
struct yp_sample { uint32_t boot_s,utc_s,mah,flags; };

static inline int yp_coherent(struct yp_sample s)
{
    const unsigned percent=s.flags&127u,status=(s.flags>>7)&7u;
    const unsigned present=(s.flags>>10)&3u,online=(s.flags>>12)&3u;
    const unsigned charge=s.mah&65535u,full=s.mah>>16;
    if (!s.boot_s || !s.utc_s || (s.flags>>15) || status>4 || present>2 || online>2 ||
        (percent>100 && percent!=YP_UNKNOWN_PERCENT)) return 0;
    return !s.mah || (charge<=full && full>0 && full<65535);
}

static inline int yp_native(struct yp_sample s)
{
    if (!yp_coherent(s) || !s.mah || ((s.flags>>10)&3)!=YP_YES) return 0;
    unsigned percent=s.flags&127u, status=(s.flags>>7)&7u,online=(s.flags>>12)&3u;
    if (percent>100 || !status || !online) return 0;
    // A cable alone is not evidence of charging. Do not infer external
    // power from a cable while the battery reports it is discharging.
    if ((status==YP_DRAINING)!=(online==YP_NO)) return 0;
    unsigned actual=((s.mah&65535u)*100)/(s.mah>>16);
    return actual<=percent+2 && percent<=actual+2;
}

static inline void yp_encode(struct yp_record out[4],uint16_t sequence,struct yp_sample s)
{
    const uint32_t v[4]={s.boot_s,s.utc_s,s.mah,((uint32_t)YP_TAG<<16)|s.flags};
    for (unsigned i=0;i<4;++i) {
        out[i].type=YP_TYPE;
        out[i].code=(uint16_t)((i<<14)|(sequence&0x3fff));
        out[i].value=v[i];
    }
}

#ifdef __cplusplus
static_assert(sizeof(yp_record)==8,"input_in event size");
struct YudiPowerReceive {
    unsigned next=0,seq=0;
    yp_sample pending{};
    uint32_t last_boot=0;
    // An input read may end between records. Any other event interrupts
    // a partial sample but is still processed by the normal HID path.
    bool feed(unsigned type,unsigned code,uint32_t v) {
        if (type!=YP_TYPE) { next=0; return false; }
        unsigned part=code>>14;
        if (!part) { seq=code&0x3fff; next=0; }
        if (part!=next || seq!=(code&0x3fff)) { next=0; return false; }
        ++next;
        if (!part) pending.boot_s=v;
        if (part==1) pending.utc_s=v;
        if (part==2) pending.mah=v;
        if (part!=3) return false;
        next=0;
        pending.flags=v&0xffff;
        if (v>>16!=YP_TAG || pending.boot_s<=last_boot || !yp_coherent(pending)) return false;
        last_boot=pending.boot_s;
        return true;
    }
};
#else
_Static_assert(sizeof(struct yp_record)==8,"input_in event size");
#endif
