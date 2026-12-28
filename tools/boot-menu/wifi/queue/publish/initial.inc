// SPDX-License-Identifier: MIT
// Initial, matched IOResources publication only. The scan timer already
// runs inside our gate. Never borrow the transport, submit a JOIN, or
// recycle an attachment whose removal is still outstanding.
void YudiStationProbe::awaitFirstInterface()
{
    if (!firstBudget || network.holder || path!=Path::idle || !session ||
        !session->accepting || isInactive() || !timer || !matched) return;
    // A scan owns this timer. publishResult calls watchInterface when done.
    if (session->accepted || session->ending || session->cursor.active ||
        session->notifying || yd_live(session->prompt)) return;
    if (mach_continuous_time()-firstStarted >= firstWindow ||
        timer->setTimeoutMS(250u << (4-firstBudget)) != kIOReturnSuccess) {
        firstBudget=0;
        IOLog("YudiWifi: initial publication retry window closed\n");
    }
}

void YudiStationProbe::retryFirstInterface()
{
    if (!firstBudget || !session || !session->accepting || !timer || isInactive() ||
        network.holder || path!=Path::idle || !matched) return;
    if (session->accepted || session->ending || session->cursor.active ||
        session->notifying || yd_live(session->prompt)) return;
    if (mach_continuous_time()-firstStarted >= firstWindow || observedLink ||
        requested || netService || departure.abi || changing || pumping ||
        txPool || attachedQueues || bsdInterface()) {
        firstBudget=0;
        return;
    }
    --firstBudget;
    yw_radio radio{};
    unsigned state=yw_bound_radio(&session->identity,&radio);
    IOReturn status=kIOReturnBusy;
    if (state==YW_READY && (radio.flags & YW_RADIO_ON)) {
        yw_transfer local{};
        status=provision(local);
    } else if (state!=YW_BUSY) {
        firstBudget=0;
        return;
    }
    IOLog("YudiWifi: initial publication retry result %x\n",(unsigned)status);
    // sampleAttachment owns the wait after a successful register call.
    // On its expiry, attemptRelease may rearm this same timer.
    if (status==kIOReturnUnsupported || status==kIOReturnBadArgument)
        firstBudget=0;
    if (status && !network.holder) awaitFirstInterface();
}

IOReturn YudiStationProbe::firstInterface(yw_transfer &r)
{
    if (matched || network.holder || changing) return kIOReturnBusy;
    if (r.owner || r.serial || r.queues || r.lease) return kIOReturnBadArgument;
    matched=true;
    clock_interval_to_absolutetime_interval(8,kSecondScale,&firstWindow);
    firstStarted=mach_continuous_time();
    firstBudget=firstWindow ? 4 : 0;
    IOReturn status=provision(r);
    if (status==kIOReturnUnsupported || status==kIOReturnBadArgument)
        firstBudget=0;
    if (status && !network.holder) awaitFirstInterface();
    return status; // Do not report deferred work as a successful bind.
}
