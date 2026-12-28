// SPDX-License-Identifier: MIT
// Called once on our own controller, after start and before the station is attached.
// The radio negotiates the PHY. Auto is the only mode the host can actually select.
static bool ywPublishMedia(IO80211Controller *parent)
{
    auto *media = OSDictionary::withCapacity(1);
    if (!media) return false;
    auto *automatic = IONetworkMedium::medium(kIOMediumIEEE80211Auto, 0);
    bool ready = automatic && IONetworkMedium::addMedium(media, automatic) &&
                 parent->publishMediumDictionary(media) && parent->setSelectedMedium(automatic);
    if (automatic) automatic->release();
    media->release();
    return ready;
}

// Only our caller-owned 26B123 RegistrationInfo. Never change an attached ifnet.
// Keep IFT_ETHER and the Ethernet family for Ethernet-framed 802.11 traffic.
static bool ywStationMedia(unsigned char (&info)[YW_REG_BYTES])
{
    static_assert(YW_REG_BYTES == 304 && YW_REG_MAC == 264, "unexpected descriptor");
    constexpr unsigned family = 8, subtype = 12, active = 36, current = 40;
    constexpr unsigned wifi = 3; // IFNET_SUBFAMILY_WIFI in XNU net/kpi_interface.h
    static_assert(sizeof(unsigned) == 4 && kIOMediumIEEE80211Auto == 0x80 &&
                  kIOMediumIEEE80211None == 0x82, "unknown media ABI");
    if (yw_u32(info) != 1 || yw_u32(info+4) != YW_REG_BYTES ||
        yw_u32(info+family) != 2 || (yw_u32(info+subtype) && yw_u32(info+subtype) != wifi) ||
        (yw_u32(info+active) != kIOMediumEthernetNone && yw_u32(info+active) != kIOMediumIEEE80211None) ||
        (yw_u32(info+current) != kIOMediumEthernetAuto && yw_u32(info+current) != kIOMediumIEEE80211Auto))
        return false;
    const unsigned inactive = kIOMediumIEEE80211None, automatic = kIOMediumIEEE80211Auto;
    __builtin_memcpy(info+subtype, &wifi, sizeof wifi);
    __builtin_memcpy(info+active, &inactive, sizeof inactive);
    __builtin_memcpy(info+current, &automatic, sizeof automatic);
    return true;
}
