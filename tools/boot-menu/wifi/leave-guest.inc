// SPDX-License-Identifier: MIT
// Called inside the existing station workloop only. While REC is pending,
// the LEAVE entry returns busy. Local traffic is already being retired.
IOReturn YudiStationProbe::pollDeparture()
{
    if (departure.status == YW_PENDING || departure.status == YW_BUSY) {
        if (mach_continuous_time() >= departureUntil) {
            departure.status=YW_ERROR;
        } else {
            departure.status=yudi_wifi_depart(&departure);
        }
    }
    switch (departure.status) {
    case YW_PENDING:
    case YW_BUSY:
        if (path==Path::idle && wakeTimer &&
            wakeTimer->setTimeoutMS(100)!=kIOReturnSuccess) {
            departure.status=YW_ERROR;
            return kIOReturnError;
        }
        return kIOReturnBusy;
    case YW_READY:
        return path==Path::idle ? kIOReturnSuccess : kIOReturnBusy;
    case YW_STALE:
        return kIOReturnNotReady;
    case 0:
        return kIOReturnUnsupported;
    default:
        return kIOReturnError;
    }
}

void YudiStationProbe::requestDeparture()
{
    departure={choice,session->identity,YW_DEPART_ABI,YW_PENDING};
    departureUntil=mach_continuous_time()+3*leaseTicks;
    // Retire always returns xnu0, even if an old host declines the ABI.
    // Poll through the same timer after queue shutdown has finished.
    if (path==Path::acquiring) settleChoice(kIOReturnAborted);
    else retirePort();
}
