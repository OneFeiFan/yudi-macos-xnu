// SPDX-License-Identifier: MIT
// Actual radio validation, current identity binding and SET_POWER code.
// No host connection, network credentials, WCL association or device I/O.
#include <cassert>
#include <cstdio>
#include <cstring>
#include "wcl-scan.h"

using IOReturn=int;
enum {kIOReturnSuccess=0,kIOReturnNotReady=1,kIOReturnBusy=2,
      kIOReturnUnsupported=3,kIOReturnBadArgument=4};
struct apple80211_power_data { unsigned value[6]; };
struct IOService {};
struct IO80211SkywalkInterface : IOService {};
static yw_station fresh={{73,4},{2,0,0,0,0,7},{0,0}};
static yw_radio measured{YW_RADIO_ON,0,0};
static unsigned state=YW_READY, samples;
static bool closed,closeDuring;
extern "C" unsigned yudi_wifi_station(yw_station *station,yw_radio *radio) {
    ++samples;
    *station=fresh;
    *radio=measured;
    if (closeDuring) closed=true;
    return state;
}
struct YudiWifiAbi {
    bool configured=true;
    IOService *station=nullptr;
    yw_station identity=fresh;
    bool isInactive() const { return closed; }
    IOReturn setPOWER(IO80211SkywalkInterface *,apple80211_power_data *);
};
#include "queue/assoc/already-on.inc"

int main() {
    IO80211SkywalkInterface wifi,other;
    YudiWifiAbi ctl;
    ctl.station=&wifi;
    apple80211_power_data set{{1,1,1,0,0,0}};
    static_assert(sizeof(set)==YW_POWER_BYTES);
    auto expect=[&](IOReturn status) {
        auto before=set;
        assert(ctl.setPOWER(&wifi,&set)==status);
        assert(!memcmp(&set,&before,sizeof(set)));
    };
    assert(ctl.setPOWER(nullptr,&set)==kIOReturnBadArgument);
    assert(ctl.setPOWER(&other,&set)==kIOReturnNotReady);
    assert(ctl.setPOWER(&wifi,nullptr)==kIOReturnBadArgument);
    ctl.configured=false; expect(kIOReturnNotReady); ctl.configured=true;
    set.value[0]=2; expect(kIOReturnUnsupported); set.value[0]=1;
    set.value[1]=2; expect(kIOReturnUnsupported); set.value[1]=1;
    set.value[2]=2; expect(kIOReturnBadArgument);
    set.value[2]=0; expect(kIOReturnUnsupported); set.value[2]=1;
    assert(!samples);
    expect(kIOReturnSuccess);
    state=YW_BUSY; expect(kIOReturnBusy);
    state=YW_STALE; expect(kIOReturnNotReady);
    state=YW_READY; measured.flags=0; expect(kIOReturnNotReady);
    measured.flags=YW_RADIO_ON|0x1000; expect(kIOReturnNotReady);
    measured.flags=YW_RADIO_ON|YW_RADIO_ASSOC;
    ++fresh.generation.boot; expect(kIOReturnNotReady); --fresh.generation.boot;
    ++fresh.generation.serial; expect(kIOReturnNotReady); --fresh.generation.serial;
    ++fresh.addr[5]; expect(kIOReturnNotReady); --fresh.addr[5];
    expect(kIOReturnSuccess);
    closeDuring=true; expect(kIOReturnNotReady);
    assert(samples==10);
    puts("PASS observed ON remains ON, disconnected and associated; busy/stale/off,"
         " malformed, foreign, boot/serial/MAC mismatch and stop refused; no mutation");
}
