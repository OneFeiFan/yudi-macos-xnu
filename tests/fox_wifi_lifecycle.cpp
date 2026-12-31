// SPDX-License-Identifier: MIT
// Run the actual controller/station implementations with an in-process,
// single-threaded IOService model. No connection to a kernel or radio.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include "wcl-scan.h"
#include "scan-slot.h"

#define YUDI_WIFI_LIFECYCLE_REPLAY 1
#define OSDeclareDefaultStructors(className)
#define OSDefineMetaClassAndStructors(className, baseClass)
#define OSSafeReleaseNULL(obj) do { if (obj) (obj)->release(); (obj) = nullptr; } while (0)

using IOReturn = unsigned;
using SInt32 = int;
using UInt16 = uint16_t;
using UInt64 = uint64_t;
enum : unsigned {
    kIOReturnSuccess, kIOReturnError, kIOReturnBusy, kIOReturnNotReady, kIOReturnAborted,
    kIOReturnTimeout, kIOReturnUnsupported, kIOReturnBadArgument, kSecondScale = 1000
};
static UInt64 now;
static void clock_get_uptime(UInt64 *t) { *t = now; }
static void clock_interval_to_deadline(unsigned n, unsigned scale, UInt64 *d) { *d = now+n*scale; }
enum Fail { ok, initController, attachController, startController, noLoop, initStation, noRadio,
            heap, createTimer, addSource, attachStation, connectStation, startStation, armTimer, terminateRefused, shutdownGate };
static Fail fail;
static int objects, allocations, sources, published, attached, controllers, stations, bindings, logged;
static unsigned busyEnds, endCalls, radioStatus = YW_READY, radioFlags = YW_RADIO_ON;
static std::vector<unsigned> events;
static unsigned doneStatus;
static void IOLog(const char *,...) { ++logged; }
static void *IOMallocZero(size_t size) { if (fail==heap) return nullptr; ++allocations; return calloc(1,size); }
static void IOFree(void *p,size_t) { assert(p); --allocations; std::free(p); }

struct OSObject {
    unsigned refs = 1;
    OSObject() { ++objects; }
    virtual ~OSObject() { --objects; }
    virtual void free() {}
    void retain() { ++refs; }
    void release() { assert(refs); if (!--refs) { free(); delete this; } }
};
struct IOService : OSObject {
    IOService *parent = nullptr, *child = nullptr;
    bool inactive = false, registered = false;
#ifdef YUDI_WIFI_INTERFACE
    static IOService *getResourceService();
    bool getProperty(const char *);
#endif
    bool isInactive() const { return inactive; }
    IOService *getProvider() { return parent; }
    bool attach(IOService *p) {
        if (fail == (p->parent ? attachStation : attachController)) return false;
        assert(!parent && !p->child);
        parent = p; p->child = this; ++attached;
        return true;
    }
    void detach(IOService *p) {
        assert(parent==p && p->child==this);
        --attached; parent = p->child = nullptr;
    }
    virtual bool start(IOService *) { return true; }
    virtual void stop(IOService *) {}
    void registerService() {
        assert(!registered && controllers==1 && stations==1 && bindings==1);
        registered = true; ++published;
    }
    bool terminate() {
        if (fail==terminateRefused) return false;
        assert(!inactive && registered);
        inactive = true;
        if (child) assert(child->terminate());
        stop(parent);
        detach(parent);
        return true;
    }
};
struct IOTimerEventSource : OSObject {
    OSObject *target;
    using Callback = void(*)(OSObject *, IOTimerEventSource *);
    Callback fn;
    unsigned delay = 0;
    static IOTimerEventSource *timerEventSource(OSObject *o, Callback cb) {
        if (fail==createTimer) return nullptr;
        auto *t = new IOTimerEventSource;
        t->target = o; t->fn = cb;
        return t;
    }
    void cancelTimeout() { delay = 0; }
    IOReturn setTimeoutMS(unsigned ms) {
        assert(sources==1);
        if (fail==armTimer) return kIOReturnError;
        delay=ms;
        return kIOReturnSuccess;
    }
};
static IOTimerEventSource *timer;
#ifdef YUDI_WIFI_SKYWALK
static IOTimerEventSource *wakeMock;
static UInt64 mach_continuous_time();
static void clock_interval_to_absolutetime_interval(unsigned,unsigned,UInt64 *);
#endif
#ifdef YUDI_WIFI_SKYWALK
struct IOEventSource : OSObject {
    bool open = false;
    void enable() { open = true; }
    void disable() { open = false; }
};
static std::vector<IOEventSource *> activeQueues;
static unsigned failSource;
static bool gated=true;
#endif
struct IOWorkLoop : OSObject {
#ifdef YUDI_WIFI_SKYWALK
    bool inGate() const { return gated; }
    IOReturn addEventSource(IOEventSource *q) {
        if (activeQueues.size()+1==failSource) return kIOReturnError;
        activeQueues.push_back(q); return kIOReturnSuccess;
    }
    void removeEventSource(IOEventSource *q) {
        assert(!activeQueues.empty() && activeQueues.back()==q);
        activeQueues.pop_back();
    }
#endif
    using Action = IOReturn(*)(OSObject *,void *,void *,void *,void *);
    IOReturn runAction(Action cb, OSObject *target, void *a, void *b) {
        if (fail==shutdownGate) return kIOReturnError;
        return cb(target,a,b,nullptr,nullptr);
    }
    IOReturn addEventSource(IOTimerEventSource *t) {
        if (fail==addSource) return kIOReturnError;
#ifdef YUDI_WIFI_SKYWALK
        if (timer) {
            assert(!wakeMock && t!=timer);
            wakeMock=t;
            return kIOReturnSuccess;
        }
#endif
        assert(!timer);
        timer=t; ++sources;
        return kIOReturnSuccess;
    }
    void removeEventSource(IOTimerEventSource *t) {
#ifdef YUDI_WIFI_SKYWALK
        if (t==wakeMock) { assert(!t->delay); wakeMock=nullptr; return; }
        assert(!wakeMock);
#endif
        assert(t==timer && t->delay==0);
        timer=nullptr; --sources;
    }
};
static IOWorkLoop loop;
static void fire(unsigned delay) {
    assert(timer && timer->delay==delay);
    now+=delay;
    timer->delay=0;
    timer->fn(timer->target,timer);
}
struct ether_addr { uint8_t octets[6]; };
using IOEthernetAddress = ether_addr;
struct IO80211SkywalkInterface;
struct CCLogStream;
struct CommonFaultReporter;
struct apple80211_version_data;
struct apple80211_capability_data;
struct apple80211_power_data;
struct apple80211_country_code_data;
struct apple80211_debug_command;
struct apple80211_channel_data;
struct apple80211_hw_mac_address { uint8_t bytes[YW_HW_ADDR_BYTES]; };
struct apple80211ScanRequest { uint8_t bytes[YW_SCAN_BYTES]; };
#ifdef YUDI_WIFI_SKYWALK
struct apple80211_leave_network {};
struct apple80211_wcl_abort_join {};
#endif
struct apple80211AssocCandidates { uint8_t bytes[YW_ASSOC_PREFIX]; };
struct IO80211Controller : IOService {
    bool init(void *) { return fail!=initController; }
    bool start(IOService *) override { if (fail==startController) return false; ++controllers; return true; }
    void stop(IOService *) override { assert(!bindings && !stations); --controllers; }
    IOWorkLoop *getWorkLoop() { return fail==noLoop ? nullptr : &loop; }
    bool attachInterface(IOService *s, IOService *p) {
        assert(p==this && s->parent==p && !bindings);
        if (fail==connectStation) return false;
        ++bindings; return true;
    }
    void detachInterface(IOService *s,bool) { assert(s->parent==this && bindings==1); --bindings; }
    virtual IOReturn getHardwareAddress(IOEthernetAddress *) = 0;
    virtual bool isCommandProhibited(int) = 0;
    virtual SInt32 handleCardSpecific(IO80211SkywalkInterface *,unsigned long,void *,bool) = 0;
    virtual IOReturn getDRIVER_VERSION(IO80211SkywalkInterface *,apple80211_version_data *) = 0;
    virtual IOReturn getHARDWARE_VERSION(IO80211SkywalkInterface *,apple80211_version_data *) = 0;
    virtual IOReturn getCARD_CAPABILITIES(IO80211SkywalkInterface *,apple80211_capability_data *) = 0;
    virtual IOReturn getPOWER(IO80211SkywalkInterface *,apple80211_power_data *) = 0;
    virtual IOReturn setPOWER(IO80211SkywalkInterface *,apple80211_power_data *) = 0;
    virtual IOReturn getCOUNTRY_CODE(IO80211SkywalkInterface *,apple80211_country_code_data *) = 0;
    virtual IOReturn setCOUNTRY_CODE(IO80211SkywalkInterface *,apple80211_country_code_data *) = 0;
    virtual IOReturn setGET_DEBUG_INFO(IO80211SkywalkInterface *,apple80211_debug_command *) = 0;
    virtual CCLogStream *getLogger() const = 0;
    virtual CommonFaultReporter *getFaultReporterFromDriver() = 0;
};
#ifdef YUDI_WIFI_INTERFACE
#include "wifi-interface.h"
#ifdef YUDI_WIFI_SKYWALK
#include "skywalk-family.h"
static bool failDescriptor;
#else
struct IOSkywalkPacketQueue {};
struct IOSkywalkPacketBufferPool {};
#endif
static bool ethernet, zeroBSD, refuseBind, refuseRemoval, rotateOnRead;
static bool registeredBSD, lastLink;
static IOService *resources;
static unsigned sent, received, bindCalls, unbindCalls;
static long sendCount, receiveCount;
static unsigned char incoming[YW_FRAME_BYTES];
IOService *IOService::getResourceService() { return resources; }
bool IOService::getProperty(const char *key) {
    assert(!strcmp(key, "XnuEthernet")); return ethernet;
}
extern "C" long linux64_net_send(const void *,unsigned long n) {
    assert(!ethernet && registeredBSD && n==64); ++sent; return sendCount;
}
extern "C" long linux64_net_recv(void *ptr,unsigned long n) {
#ifdef YUDI_WIFI_HANDOFF
    assert(!ethernet && n==YW_FRAME_BYTES); // en0 still owns RX without a BSD Wi-Fi client
#else
    assert(!ethernet && registeredBSD && n==YW_FRAME_BYTES);
#endif
    ++received; memcpy(ptr,incoming,n);
    if (rotateOnRead) radioFlags = YW_RADIO_ON;
    return receiveCount;
}
#endif
struct IO80211InfraProtocol : IOService {
#ifdef YUDI_WIFI_INTERFACE
#ifdef YUDI_WIFI_SKYWALK
    bool initBSDInfo(void *d, unsigned v, unsigned long len) {
        assert(d && v==1 && len==YW_REG_BYTES);
        if (failDescriptor) return false;
        memset(d,0,len);
        memcpy(d,&v,sizeof v); memcpy(static_cast<char *>(d)+4,&len,4);
        return true;
    }
#endif
    virtual IOSkywalkPacketQueue *getTxSubQueue(apple80211_wme_ac) = 0;
    virtual IOSkywalkPacketQueue *getRxCompQueue() = 0;
    virtual IOSkywalkPacketQueue *getTxCompQueue() = 0;
    virtual IOSkywalkPacketBufferPool *getTxPacketPool() = 0;
    virtual IOSkywalkPacketBufferPool *getRxPacketPool() = 0;
    virtual unsigned getNumTxQueues() = 0;
    void *bsdInterface() const { return registeredBSD && !zeroBSD ? resources : nullptr; }
    IOReturn bindBSD(void *d, IOSkywalkPacketQueue **q, unsigned n,
                     IOSkywalkPacketBufferPool *tx, IOSkywalkPacketBufferPool *rx) {
        ++bindCalls;
        assert(!registeredBSD && d && n==3 && getNumTxQueues()==1);
        assert(q[0]==getTxSubQueue(apple80211_wme_ac(0)) && q[1]==getTxCompQueue());
        assert(q[2]==getRxCompQueue() && tx==getTxPacketPool() && rx==getRxPacketPool());
        if (refuseBind) return kIOReturnError;
        registeredBSD=true; return kIOReturnSuccess;
    }
    IOReturn unbindBSD(unsigned options) {
        ++unbindCalls; assert(registeredBSD && !options && getNumTxQueues()==1);
        if (refuseRemoval) return kIOReturnBusy;
        registeredBSD=false; return kIOReturnSuccess;
    }
#endif
    bool init() { return fail!=initStation; }
    bool initRadio(IOService *,ether_addr *) { return fail!=noRadio; }
    void setInterfaceRole(unsigned n) { assert(n==1); }
    void setInterfaceId(unsigned n) { assert(n==1); }
    bool start(IOService *p) override {
        assert(p==parent && bindings==1 && sources==1);
        if (fail==startStation) return false;
        ++stations; return true;
    }
    void stop(IOService *) override { assert(!sources); --stations; }
    virtual IOReturn getCHANNEL(apple80211_channel_data *) = 0;
    virtual IOReturn getHW_ADDR(apple80211_hw_mac_address *) = 0;
    virtual IOReturn setWCL_SCAN_REQ(apple80211ScanRequest *) = 0;
    virtual IOReturn setWCL_ASSOCIATE(apple80211AssocCandidates *) = 0;
#ifdef YUDI_WIFI_SKYWALK
    virtual IOReturn setWCL_LEAVE_NETWORK(apple80211_leave_network *) = 0;
    virtual IOReturn setWCL_JOIN_ABORT(apple80211_wcl_abort_join *) = 0;
#endif
    virtual IOReturn setWCL_SCAN_ABORT(void *) = 0;
    void postMessage(unsigned event,void *data,unsigned long size,bool synchronous) {
        assert(stations==1 && registered && synchronous);
        events.push_back(event);
#ifdef YUDI_WIFI_INTERFACE
        if (event==YW_LINK_STATUS) {
            assert(size==16 && static_cast<unsigned char *>(data)[0]==2);
            lastLink = static_cast<unsigned char *>(data)[6];
        }
#endif
        if (event==YW_RESULT) {
            assert(size==YW_BEACON_BYTES+3);
        } else if (event==YW_DONE_EVENT) {
            assert(size==sizeof(IOReturn));
            memcpy(&doneStatus,data,size);
        }
        // IOWorkLoop gates are recursive. A callback must not begin a second ticket.
        assert(setWCL_SCAN_REQ(nullptr)==(inactive ? kIOReturnNotReady : kIOReturnBusy));
    }
};

#include "controller-probe.cpp"
#include "station-probe.cpp"

static yw_slot host;
static yw_station publishedStation={{73,4},{2,0,0,0,0,7},{0,0}};
static unsigned statusReads, rotateAt;
static yw_snapshot snapshot;
extern "C" unsigned yudi_wifi_station(yw_station *station,yw_radio *state) {
    *state={}; *station={};
    if (++statusReads==rotateAt) ++publishedStation.generation.serial;
    if (radioStatus!=YW_READY) return radioStatus;
    if (!yw_station_valid(&publishedStation) || !(radioFlags&YW_RADIO_ON)) return YW_STALE;
    state->flags=radioFlags;
    *station=publishedStation;
    return YW_READY;
}
extern "C" unsigned yudi_wifi_query(yw_query *q,unsigned operation,unsigned index) {
    q->operation=operation; q->index=index;
    if (operation==YW_END) {
        ++endCalls;
        if (busyEnds) { --busyEnds; return YW_BUSY; }
    }
    yw_query_slot(&host,q);
    return q->status;
}

static void publish(unsigned count) {
    snapshot={}; snapshot.key=host.key; snapshot.count=count; snapshot.status=YW_READY;
    for (unsigned i=0;i<count;++i) {
        auto &b=snapshot.records[i];
        b.mhz=2412; b.dbm=-41; b.addr[0]=2; b.addr[5]=uint8_t(i);
        b.name_len=1; b.name[0]='y'; b.ie_len=3; b.ie[1]=1; b.ie[2]='y';
    }
    host.bank=&snapshot;
}
static void clean() {
    assert(objects==2 && !allocations && !sources && !timer && loop.refs==1);
    assert(!attached && !bindings && !controllers && !stations);
}
static void completed(unsigned result) {
    assert(!events.empty() && events.back()==YW_DONE_EVENT && doneStatus==result);
    for (size_t i=0;i+1<events.size();i++) assert(events[i]==YW_RESULT);
    events.clear();
    if (timer) assert(!timer->delay);
}
#ifdef YUDI_WIFI_INTERFACE
#ifdef YUDI_WIFI_HANDOFF
#include "fox_wifi_handoff.inc"
#endif
#include "fox_wifi_interface.inc"
#ifdef YUDI_WIFI_SKYWALK
#include "fox_wifi_skywalk.inc"
#include "fox_wifi_workloop.inc"
#endif
#endif
int main() {
    IOService provider;
    host.key.boot=publishedStation.generation.boot;
    publishedStation.addr[0]=1;
    assert(!yudi_wifi_start_radio(&provider));
    publishedStation.addr[0]=2;
    assert(!yudi_wifi_start_radio(nullptr));
    for (Fail point:{initController,attachController,startController,noLoop,initStation,noRadio,
                     heap,createTimer,addSource,attachStation,connectStation,startStation}) {
        fail=point; assert(!yudi_wifi_start_radio(&provider)); clean();
    }
    fail=ok; radioStatus=YW_STALE; assert(!yudi_wifi_start_radio(&provider));
    radioStatus=YW_READY; radioFlags=0; assert(!yudi_wifi_start_radio(&provider)); clean();
    assert(!published); radioFlags=YW_RADIO_ON;
    rotateAt=statusReads+3; // station changed during initialization
    assert(!yudi_wifi_start_radio(&provider) && !published);
    clean();
    auto *controller=yudi_wifi_start_radio(&provider);
    assert(controller && published==2);
    auto *sta=static_cast<YudiStationProbe *>(controller->child);
    apple80211_hw_mac_address got{};
    assert(sta->getHW_ADDR(&got)==0 && !memcmp(got.bytes+4,publishedStation.addr,6));
    IOEthernetAddress hw{};
    assert(!controller->getHardwareAddress(&hw) && !memcmp(&hw,publishedStation.addr,6));
    apple80211ScanRequest request{};
    request.bytes[64]=2;
    assert(sta->setWCL_SCAN_REQ(&request)==kIOReturnUnsupported && !host.active);
    request.bytes[64]=1;
    radioStatus=YW_BUSY;
    assert(sta->setWCL_SCAN_REQ(&request)==kIOReturnBusy && !host.active);
    radioStatus=YW_STALE;
    assert(sta->setWCL_SCAN_REQ(&request)==kIOReturnNotReady && !host.active);
    radioStatus=YW_READY;
    auto scan=[&]{ assert(!sta->setWCL_SCAN_REQ(&request)); };
    scan();
    assert(sta->setWCL_SCAN_REQ(&request)==kIOReturnBusy);
    fire(40); assert(events.empty());
    publish(9); fire(40); assert(events.size()==8);
    busyEnds=1; fire(1); assert(events.size()==9 && host.active);
    fire(5); completed(kIOReturnSuccess);
    scan(); publish(0); fire(40); assert(events.size()==1); completed(kIOReturnSuccess);
    scan(); assert(!sta->setWCL_SCAN_ABORT(nullptr)); completed(kIOReturnAborted);
    assert(sta->setWCL_SCAN_ABORT(nullptr)==kIOReturnNotReady);
    scan(); now+=21000; fire(40); completed(kIOReturnTimeout);
    fail=armTimer; assert(sta->setWCL_SCAN_REQ(&request)==kIOReturnError);
    assert(!host.active && events.empty()); fail=ok;
    scan(); publish(0); busyEnds=6; endCalls=0; fire(40);
    for (int i=0;i<4;i++) fire(5);
    completed(kIOReturnError); assert(host.active && endCalls==5 && logged==1);
    assert(sta->setWCL_SCAN_REQ(&request)==kIOReturnBusy && host.active);
    scan(); busyEnds=1;
    fail=terminateRefused; assert(!yudi_wifi_terminate_radio(controller) && controller);
    fail=ok; assert(yudi_wifi_terminate_radio(controller) && !controller);
    completed(kIOReturnAborted);
    assert(!host.active && yudi_wifi_terminate_radio(controller));
    clean();
    controller=yudi_wifi_start_radio(&provider);
    assert(controller);
    sta=static_cast<YudiStationProbe *>(controller->child);
    scan(); busyEnds=1;
    fail=shutdownGate;
    assert(yudi_wifi_terminate_radio(controller));
    assert(events.empty() && !host.active && logged==2);
    clean();
    fail=ok;
    controller=yudi_wifi_start_radio(&provider);
    assert(controller);
    sta=static_cast<YudiStationProbe *>(controller->child);
    scan(); publish(3);
    ++publishedStation.generation.serial;
    fire(40); assert(events.size()==1); completed(kIOReturnNotReady);
    assert(!host.active && sta->setWCL_SCAN_REQ(&request)==kIOReturnNotReady);
    unsigned char blank[12]={};
    assert(sta->getHW_ADDR(&got)==kIOReturnNotReady && !memcmp(got.bytes,blank,sizeof blank));
    assert(controller->getHardwareAddress(&hw)==kIOReturnNotReady && !memcmp(&hw,blank,sizeof hw));
    assert(yudi_wifi_terminate_radio(controller)); clean();
    controller=yudi_wifi_start_radio(&provider); assert(controller);
    sta=static_cast<YudiStationProbe *>(controller->child);
    scan(); publish(1); busyEnds=1; fire(40);
    ++publishedStation.addr[5]; // after results, before YW_END
    fire(5); completed(kIOReturnNotReady);
    assert(yudi_wifi_terminate_radio(controller)); clean();
#ifdef YUDI_WIFI_INTERFACE
    replay_interface(provider);
    clean();
#ifdef YUDI_WIFI_SKYWALK
    replay_skywalk(provider);
    clean();
    replay_workloop(provider);
    clean();
#endif
#endif
    std::puts("WIFI-3 PASS: station address, boot epoch, no cached registration across generation");
    std::puts("WIFI-2 PASS: activation gates, 12 rollbacks, publish, scan 9+0, timeout, abort, bounded END, teardown");
}
