// SPDX-License-Identifier: MIT
// 26B123 hands us one primary and up to three link addresses. en2 has
// one Ethernet endpoint. Never copy the additional link addresses or the
// caller's reference into station state.
IOReturn YudiStationProbe::setMacAddress(mloAddrArray &request)
{
    unsigned char primary[6];
    __builtin_memcpy(primary, &request, sizeof primary);
    return perform(Action::endpoint, primary);
}

// Called under the existing station gate. Radio identity belongs to the
// supplicant and generation checks. Only the virtual BSD port changes.
IOReturn YudiStationProbe::setEndpoint(const unsigned char *next)
{
    if (!next) return kIOReturnBadArgument;
    const auto *initial = session->identity.addr;
    const bool restore = !__builtin_memcmp(next, initial, 6);
    if (!restore && (next[0] & 3u) != 2u) return kIOReturnBadArgument;
    yw_radio radio{};
    const unsigned state = yw_bound_radio(&session->identity, &radio);
    if (state == YW_BUSY) return kIOReturnBusy;
    if (state != YW_READY || !(radio.flags & YW_RADIO_ON))
        return kIOReturnNotReady;
    if (!__builtin_memcmp(next, session->endpoint, 6)) return kIOReturnSuccess;
    // Unrelated discovery scans do not own the data path. Do not rotate
    // underneath a pending decision, a queued packet, DHCP or an old LEAVE.
    if (path != Path::idle || observedLink || linked || requested || netService ||
        pendingTx || session->joining || yd_live(session->prompt) ||
        (radio.flags & YW_RADIO_ASSOC) ||
        (departure.abi && (departure.status == YW_PENDING || departure.status == YW_BUSY)))
        return kIOReturnBusy;
    if (network.holder && (network.holder != this ||
        !yw_same_station(&network.station, &session->identity) ||
        __builtin_memcmp(network.registration + YW_REG_MAC, session->endpoint, 6)))
        return kIOReturnNotReady;
    if (network.holder)
        __builtin_memcpy(network.registration + YW_REG_MAC, next, 6);
    __builtin_memcpy(session->endpoint, next, 6);
    IOLog("YudiWifi: en2 address mode=%s\n", restore ? "initial" : "private");
    return kIOReturnSuccess;
}
