// SPDX-License-Identifier: MIT
// Only called for the matched internal producer under the station gate.
// Neither the stack's ifnet pointer nor a caller-owned request is retained.
IOReturn YudiStationProbe::startAttachment()
{
    // A newly registered provider cannot reuse the revoked timer identity.
    // Registering again is allowed only after deregistration succeeded.
    if (wakeTimer) {
        wakeTimer->cancelTimeout();
        loop->removeEventSource(wakeTimer);
        OSSafeReleaseNULL(wakeTimer);
    }
    clock_interval_to_absolutetime_interval(1,kSecondScale,&leaseTicks);
    path=Path::attaching;
    registering=attachment;
    attachStart=mach_continuous_time();
    sawBSD=false;
    return sampleAttachment();
}

IOReturn YudiStationProbe::sampleAttachment()
{
    if (path!=Path::attaching || registering!=attachment || network.holder!=this)
        return kIOReturnNotReady;
    yw_radio radio{};
    bool stale=!session->accepting || isInactive() || !leaseTicks ||
        mach_continuous_time()-attachStart >= 2*leaseTicks ||
        !yw_same_station(&session->identity,&network.station) ||
        __builtin_memcmp(network.registration+YW_REG_MAC,session->identity.addr,6);
    if (!stale) {
        unsigned state=yw_bound_radio(&session->identity,&radio);
        bool present=bsdInterface()!=nullptr;
        if ((!sawBSD || present) &&
            (state==YW_BUSY || (state==YW_READY && (radio.flags & YW_RADIO_ON)))) {
            sawBSD=present;
            if (state==YW_READY && present) {
                // Being attached does not give us authority to enable the
                // interface, start a host association or borrow Ethernet.
                if (session->accepted || session->ending || !timer->setTimeoutMS(250)) {
                    linked=(radio.flags & YW_RADIO_ASSOC)!=0;
                    disabled=false;
                    path=Path::idle;
                    return kIOReturnSuccess;
                }
            } else if (!ensureWakeTimer() && !wakeTimer->setTimeoutMS(20)) {
                return kIOReturnBusy;
            }
        }
    }
    // Do not contend with an outstanding scan; its event source is distinct.
    if (!wakeTimer) ensureWakeTimer();
    retirePort();
    return kIOReturnNotReady;
}

bool YudiStationProbe::lostEndpoint()
{
    if (!matched || network.holder!=this || (path!=Path::idle && path!=Path::online))
        return false;
    if (bsdInterface() && (!netService || stackEnabled())) return false;
    if (path==Path::online) {
        retirePort();
    } else {
        path=Path::retiring;
        disabled=true;
        closeAttempts=0;
        if (!wakeTimer) ensureWakeTimer();
        attemptRelease();
    }
    return true;
}
