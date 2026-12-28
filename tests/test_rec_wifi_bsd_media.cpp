// SPDX-License-Identifier: MIT
// Host-only fixture for the exact media helper compiled into the wireless station.
#include <cassert>
#include <cstring>
#include <initializer_list>

enum { YW_REG_BYTES=304, YW_REG_MAC=264, kIOMediumEthernetNone=34, kIOMediumEthernetAuto=32,
       kIOMediumIEEE80211Auto=128, kIOMediumIEEE80211None=130 };
static unsigned yw_u32(const unsigned char *p) {
    unsigned w;
    memcpy(&w,p,4);
    return w;
}
static unsigned fail, live;
struct OSDictionary {
    static OSDictionary *withCapacity(int n) {
        assert(n==1);
        if(fail==1) return nullptr;
        ++live;
        return new OSDictionary;
    }
    void release() { assert(live); --live; delete this; }
};
struct IONetworkMedium {
    static IONetworkMedium *medium(unsigned type,unsigned speed) {
        assert(type==128 && !speed);
        if(fail==2) return nullptr;
        ++live;
        return new IONetworkMedium;
    }
    static bool addMedium(OSDictionary *d, IONetworkMedium *m) {
        assert(d && m && live==2);
        return fail!=3;
    }
    void release() { assert(live); --live; delete this; }
};
struct IO80211Controller {
    bool published=false;
    bool publishMediumDictionary(OSDictionary *d) {
        assert(d && live==2);
        published=fail!=4;
        return published;
    }
    bool setSelectedMedium(IONetworkMedium *m) {
        assert(m && published && live==2);
        return fail!=5;
    }
};
#include "medium.inc"

int main() {
    for(fail=0;fail<=5;++fail) {
        IO80211Controller parent;
        assert(ywPublishMedia(&parent)==(fail==0));
        assert(live==0);
    }
    unsigned char info[YW_REG_BYTES],expected[YW_REG_BYTES];
    memset(info,0x5a,sizeof info);
    auto put=[](unsigned char *p,unsigned at,unsigned w){memcpy(p+at,&w,4);};
    put(info,0,1); put(info,4,304); put(info,8,2);
    put(info,12,0); put(info,36,34); put(info,40,32);
    memcpy(expected,info,sizeof info);
    put(expected,12,3); put(expected,36,130); put(expected,40,128);
    assert(ywStationMedia(info) && !memcmp(expected,info,sizeof info));
    assert(ywStationMedia(info) && !memcmp(expected,info,sizeof info));
    for(unsigned at:{0,4,8,12,36,40}) {
        memcpy(info,expected,sizeof info);
        put(info,at,11);
        unsigned char before[YW_REG_BYTES];
        memcpy(before,info,sizeof before);
        assert(!ywStationMedia(info) && !memcmp(before,info,sizeof info));
    }
}
