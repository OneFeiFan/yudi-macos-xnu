// SPDX-License-Identifier: MIT
// The 26B123 kernel uses a versioned record, while user space only sees
// its 23-byte bitmap. The remaining alignment byte must also start cleared.
IOReturn YudiWifiAbi::getCARD_CAPABILITIES(IO80211SkywalkInterface *iface,
                                           apple80211_capability_data *out)
{
    if (!iface || !out) return kIOReturnBadArgument;
    // IO80211 can ask during attach, before yudi_create_station returns.
    // Capabilities are static. A pending scan or radio OFF does not change them.
    if (!configured || isInactive() ||
        (station && static_cast<void *>(iface) != static_cast<void *>(station)))
        return kIOReturnNotReady;
    struct Reply {
        __UINT32_TYPE__ version;
        unsigned char bits[23];
        unsigned char pad;
    };
    static_assert(sizeof(Reply) == 28 && __builtin_offsetof(Reply,bits) == 4, "26B123 ABI");
    static_assert(YW_DONE_EVENT == 237, "audit asynchronous scan completion");
    Reply caps{};
    caps.version = 1;
    // The existing station posts YW_DONE_EVENT after delivering scan results.
    // No host credentials, hidden network, security or peer capabilities implied.
    constexpr unsigned scanDone = 46;
    caps.bits[scanDone / 8] = 1u << (scanDone % 8);
    __builtin_memcpy(out, &caps, sizeof caps);
    return kIOReturnSuccess;
}
