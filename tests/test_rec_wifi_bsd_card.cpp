// SPDX-License-Identifier: MIT
#include <cassert>
#include <cstring>
using IOReturn = int;
enum { kIOReturnSuccess=0, kIOReturnBadArgument=1, kIOReturnNotReady=2, YW_DONE_EVENT=237 };
struct IO80211SkywalkInterface {};
struct apple80211_capability_data { unsigned char bytes[28]; };
struct YudiWifiAbi {
    bool configured=true, inactive=false;
    bool isInactive() const { return inactive; }
    IO80211SkywalkInterface *station=nullptr;
    IOReturn getCARD_CAPABILITIES(IO80211SkywalkInterface *, apple80211_capability_data *);
};
#include "card.inc"

int main() {
    YudiWifiAbi controller;
    IO80211SkywalkInterface iface, other;
    struct Packet {
        unsigned char before;
        apple80211_capability_data reply;
        unsigned char after;
    } image;
    auto accepted=[&]() {
        std::memset(&image, 0xa5, sizeof image);
        assert(controller.getCARD_CAPABILITIES(&iface,&image.reply)==kIOReturnSuccess);
        assert(image.before==0xa5 && image.after==0xa5);
        for (unsigned i=0; i<sizeof image.reply.bytes; i++)
            assert(image.reply.bytes[i]==(i==0 ? 1 : (i==9 ? 0x40 : 0)));
    };
    accepted(); // During registration, before the station pointer is published.
    controller.station=&iface;
    accepted();
    std::memset(&image, 0x5a, sizeof image);
    const auto saved=image;
    assert(controller.getCARD_CAPABILITIES(&iface,nullptr)==kIOReturnBadArgument);
    assert(controller.getCARD_CAPABILITIES(nullptr,&image.reply)==kIOReturnBadArgument);
    assert(controller.getCARD_CAPABILITIES(&other,&image.reply)==kIOReturnNotReady);
    controller.inactive=true;
    assert(controller.getCARD_CAPABILITIES(&iface,&image.reply)==kIOReturnNotReady);
    controller.inactive=false;
    controller.configured=false;
    assert(controller.getCARD_CAPABILITIES(&iface,&image.reply)==kIOReturnNotReady);
    assert(!std::memcmp(&image,&saved,sizeof image));
}
