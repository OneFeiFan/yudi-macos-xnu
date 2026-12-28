// SPDX-License-Identifier: MIT
// Run the same owner used by the patched XnuEthernet object. Replace only
// IOKit lock/time primitives, resource lookup, and the raw Linux64 endpoints.
#include <mutex>
#include <thread>
using IOLock = std::mutex;
static void IOLockLock(IOLock *m) { m->lock(); }
static void IOLockUnlock(IOLock *m) { m->unlock(); }
static bool IOLockTryLock(IOLock *m) { return m->try_lock(); }
#ifdef YUDI_WIFI_SKYWALK
static UInt64 sleepTicks;
static UInt64 mach_continuous_time() { return now+sleepTicks; }
#else
static UInt64 mach_continuous_time() { return now; }
#endif
static void clock_interval_to_absolutetime_interval(unsigned sec,unsigned scale,UInt64 *p)
{
    *p=sec*scale;
}
#include "../source/xnulinux/xnu-patches/include/linux64_abi.h"
static unsigned long linux64_hook=1;
static bool ignoreReply;
static void linux64_call(enum linux64_call operation, void *ptr)
{
    auto &q = *static_cast<linux64_buf_req *>(ptr);
    assert(operation == LINUX64_CALL_NET_RECV && q.result == -1);
    if (!ignoreReply) q.result = linux64_net_recv(q.buf,q.len);
}
#include "net-handoff.inc"
static IOLock routeLock;
static YwNetRoute lane;
static unsigned char enFrame[YW_FRAME_BYTES];
static bool exposed;
OSObject *yw_copy_route()
{
    if (!exposed) return nullptr;
    resources->retain();
    return resources;
}
IOReturn yw_wifi_route(OSObject *obj,yw_route op,UInt64 &key,unsigned char *p,unsigned *n)
{
    assert(obj==resources);
    return lane.request(op,key,p,n);
}
static long wiredTx()
{
    std::lock_guard<IOLock> guard(routeLock);
    return lane.ethernetSend(enFrame,64);
}
static bool wiredPoll()
{
    bool stopped=true;
    bool ready=lane.beginPoll(stopped);
    assert(!stopped);
    return ready;
}
static void wiredDrain()
{
    assert(wiredPoll());
    assert(lane.reclaim());
    lane.endPoll();
}
static void handoff(YudiWifiAbi *c, yw_transfer &r)
{
    lane.init(&routeLock,enFrame);
    auto op=[&](yw_io kind) { r.op=kind; return yudi_wifi_transfer(c,&r); };
    assert(op(yw_io::borrow)==kIOReturnNotReady);
    exposed=true;
    // An in-progress en0 receive retains priority through inputPacket.
    assert(wiredPoll());
    assert(op(yw_io::borrow)==kIOReturnBusy && !r.lease);
    lane.endPoll();
    routeLock.lock();
    std::thread busy([&]{ assert(op(yw_io::borrow)==kIOReturnBusy && !r.lease); });
    busy.join();
    routeLock.unlock();

    linux64_hook=0;
    assert(op(yw_io::borrow)==kIOReturnError && !r.lease && !received);
    linux64_hook=1; ignoreReply=true;
    assert(op(yw_io::borrow)==kIOReturnError && !r.lease && !received);
    ignoreReply=false; receiveCount=-1;
    assert(op(yw_io::borrow)==kIOReturnError && !r.lease && received==1);
    received=0;
    // Old packet arrives between an idle poll and an ownership request.
    incoming[0]=0x42; receiveCount=64;
    assert(op(yw_io::borrow)==kIOReturnBusy && !r.lease);
    assert(op(yw_io::borrow)==kIOReturnBusy && received==1);
    assert(wiredPoll() && !lane.reclaim() && lane.ethernetRead()==64);
    assert(received==1 && enFrame[0]==0x42);
    lane.endPoll();
    incoming[0]=0; receiveCount=0;
    assert(!op(yw_io::borrow) && r.lease && resources->refs==2);
    auto old=r;
    sendCount=64;
    assert(!wiredTx() && !wiredPoll() && !sent);
    now+=700;
    assert(!op(yw_io::renew));
    now+=700;
    assert(!wiredPoll());
    now+=300; // no more callbacks, expiry independent of guest timer
    wiredDrain();
    assert(wiredTx()==64);
    r.count=64;
    assert(op(yw_io::transmit)==kIOReturnNotReady);
    assert(!op(yw_io::giveBack) && !r.lease && resources->refs==1);

    // A second borrower must not accept a callback from its predecessor.
    assert(!op(yw_io::borrow) && r.lease!=old.lease);
    old.op=yw_io::giveBack;
    assert(yudi_wifi_transfer(c,&old)==kIOReturnNotReady && !wiredPoll());
    routeLock.lock();
    std::thread blocked([&]{ assert(op(yw_io::giveBack)==kIOReturnBusy && r.lease); });
    blocked.join();
    routeLock.unlock();
    assert(!op(yw_io::giveBack));
    receiveCount=-1; wiredDrain(); assert(!wiredTx());
    receiveCount=64;
    unsigned before=received;
    wiredDrain();
    assert(received-before==16 && !wiredTx());
    for (unsigned i=1;i<64;++i) wiredDrain();
    assert(received-before==1024 && wiredTx()==64);
    receiveCount=0;
    assert(!op(yw_io::borrow));
    sent=0;
}
