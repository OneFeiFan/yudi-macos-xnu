// SPDX-License-Identifier: MIT
// Only the caller that owns this exact queue attachment can explicitly
// borrow the transport. A scan, link event or timer can never acquire it.
IOReturn YudiStationProbe::returnNet(bool final)
{
    if (!netService) return kIOReturnSuccess;
    IOReturn rc = yw_wifi_route(netService, yw_route::giveBack, netToken);
    if (rc == kIOReturnBusy && !final) return rc;
    // During forced stop no workloop callback may renew the ticket.
    // Even when busy, the Ethernet worker expires it independently.
    netToken = 0;
    OSSafeReleaseNULL(netService);
    return rc == kIOReturnNotReady ? kIOReturnSuccess : rc;
}

IOReturn YudiStationProbe::lease(yw_transfer &r)
{
    if (r.op == yw_io::borrow) {
        if (netService || r.lease) return kIOReturnBusy;
        auto *service = yw_copy_route();
        if (!service) return kIOReturnNotReady;
        IOReturn rc = yw_wifi_route(service, yw_route::borrow, netToken);
        if (rc != kIOReturnSuccess) {
            service->release();
            return rc;
        }
        netService = service;
        rc = checkInterface(); // revalidate the station after the empty-read barrier
        if (rc != kIOReturnSuccess) {
            returnNet(true);
            return rc;
        }
        r.lease = netToken;
        return kIOReturnSuccess;
    }
    if (!netService || !r.lease || r.lease != netToken) return kIOReturnNotReady;
    if (r.op == yw_io::giveBack) {
        IOReturn rc = returnNet(false);
        if (!rc) r.lease = 0;
        return rc;
    }
    if (r.op == yw_io::renew)
        return yw_wifi_route(netService, yw_route::renew, netToken);
    return kIOReturnBadArgument;
}
