// SPDX-License-Identifier: MIT
// Offline class link check, never in the deployed KC. Match inherited slots
// using their exact KC symbols. Untyped slots must never be called. Object
// size comes from the live 26B123 family. Payloads and registration are offline.
#include "wcl-scan.h"
#ifdef YUDI_WIFI_INTERFACE
#include "wifi-interface.h"
#endif
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOWorkLoop.h>
#include <kern/clock.h>
#include <net/ethernet.h>
#include "controller-family.h"
#include "station-types.inc"

class IO80211InfraProtocol : public IOService {
    OSDeclareAbstractStructors(IO80211InfraProtocol)
#include "station-abi.inc"
#include "station-extra.inc"
private:
    // Only the family owns this storage. Do not access any field by offset.
    unsigned char reservedStation[304 - sizeof(IOService)];
};
static_assert(sizeof(IO80211InfraProtocol) == 304, "26B123 station ABI");
#endif

#ifdef YUDI_WIFI_SKYWALK
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
#include <mach/mach_time.h>
#endif
#include "skywalk-family.h"
#endif

class YudiStationProbe final : public IO80211InfraProtocol {
    OSDeclareDefaultStructors(YudiStationProbe)
    struct Session {
        yw_client cursor;
        yw_filter filter;
        yw_message message;
        UInt64 deadline;
        IOReturn result;
        unsigned retries;
        bool accepting, accepted, ending, joining, notifying;
        yw_target target;
        yw_station identity;
    };
    ether_addr address{};
    enum class Action { scan, join, abort, shutdown, network, leave, cancelJoin };
    IO80211Controller *controller = nullptr; // retained by the service relationship
    IOWorkLoop *loop = nullptr; // held until free, including concurrent queries during stop
    Session *session = nullptr;
    IOTimerEventSource *timer = nullptr;
    static void tick(OSObject *owner, IOTimerEventSource *);
    static IOReturn dispatch(OSObject *, void *, void *, void *, void *);
    IOReturn perform(Action action, void *request = nullptr);
    IOReturn begin(bool join, void *request);
    void advance();
    void finish(IOReturn status);
    void publishResult(IOReturn);
public:
#ifdef YUDI_WIFI_INTERFACE
private:
#ifdef YUDI_WIFI_HANDOFF
    OSObject *netService = nullptr;
    UInt64 netToken = 0;
    IOReturn lease(yw_transfer &);
    IOReturn returnNet(bool final);
#endif
#ifdef YUDI_WIFI_SKYWALK
    IOSkywalkPacketBufferPool *txPool = nullptr, *rxPool = nullptr;
    IOSkywalkTxSubmissionQueue *submit = nullptr;
    IOSkywalkTxCompletionQueue *txComplete = nullptr;
    IOSkywalkRxCompletionQueue *rxComplete = nullptr;
    IOSkywalkPacket *pendingTx = nullptr;
    unsigned attachedQueues = 0;
    bool pumping = false;
    enum class Path { idle, acquiring, online, retiring };
    Path path = Path::idle;
    IOTimerEventSource *wakeTimer = nullptr;
    bool matched = false, requested = false;
    unsigned closeAttempts = 0, missed = 0;
    UInt64 until = 0, nextRenewal = 0, leaseTicks = 0;
    yw_transfer claim{};
    yw_key choice{};
    static void dataTick(OSObject *, IOTimerEventSource *);
    IOReturn prepareChoice();
    void serviceData();
    void retirePort();
    void attemptRelease();
    IOReturn cancelChoice(bool);
    void settleChoice(IOReturn);
    IOReturn provision(yw_transfer &);
    void releaseQueues();
    bool completeTx();
    IOReturn pump();
    static unsigned submitPackets(OSObject *, IOSkywalkTxSubmissionQueue *,
                                  IOSkywalkPacket *const *, unsigned, void *);
#endif
    yw_queues network{};
    UInt64 attachment = 0;
    bool changing = false, linked = false, disabled = true;
    IOReturn bindInterface(yw_transfer &);
    IOReturn removeInterface();
    IOReturn checkInterface();
    void watchInterface();
    bool observedLink = false;
    yw_target associated{};
    IOReturn doTransfer(yw_transfer &);
public:
    IOReturn transfer(yw_transfer *r) { return perform(Action::network, r); }
    IOSkywalkPacketQueue *getTxSubQueue(apple80211_wme_ac) override { return network.submit; }
    IOSkywalkPacketQueue *getRxCompQueue() override { return network.rxComplete; }
    IOSkywalkPacketQueue *getTxCompQueue() override { return network.txComplete; }
    IOSkywalkPacketBufferPool *getTxPacketPool() override { return network.txPool; }
    IOSkywalkPacketBufferPool *getRxPacketPool() override { return network.rxPool; }
    unsigned getNumTxQueues() override { return network.submit ? 1 : 0; }
#endif
    bool bindStation(IO80211Controller *parent, const yw_station &identity);
    void stop(IOService *parent) override;
    void free() override;
    bool prepareScan(IOWorkLoop *work);
    void detachScan();
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
#include "station-decline.inc"
#endif
    IOReturn getCHANNEL(apple80211_channel_data *) override;
    IOReturn getHW_ADDR(apple80211_hw_mac_address *) override;
    IOReturn setWCL_ASSOCIATE(apple80211AssocCandidates *) override;
#ifdef YUDI_WIFI_SKYWALK
    IOReturn setWCL_LEAVE_NETWORK(apple80211_leave_network *) override { return perform(Action::leave); }
    IOReturn setWCL_JOIN_ABORT(apple80211_wcl_abort_join *) override { return perform(Action::cancelJoin); }
#endif
    IOReturn setWCL_SCAN_REQ(apple80211ScanRequest *) override;
    IOReturn setWCL_SCAN_ABORT(void *) override;
};
static_assert(!__is_abstract(YudiStationProbe), "missing station operation");
OSDefineMetaClassAndStructors(YudiStationProbe, IO80211InfraProtocol)

#ifdef YUDI_WIFI_INTERFACE
#include "wifi-interface.inc"
#ifdef YUDI_WIFI_SKYWALK
#include "skywalk-port.inc"
#include "skywalk-workloop.inc"
#endif
#endif

// Return the factory retain only after both attachments and the family start.
// The controller publishes the pair. Registration is not part of a rollback.
IOService *yudi_create_station(IO80211Controller *parent, const yw_station &identity);
IOService *yudi_create_station(IO80211Controller *parent, const yw_station &identity)
{
    auto *station = new YudiStationProbe;
    if (station && !station->bindStation(parent, identity)) OSSafeReleaseNULL(station);
    return station;
}

bool YudiStationProbe::bindStation(IO80211Controller *parent, const yw_station &identity)
{
    static_assert(sizeof(ether_addr) == sizeof(identity.addr), "station MAC size");
    if (!parent || session || !yw_station_valid(&identity) ||
        !IO80211InfraProtocol::init()) return false;
    __builtin_memcpy(&address, identity.addr, sizeof(identity.addr));
    if (!IO80211InfraProtocol::initRadio(parent, &address) ||
        !prepareScan(parent->getWorkLoop())) return false;
    session->identity = identity;
    setInterfaceRole(1);
    setInterfaceId(1);
    if (attach(parent)) {
        if (parent->attachInterface(this, parent)) {
            // attachInterface alone does not run the station scan manager.
            if (IO80211InfraProtocol::start(parent)) {
                yw_radio radio{};
                if (yw_bound_radio(&session->identity, &radio) == YW_READY) {
                    controller = parent;
                    session->accepting = true;
                    return true;
                }
                // A restart or identity change during start invalidates the pair.
                detachScan();
                IO80211InfraProtocol::stop(parent);
            }
            parent->detachInterface(this, true);
        }
        detach(parent);
    }
    detachScan();
    return false;
}

void YudiStationProbe::stop(IOService *parent)
{
    if (!controller || parent != controller) return;
    detachScan();
#ifdef YUDI_WIFI_INTERFACE
#ifdef YUDI_WIFI_HANDOFF
    if (returnNet(true) == kIOReturnBusy)
        IOLog("YudiStation: transport return deferred to Ethernet expiry\n");
#endif
    if (removeInterface() != kIOReturnSuccess)
        IOLog("YudiStation: retaining queue owner after deregistration failure\n");
#endif
    IO80211InfraProtocol::stop(parent);
    controller->detachInterface(this, true);
    controller = nullptr;
    // The IOService owner performs detach after stop.
}

void YudiStationProbe::free()
{
    if (session) IOFree(session, sizeof(Session));
    OSSafeReleaseNULL(loop);
    IO80211InfraProtocol::free();
}

bool YudiStationProbe::prepareScan(IOWorkLoop *work)
{
    if (!work || session || timer) return false;
    session = static_cast<Session *>(IOMallocZero(sizeof(Session)));
    if (!session) return false;
    timer = IOTimerEventSource::timerEventSource(this, &tick);
    if (!timer || work->addEventSource(timer) != kIOReturnSuccess) {
        OSSafeReleaseNULL(timer);
        return false;
    }
    loop = work;
    loop->retain();
    return true;
}

IOReturn YudiStationProbe::getCHANNEL(apple80211_channel_data *out)
{
    if (!out) return kIOReturnBadArgument;
    yw_radio radio{};
    unsigned state = session ? yw_bound_radio(&session->identity, &radio) : static_cast<unsigned>(YW_STALE);
    unsigned r = yw_channel_reply(state, &radio, out, YW_CHANNEL_BYTES);
    if (r == YW_READY) return kIOReturnSuccess;
    return r == YW_BUSY ? kIOReturnBusy : kIOReturnNotReady;
}

IOReturn YudiStationProbe::getHW_ADDR(apple80211_hw_mac_address *data)
{
    if (!data) return kIOReturnBadArgument;
    __builtin_memset(data, 0, YW_HW_ADDR_BYTES);
    yw_radio radio{};
    if (!session || yw_bound_radio(&session->identity, &radio) != YW_READY) return kIOReturnNotReady;
    return yw_hw_address(session->identity.addr, data, YW_HW_ADDR_BYTES)
        ? kIOReturnSuccess : kIOReturnNotReady;
}

// Submit and stop on the same workloop as timer callbacks. runAction is
// synchronous and recursive. Never keep pointers to callers' WCL requests.
IOReturn YudiStationProbe::perform(Action action, void *request)
{
    if (!loop || (action != Action::shutdown && isInactive())) return kIOReturnNotReady;
    return loop->runAction(dispatch, this, &action, request);
}

IOReturn YudiStationProbe::dispatch(OSObject *owner, void *op, void *request, void *, void *)
{
    auto *station = static_cast<YudiStationProbe *>(owner);
    Session *s = station->session;
    auto action = *static_cast<Action *>(op);
    if (action == Action::shutdown) {
        s->accepting = false;
        station->timer->cancelTimeout();
#ifdef YUDI_WIFI_SKYWALK
        if (station->wakeTimer) station->wakeTimer->cancelTimeout();
        if (station->path == Path::acquiring)
            station->settleChoice(kIOReturnAborted);
#endif
        if (s->cursor.active) station->finish(kIOReturnAborted);
        return kIOReturnSuccess;
    }
    if (!s->accepting || station->isInactive()) return kIOReturnNotReady;
    if (s->notifying || s->ending) return kIOReturnBusy;
#ifdef YUDI_WIFI_SKYWALK
    if (station->pumping || station->changing) return kIOReturnBusy;
    if (action == Action::cancelJoin || action == Action::leave)
        return station->cancelChoice(action == Action::leave);
    if (action == Action::network && (station->requested || station->path != Path::idle))
        return kIOReturnBusy;
#endif
#ifdef YUDI_WIFI_INTERFACE
    if (action == Action::network)
        return station->doTransfer(*static_cast<yw_transfer *>(request));
#endif
    if (action == Action::abort) {
        if (s->joining || !s->accepted) return kIOReturnNotReady;
        station->finish(kIOReturnAborted);
        return kIOReturnSuccess;
    }
    if (s->accepted) return kIOReturnBusy;
    // An exhausted END retry still owns the old ticket. Attempt exactly
    // one cleanup before a new request. Never overwrite a busy owner.
    if (s->cursor.active && yudi_wifi_stop(&s->cursor) != YW_READY) return kIOReturnBusy;
    return station->begin(action == Action::join, request);
}

IOReturn YudiStationProbe::setWCL_SCAN_REQ(apple80211ScanRequest *request)
{
    return perform(Action::scan, request);
}

IOReturn YudiStationProbe::setWCL_ASSOCIATE(apple80211AssocCandidates *request)
{
    return perform(Action::join, request);
}

IOReturn YudiStationProbe::setWCL_SCAN_ABORT(void *)
{
    return perform(Action::abort);
}

IOReturn YudiStationProbe::begin(bool join, void *request)
{
    const int rc = join ? yw_open_target(request, YW_ASSOC_PREFIX, &session->target)
                        : yw_scan_filter(request, YW_SCAN_BYTES, &session->filter);
    if (rc) return rc == -2 ? kIOReturnUnsupported : kIOReturnBadArgument;
    yw_radio radio{};
    unsigned state = yw_bound_radio(&session->identity, &radio);
    if (state == YW_BUSY) return kIOReturnBusy;
    if (state != YW_READY || !yw_radio_valid(&radio) || !(radio.flags & YW_RADIO_ON))
        return kIOReturnNotReady;
#ifdef YUDI_WIFI_SKYWALK
    if (join && matched) {
        IOReturn rc = prepareChoice();
        if (rc) return rc;
    }
#endif
    const unsigned r = join ? yudi_wifi_join(&session->cursor, &session->target)
                            : yudi_wifi_begin(&session->cursor);
    if (r != YW_PENDING) return r == YW_BUSY ? kIOReturnBusy : kIOReturnNotReady;
#ifdef YUDI_WIFI_SKYWALK
    if (join && matched) {
        requested = true;
        choice = session->cursor.request.key;
        // Unlike the scan deadline, this authorization must expire asleep.
        until = mach_continuous_time() + 32 * leaseTicks;
        claim = {yw_io::borrow,nullptr,this,session->identity.generation,attachment,nullptr,0,0};
    }
#endif
    session->joining = join;
    session->retries = 0;
    clock_interval_to_deadline(join ? 32 : 20, kSecondScale, &session->deadline);
    IOReturn armed = timer->setTimeoutMS(40);
    session->accepted = armed == kIOReturnSuccess;
    if (!session->accepted) finish(armed); // reclaim, but no unsolicited completion
    return armed;
}

void YudiStationProbe::tick(OSObject *owner, IOTimerEventSource *)
{
    auto *station = static_cast<YudiStationProbe *>(owner);
#ifdef YUDI_WIFI_INTERFACE
    // finish() handles rearming on completion and on external cancellation.
    if (!station->session->accepted && !station->session->ending) {
        station->watchInterface();
        return;
    }
#endif
    station->advance();
#ifdef YUDI_WIFI_INTERFACE
    if (station->session->accepted || station->session->ending) station->watchInterface();
#endif
}

void YudiStationProbe::advance()
{
    if (isInactive() || !session || !session->accepting || !session->cursor.active) return;
    if (session->ending) return finish(session->result);
    if (!session->accepted) return;
    UInt64 now;
    clock_get_uptime(&now);
    if (now >= session->deadline) return finish(kIOReturnTimeout);
    yw_radio radio{};
    const unsigned state = yw_bound_radio(&session->identity, &radio);
    if (state == YW_BUSY) {
        if (timer->setTimeoutMS(40) != kIOReturnSuccess) finish(kIOReturnError);
        return;
    }
    if (state != YW_READY || session->cursor.request.key.boot != session->identity.generation.boot)
        return finish(kIOReturnNotReady);
    for (unsigned n = 0; n != 8; ++n) {
        unsigned r = yudi_wifi_next(&session->cursor);
        if (r == YW_PENDING || r == YW_BUSY) {
            if (timer->setTimeoutMS(40) != kIOReturnSuccess) finish(kIOReturnError);
            return;
        }
        if (r != YW_READY) return finish(kIOReturnError);
        if (!session->cursor.total) return finish(kIOReturnSuccess);
        if (session->joining) return finish(kIOReturnError); // a receipt cannot carry BSS rows
        unsigned bytes = yw_beacon(&session->filter, &session->cursor.request.record,
                                   &session->message);
        if (bytes) {
            session->notifying = true;
            postMessage(YW_RESULT, session->message.data, bytes, true);
            session->notifying = false;
        }
        if (!session->accepting || !session->accepted || session->ending) return;
        if (session->cursor.next == session->cursor.total) return finish(kIOReturnSuccess);
    }
    if (timer->setTimeoutMS(1) != kIOReturnSuccess) finish(kIOReturnError);
}

void YudiStationProbe::finish(IOReturn status)
{
    if (!session || !session->cursor.active) return;
    timer->cancelTimeout();
    session->result = status;
    session->ending = true;
    unsigned r = yudi_wifi_stop(&session->cursor);
    // Limit retries to four asynchronous wakeups, including timer-arm errors.
    // Teardown cannot schedule against a removed workloop source.
    if (r == YW_BUSY && session->accepting && session->retries < 4) {
        ++session->retries;
        if (timer->setTimeoutMS(5) == kIOReturnSuccess) return;
    }
    if (r == YW_BUSY && !session->accepting) r = yudi_wifi_stop(&session->cursor);
    if (r != YW_READY) {
        status = kIOReturnError;
        if (r == YW_BUSY) IOLog("YudiStation: scan END still busy\n");
    }
#ifdef YUDI_WIFI_SKYWALK
    if (session->joining && requested) {
        requested = false;
        if (status == kIOReturnSuccess && session->accepted && session->accepting &&
            !isInactive() && mach_continuous_time() < until &&
            choice.serial && choice.boot == session->identity.generation.boot &&
            yw_same(choice, session->cursor.request.key) && attachment == claim.serial) {
            // An accepted REC operation is not yet a registered, usable path.
            // Defer the WCL completion until the FIFO is really available.
            session->ending = false;
            path = Path::acquiring;
            until = mach_continuous_time() + leaseTicks;
            serviceData();
            return;
        }
        if (!status) status = kIOReturnNotReady;
        choice = {};
        claim = {};
    }
#endif
    yw_radio radio{};
    if (status == kIOReturnSuccess && (yw_bound_radio(&session->identity, &radio) != YW_READY ||
        (session->joining && !(radio.flags & YW_RADIO_ASSOC))))
        status = kIOReturnNotReady;
    publishResult(status);
}

void YudiStationProbe::publishResult(IOReturn status)
{
    const bool joining = session->joining;
    const bool accepted = session->accepted;
    session->accepted = session->joining = session->ending = false;
    if (!accepted) {
#ifdef YUDI_WIFI_INTERFACE
        watchInterface();
#endif
        return;
    }
    session->notifying = true;
    if (!joining) {
        session->result = status;
        postMessage(YW_DONE_EVENT, &session->result, sizeof(session->result), true);
    } else {
        // REC confirms the link, lease and route. It has no first-beacon notification.
        yw_join_events events;
        yw_join_result(&events, &session->target, status);
        postMessage(YW_ASSOC_DONE, events.association, sizeof events.association, true);
        if (session->accepting && status == kIOReturnSuccess) {
#ifdef YUDI_WIFI_INTERFACE
            associated = session->target;
            observedLink = true;
#endif
            postMessage(YW_LINK_STATUS, events.link, sizeof events.link, true);
        }
        if (session->accepting)
            postMessage(YW_CONNECTED, events.completion, sizeof events.completion, true);
    }
    session->notifying = false;
#ifdef YUDI_WIFI_INTERFACE
    // finish may be entered from a cancellation, not just a timer callback.
    watchInterface();
#endif
}

void YudiStationProbe::detachScan()
{
    if (!timer) return;
    const bool stopped = perform(Action::shutdown) == kIOReturnSuccess;
    if (!stopped) timer->cancelTimeout();
#ifdef YUDI_WIFI_SKYWALK
    if (wakeTimer) {
        wakeTimer->cancelTimeout();
        loop->removeEventSource(wakeTimer);
        OSSafeReleaseNULL(wakeTimer);
    }
#endif
    loop->removeEventSource(timer);
    if (!stopped) {
        // The station is either unpublished or terminating. No WCL callback
        // outside its gate. The source has been drained, retire the ticket.
        session->accepting = false;
        unsigned r = session->cursor.active ? yudi_wifi_stop(&session->cursor)
                                            : static_cast<unsigned>(YW_STALE);
        if (r == YW_BUSY) r = yudi_wifi_stop(&session->cursor);
        IOLog("YudiStation: shutdown gate unavailable, END status %u\n", r);
    }
    OSSafeReleaseNULL(timer);
}
