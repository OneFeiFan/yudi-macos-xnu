// SPDX-License-Identifier: MIT
#include <cassert>
#include <initializer_list>
#include <cstring>
using IOReturn = int;
enum {kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnNotReady=2,kIOReturnBusy=3};
enum {YW_READY=1, YW_BUSY=3, YW_PENDING=2, YW_RADIO_ON=1, YW_RADIO_ASSOC=2, YW_REG_MAC=3};
struct mloAddrArray { unsigned char primary[6]; };
struct Station { unsigned char addr[6]; int generation; };
struct yw_radio { unsigned flags; };
static unsigned state=YW_READY, flags=YW_RADIO_ON;
static unsigned yw_bound_radio(Station*,yw_radio *v) {v->flags=flags;return state;}
static bool yw_same_station(Station *a, Station *b) {
    return a->generation==b->generation && !memcmp(a->addr,b->addr,6);
}
static bool yd_live(bool present){return present;}
static void IOLog(const char*,const char*) {}
struct YudiStationProbe {
    enum class Path { idle,online } path=Path::idle;
    enum class Action { endpoint };
    bool observedLink=false,linked=false,requested=false,netService=false,pendingTx=false;
    struct { bool abi=false; int status=0; } departure;
    struct { Station identity; unsigned char endpoint[6]; bool joining=false,prompt=false; } s{}, *session=&s;
    struct { YudiStationProbe *holder; Station station; unsigned char registration[10]; } network{};
    IOReturn perform(Action a, void *p) {
        assert(a==Action::endpoint);return setEndpoint(static_cast<const unsigned char*>(p));
    }
    IOReturn setEndpoint(const unsigned char *);
    IOReturn setMacAddress(mloAddrArray &);
};
#include "station.inc"
int main() {
    YudiStationProbe p;
    const Station hardware={{0x10,1,2,3,4,5},61};
    p.s.identity=p.network.station=hardware;
    p.network.holder=&p;
    unsigned char *reg=p.network.registration+YW_REG_MAC;
    memcpy(p.s.endpoint,hardware.addr,6);
    memcpy(reg,hardware.addr,6);
    p.network.registration[2]=21;reg[6]=44;
    mloAddrArray initial{},next{{0xfa,2,0,0,0,9}},foreign{{0x10,6,7,8,9,10}};
    memcpy(initial.primary,hardware.addr,6);
    assert(p.setEndpoint(nullptr)==kIOReturnBadArgument);
    for (unsigned char x : {0,1,3,4,255}) {
        foreign.primary[0]=x;assert(p.setMacAddress(foreign)==kIOReturnBadArgument);
    }
    state=YW_BUSY;assert(p.setMacAddress(next)==kIOReturnBusy);
    state=0;assert(p.setMacAddress(next)==kIOReturnNotReady);state=YW_READY;
    flags=0;assert(p.setMacAddress(next)==kIOReturnNotReady);
    flags=3;assert(p.setMacAddress(next)==kIOReturnBusy);flags=1;
    for (bool *guard : {&p.pendingTx,&p.linked,&p.netService,&p.observedLink,&p.requested,&p.s.prompt,&p.s.joining}) {
        *guard=true;assert(p.setMacAddress(next)==kIOReturnBusy);*guard=false;
    }
    p.departure={true,YW_PENDING};assert(p.setMacAddress(next)==kIOReturnBusy);
    p.departure.abi=false;p.network.station.generation++;
    assert(p.setMacAddress(next)==kIOReturnNotReady);p.network.station.generation--;
    assert(!memcmp(p.s.endpoint,hardware.addr,6) && !memcmp(reg,hardware.addr,6));
    assert(p.setMacAddress(next)==0);
    assert(!memcmp(p.s.endpoint,next.primary,6) && !memcmp(reg,next.primary,6));
    assert(!memcmp(p.s.identity.addr,hardware.addr,6) && p.s.identity.generation==61);
    p.path=YudiStationProbe::Path::online;
    assert(p.setMacAddress(next)==0 && p.setMacAddress(initial)==kIOReturnBusy);
    p.path=YudiStationProbe::Path::idle;
    assert(p.setMacAddress(initial)==0 && !memcmp(reg,hardware.addr,6));
    p.network.holder=nullptr;
    assert(p.setMacAddress(next)==0 && !memcmp(reg,hardware.addr,6));
    assert(p.network.registration[2]==21 && reg[6]==44);
}
