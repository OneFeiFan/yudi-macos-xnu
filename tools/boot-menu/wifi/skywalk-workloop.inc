// SPDX-License-Identifier: MIT
// --skywalk only. REC's single-target open join is the only automatic
// trigger. The request can also come from the OS. No assumption of a tap.
IOReturn YudiStationProbe::prepareChoice()
{
    if (path != Path::idle || requested || netService || observedLink)
        return kIOReturnBusy;
    if (disabled && network.holder == this) {
        IOReturn rc = removeInterface();
        if (rc) return rc;
    }
    // A new selection may follow a deregistration. Never reuse stale
    // packet queues across associations, even on the same station.
    if (!network.holder) {
        yw_transfer r{};
        IOReturn rc = provision(r);
        if (rc) return rc;
    }
    if (network.holder != this || !submit || disabled || !bsdInterface())
        return kIOReturnNotReady;
    if (wakeTimer) return kIOReturnSuccess;
    clock_interval_to_absolutetime_interval(1, kSecondScale, &leaseTicks);
    if (leaseTicks < 4) return kIOReturnError;
    wakeTimer = IOTimerEventSource::timerEventSource(this, &dataTick);
    if (!wakeTimer || loop->addEventSource(wakeTimer) != kIOReturnSuccess) {
        OSSafeReleaseNULL(wakeTimer);
        return kIOReturnError;
    }
    return kIOReturnSuccess;
}

void YudiStationProbe::dataTick(OSObject *owner, IOTimerEventSource *source)
{
    auto *s = static_cast<YudiStationProbe *>(owner);
    if (!s->session || !s->session->accepting || s->isInactive() || source != s->wakeTimer)
        return;
    s->serviceData();
}

void YudiStationProbe::settleChoice(IOReturn status)
{
    if (path != Path::acquiring) return;
    if (!status) {
        path = Path::online;
        missed = 0;
    } else {
        retirePort();
    }
    publishResult(status);
}

void YudiStationProbe::serviceData()
{
    if (path == Path::retiring) return attemptRelease();
    if (path == Path::idle) return;
    UInt64 now = mach_continuous_time();
    if (path == Path::acquiring) {
        // Re-check the original receipt, owner and current REC epoch at the
        // lease boundary. A fresh status alone cannot start this process.
        if (now >= until || !session->joining || !session->accepted || disabled ||
            !yw_same(choice, session->cursor.request.key) ||
            network.holder != this || attachment != claim.serial)
            return settleChoice(kIOReturnNotReady);
        IOReturn rc = doTransfer(claim);
        if (rc == kIOReturnBusy) {
            if (wakeTimer->setTimeoutMS(10) == kIOReturnSuccess) return;
            return settleChoice(kIOReturnError);
        }
        if (rc) return settleChoice(rc);
        until = now + leaseTicks;
        nextRenewal = now + leaseTicks / 4;
        if (wakeTimer->setTimeoutMS(1) != kIOReturnSuccess)
            return settleChoice(kIOReturnError);
        return settleChoice(kIOReturnSuccess);
    }

    // The Ethernet owner uses continuous time, including sleep. Do not
    // re-borrow after a missed lease. A new WCL request must start over.
    if (now >= until || disabled || !netService || netToken != claim.lease ||
        !observedLink || attachment != claim.serial)
        return retirePort();
    if (now >= nextRenewal) {
        claim.op = yw_io::renew;
        IOReturn rc = doTransfer(claim);
        if (rc == kIOReturnBusy) {
            if (wakeTimer->setTimeoutMS(10) != kIOReturnSuccess) retirePort();
            return;
        }
        if (rc) return retirePort();
        until = now + leaseTicks;
        nextRenewal = now + leaseTicks / 4;
    }
    // xnu0 has no readable event. Run bounded batches on this station's
    // workloop with the same active/idle intervals as the Ethernet worker.
    unsigned delivered = 0;
    IOReturn rc = kIOReturnSuccess;
    while (delivered < 8) {
        claim.op = yw_io::pump;
        rc = doTransfer(claim);
        if (rc) break;
        ++delivered;
    }
    if (disabled || !netService || netToken != claim.lease || !bsdInterface())
        return retirePort();
    if (delivered || rc == kIOReturnNotReady) missed = 0; // empty FIFO
    else if (++missed >= 8) return retirePort();
    if (wakeTimer->setTimeoutMS(delivered ? 1 : 10) != kIOReturnSuccess)
        retirePort();
}

void YudiStationProbe::retirePort()
{
    if (path == Path::retiring || path == Path::idle) return;
    path = Path::retiring;
    closeAttempts = 0;
    disabled = true;
    wakeTimer->cancelTimeout();
    // Stop the lease before posting a synchronous local link-down. This
    // notification describes the guest path, not host radio power or AP.
    returnNet(false);
    if (observedLink) {
        observedLink = false;
        unsigned char link[16]{};
        __builtin_memcpy(link, associated.addr, 6);
        associated = {};
        if (session->accepting && !isInactive()) {
            session->notifying = true;
            postMessage(YW_LINK_STATUS, link, sizeof link, true);
            session->notifying = false;
        }
    }
    claim = {};
    choice = {};
    attemptRelease();
}

void YudiStationProbe::attemptRelease()
{
    IOReturn status = removeInterface();
    if (!status) {
        path = Path::idle;
        return;
    }
    // Allow drain and completion reentry. A permanently blocked family
    // must keep the holder retained. No unbounded retry or renewed lease.
    if (session->accepting && !isInactive() && closeAttempts < 5 &&
        wakeTimer->setTimeoutMS(5u << closeAttempts) == kIOReturnSuccess) {
        ++closeAttempts;
        return;
    }
    returnNet(true);
    IOLog("YudiStation: native queue retirement deferred to stop (%x)\n", (unsigned)status);
}

IOReturn YudiStationProbe::cancelChoice(bool leave)
{
    if (!matched) return kIOReturnUnsupported;
    if (path == Path::acquiring) {
        settleChoice(kIOReturnAborted);
    } else if (requested && session->joining && session->accepted && session->cursor.active) {
        finish(kIOReturnAborted);
    } else if (!leave) {
        return kIOReturnNotReady;
    } else if (path == Path::online) {
        retirePort();
    } else if (path == Path::retiring) {
        wakeTimer->cancelTimeout();
        attemptRelease();
    }
    // JOIN_ABORT cancels the local outstanding WCL request and revokes
    // its ticket. REC has no explicit disassociate command. Do not tell
    // the system that a physical LEAVE was completed.
    return leave ? kIOReturnUnsupported : kIOReturnSuccess;
}
