// SPDX-License-Identifier: MIT
// WCL can fall back to the driver's SET_POWER for an already powered
// station. This does not authorize an association or a host state change.
IOReturn YudiWifiAbi::setPOWER(IO80211SkywalkInterface *iface, apple80211_power_data *request)
{
    if (!request || !iface) return kIOReturnBadArgument;
    if (!configured || isInactive() || static_cast<void *>(iface)!=static_cast<void *>(station))
        return kIOReturnNotReady;
    const auto *bytes=reinterpret_cast<const unsigned char *>(request);
    static_assert(YW_POWER_BYTES==24,"26B123 single radio");
    if (yw_u32(bytes)!=1 || yw_u32(bytes+4)!=1) return kIOReturnUnsupported;
    if (yw_u32(bytes+8)>1) return kIOReturnBadArgument;
    // Decline genuine OFF and power transitions, including a stale ON.
    if (!yw_u32(bytes+8)) return kIOReturnUnsupported;
    yw_radio radio{};
    unsigned state=yw_bound_radio(&identity,&radio);
    unsigned char current[YW_POWER_BYTES]{};
    unsigned result=yw_power_reply(state,&radio,current,sizeof(current));
    if (result==YW_BUSY) return kIOReturnBusy;
    if (result!=YW_READY || !configured || isInactive() ||
        static_cast<void *>(iface)!=static_cast<void *>(station)) return kIOReturnNotReady;
    // Compare only version, radio count and the one active radio. The
    // family posts its own event on success; the driver must not duplicate it.
    return __builtin_memcmp(bytes,current,12) ? kIOReturnNotReady : kIOReturnSuccess;
}
