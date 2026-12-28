// SPDX-License-Identifier: MIT
// One ordered workloop gate. No untyped object access, additional daemon,
// RX polling thread or synthetic success when a real provider is missing.
#ifdef YUDI_WIFI_HANDOFF
#include "net-handoff.h"
#include "station-handoff.inc"
#else
extern "C" long linux64_net_send(const void *, unsigned long);
extern "C" long linux64_net_recv(void *, unsigned long);
#endif

IOReturn yudi_wifi_station_io(IOService *service, yw_transfer *request);
IOReturn yudi_wifi_station_io(IOService *service, yw_transfer *request)
{
    return static_cast<YudiStationProbe *>(service)->transfer(request);
}

#ifndef YUDI_WIFI_HANDOFF
static bool yw_ethernet_active()
{
    // Both transports would compete for the single xnu0 receive queue.
    // The offline coexistence collection must never read or write it.
    auto *resources = IOService::getResourceService();
    return !resources || resources->getProperty("XnuEthernet");
}

#endif

IOReturn YudiStationProbe::removeInterface()
{
    if (changing) return kIOReturnBusy;
    if (!network.holder) return kIOReturnSuccess;
#ifdef YUDI_WIFI_HANDOFF
    disabled = true;
    if (returnNet(false) == kIOReturnBusy) return kIOReturnBusy;
#endif
#ifdef YUDI_WIFI_SKYWALK
    if (pumping || !completeTx()) return kIOReturnBusy;
#endif
    if (timer && !observedLink && !session->accepted && !session->ending) timer->cancelTimeout();
    disabled = changing = true;
    IOReturn ret = unbindBSD(0);
    if (ret == kIOReturnSuccess) {
        auto *owner = network.holder;
        network = {};
        linked = false;
#ifdef YUDI_WIFI_SKYWALK
        releaseQueues();
#endif
        owner->release();
    }
    changing = false;
    return ret;
}

IOReturn YudiStationProbe::bindInterface(yw_transfer &r)
{
    if (changing || network.holder || session->cursor.active) return kIOReturnBusy;
    auto *q = r.queues;
    if (!q || !q->holder || q->holder != r.owner || !q->txPool || !q->rxPool ||
        !q->submit || !q->txComplete || !q->rxComplete ||
        q->submit == q->txComplete || q->submit == q->rxComplete ||
        q->txComplete == q->rxComplete || !yw_same_station(&q->station, &session->identity) ||
        yw_u32(q->registration) != 1 || yw_u32(q->registration + 4) != YW_REG_BYTES ||
        __builtin_memcmp(q->registration + YW_REG_MAC, session->identity.addr, 6))
        return kIOReturnBadArgument;
    yw_radio radio{};
    if (yw_bound_radio(&session->identity, &radio) != YW_READY || bsdInterface())
        return kIOReturnNotReady;
    disabled = changing = true;
    network = *q;
    network.holder->retain();
    IOSkywalkPacketQueue *queues[] = {network.submit, network.txComplete, network.rxComplete};
    IOReturn ret = bindBSD(network.registration, queues, 3, network.txPool, network.rxPool);
    if (ret != kIOReturnSuccess) {
        auto *owner = network.holder;
        network = {};
        owner->release();
        changing = false;
        return ret;
    }
    changing = false;
    if (!++attachment) ++attachment;
    r.serial = attachment;
    r.generation = session->identity.generation;
    // A return code from registration does not establish a working ifnet.
    // Do not use the pointer beyond this check or wait here for matching.
    if (!bsdInterface() || !session->accepting || isInactive() ||
        yw_bound_radio(&session->identity, &radio) != YW_READY ||
        __builtin_memcmp(network.registration + YW_REG_MAC, session->identity.addr, 6) ||
        timer->setTimeoutMS(250) != kIOReturnSuccess) {
        ret = removeInterface();
        return ret == kIOReturnSuccess ? kIOReturnNotReady : ret;
    }
    linked = (radio.flags & YW_RADIO_ASSOC) != 0;
    disabled = false;
    return kIOReturnSuccess;
}

IOReturn YudiStationProbe::checkInterface()
{
    if (changing) return kIOReturnBusy;
    if (disabled || !network.holder) return kIOReturnNotReady;
    yw_radio radio{};
    unsigned rc = yw_bound_radio(&session->identity, &radio);
    if (rc == YW_BUSY) return kIOReturnBusy;
    if (rc != YW_READY || !bsdInterface() || !(radio.flags & YW_RADIO_ON)) {
        disabled = true;
        return kIOReturnNotReady;
    }
    if (!(radio.flags & YW_RADIO_ASSOC)) {
        // Before the first association, discovery must still work. Once a
        // link was lost the old queues may contain packets for the old AP.
        if (linked) disabled = true;
        return kIOReturnNotReady;
    }
    linked = true;
    return kIOReturnSuccess;
}

void YudiStationProbe::watchInterface()
{
    if (!timer || !session->accepting || isInactive() ||
        (!observedLink && (!network.holder || disabled))) return;
    yw_radio radio{};
    unsigned state = yw_bound_radio(&session->identity, &radio);
    if (state != YW_BUSY) {
        bool up = state == YW_READY && (radio.flags & YW_RADIO_ASSOC);
        if (network.holder) {
#ifdef YUDI_WIFI_SKYWALK
            // During an unleased explicit join the prior AP can drop before
            // REC selects the new target. Identity and power must still hold.
            if (requested && !netService && !observedLink && !up) linked = false;
#endif
            if (state != YW_READY || !bsdInterface() || (linked && !up)) disabled = true;
            if (up) linked = true;
        }
        if (observedLink && !up) {
            // Only withdraw a link actually reported by this station.
            // The six bytes are the last acknowledged AP, not own_addr.
            unsigned char link[16]{};
            __builtin_memcpy(link, associated.addr, 6);
            observedLink = false;
            associated = {};
            session->notifying = true;
            postMessage(YW_LINK_STATUS, link, sizeof link, true);
            session->notifying = false;
        }
    }
#ifdef YUDI_WIFI_HANDOFF
#ifdef YUDI_WIFI_SKYWALK
    if (disabled && path == Path::online) {
        retirePort();
        return;
    }
#endif
    if (disabled) returnNet(true);
#endif
    if (timer && session->accepting && !session->accepted && !session->ending &&
        (observedLink || (network.holder && !disabled)) &&
        timer->setTimeoutMS(250) != kIOReturnSuccess) {
        disabled = true;
#ifdef YUDI_WIFI_HANDOFF
        returnNet(true);
#endif
        IOLog("YudiStation: interface monitor unavailable\n");
    }
}

IOReturn YudiStationProbe::doTransfer(yw_transfer &r)
{
#ifdef YUDI_WIFI_SKYWALK
    if (r.op == yw_io::match) {
        if (matched || network.holder) return kIOReturnBusy;
        matched = true;
        return provision(r);
    }
    if (r.op == yw_io::provision) return provision(r);
    if (r.op == yw_io::current) {
        // Retrieve a matched station's attachment for an explicit borrow
        // or failed-unbind retry. Never expose an active borrower's lease.
        if (changing || pumping || netService) return kIOReturnBusy;
        if (!submit || network.holder != this) return kIOReturnNotReady;
        r = {yw_io::current,nullptr,this,session->identity.generation,attachment,nullptr,0,0};
        return kIOReturnSuccess;
    }
#endif
    if (r.op == yw_io::bind) return bindInterface(r);
    if (!network.holder || r.owner != network.holder || r.serial != attachment ||
        !yw_same(r.generation, session->identity.generation))
        return kIOReturnNotReady;
    if (r.op == yw_io::unbind) {
#ifdef YUDI_WIFI_SKYWALK
        matched = false;
#endif
        return removeInterface();
    }
#ifdef YUDI_WIFI_HANDOFF
    if (r.op == yw_io::giveBack) return lease(r);
#endif
    IOReturn status = checkInterface();
#ifdef YUDI_WIFI_HANDOFF
    if (status && disabled) returnNet(true);
    if (status || r.op == yw_io::check) return status;
    if (r.op == yw_io::borrow || r.op == yw_io::renew) return lease(r);
    if (!netService || !r.lease || r.lease != netToken) return kIOReturnNotReady;
#ifdef YUDI_WIFI_SKYWALK
    if (r.op == yw_io::pump) return pump();
#endif
    if (!r.bytes) return kIOReturnNotReady;
#else
    if (status || r.op == yw_io::check) return status;
    if (!r.bytes || yw_ethernet_active()) return kIOReturnNotReady;
#endif
    if (r.op == yw_io::transmit) {
        if (r.count < 14 || r.count > YW_FRAME_BYTES ||
            __builtin_memcmp(r.bytes+6, session->identity.addr, 6)) return kIOReturnBadArgument;
#ifdef YUDI_WIFI_HANDOFF
        return yw_wifi_route(netService, yw_route::send, netToken, r.bytes, &r.count);
#else
        return linux64_net_send(r.bytes, r.count) == static_cast<long>(r.count)
            ? kIOReturnSuccess : kIOReturnError;
#endif
    }
    if (r.op != yw_io::receive || r.count < YW_FRAME_BYTES) return kIOReturnBadArgument;
#ifdef YUDI_WIFI_HANDOFF
    status = yw_wifi_route(netService, yw_route::receive, netToken, r.bytes, &r.count);
    if (status != kIOReturnSuccess) return status;
    long n = r.count;
#else
    long n = linux64_net_recv(r.bytes, YW_FRAME_BYTES);
#endif
    if (!n) return kIOReturnNotReady;
    if (n < 14 || n > YW_FRAME_BYTES ||
        (!(r.bytes[0] & 1) && __builtin_memcmp(r.bytes, session->identity.addr, 6)) ||
        checkInterface() != kIOReturnSuccess) {
#ifdef YUDI_WIFI_HANDOFF
        if (disabled) returnNet(true);
#endif
        __builtin_memset(r.bytes, 0, YW_FRAME_BYTES);
        return kIOReturnError;
    }
    r.count = static_cast<unsigned>(n);
    return kIOReturnSuccess;
}
