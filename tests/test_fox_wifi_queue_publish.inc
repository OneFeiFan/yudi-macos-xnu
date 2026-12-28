// SPDX-License-Identifier: MIT
#include "candidate.h"
static void replay_desktop(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    now=100; radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
    supported=true; reported=publishedStation;
    YudiWifiAbi *c=nullptr;
    auto start=[&] {
        assert(!c && !provider.child && !host.active && !registeredBSD);
        c=new YudiWifiAbi;
        assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
        assert(c->child && timer);
        return static_cast<YudiStationProbe *>(c->child);
    };
    auto wired=[&] {
        assert(!host.active && !yd_live(pending) && !received && !lastLink);
        assert(wiredPoll() && !lane.reclaim());
        lane.endPoll();
    };
    auto stop=[&] {
        wired();
        assert(yudi_wifi_terminate_radio(c) && !registeredBSD && !timer && !wakeMock);
        assert(activeQueues.empty());
    };
    refuseBind=true;
    auto *s=start();
    refuseBind=false;
    bool ready=false;
    assert(c->matchesRadio(publishedStation,ready) && ready && s);
    assert(bindCalls==1 && !registeredBSD && activeQueues.empty());
#ifdef YW_PRIOR
    assert(!timer->delay && !wakeMock);
    now+=10000;
    YwMatchWatch watch{};
    IOService ethernet;
    watch.poll(&ethernet);
    assert(!offers && bindCalls==1 && !registeredBSD && !timer->delay && !wakeMock);
    stop();
    std::puts("Desktop Wi-Fi PASS: prior fault reproduced, controller matched but no BSD, no retries");
#else
    // Leave the first attempt pending over the existing WCL timer. A scan
    // submitted before the retry takes priority and must finish normally.
    assert(timer->delay==250);
    apple80211ScanRequest req{}; req.bytes[64]=1;
    assert(!s->setWCL_SCAN_REQ(&req)); publish(1); fire(40);
    assert((events==std::vector<unsigned>{YW_RESULT,YW_DONE_EVENT}) && !doneStatus);
    events.clear();
    radioStatus=YW_BUSY; fire(250);
    assert(bindCalls==1 && !registeredBSD && activeQueues.empty());
    radioStatus=YW_READY; fire(500);
    assert(bindCalls==2 && registeredBSD && activeQueues.size()==3);
    fire(250);
    assert(bindCalls==2 && registeredBSD);
    stop();

    // Pending register is never retried with live queues. Registration
    // expiry first drains the old attachment, then uses a fresh set.
    zeroBSD=true; start();
    assert(registeredBSD && activeQueues.size()==3 && wakeMock && wakeMock->delay==20);
    unsigned prior=bindCalls;
    sleepTicks+=2000;
    wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    assert(!registeredBSD && activeQueues.empty() && prior==bindCalls);
    zeroBSD=false; fire(250);
    assert(registeredBSD && bindCalls==prior+1 && activeQueues.size()==3);
    stop();

    refuseBind=true; start();
    prior=bindCalls;
    for (unsigned delay:{250u,500u,1000u,2000u}) fire(delay);
    assert(!timer->delay && !registeredBSD && bindCalls==prior+4);
    stop();

    start(); prior=bindCalls; ++publishedStation.generation.serial; fire(250);
    assert(!timer->delay && !registeredBSD && prior==bindCalls);
    --publishedStation.generation.serial; stop();

    start(); prior=bindCalls; sleepTicks+=8001; fire(250);
    assert(!timer->delay && !registeredBSD && prior==bindCalls);
    stop();

    s=start(); prior=bindCalls;
    assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnUnsupported);
    refuseBind=false;
    if (timer->delay) fire(250);
    assert(!registeredBSD && prior==bindCalls); stop();

    refuseBind=true; start(); refuseBind=false;
    assert(timer->delay==250); stop();
    std::puts("Desktop Wi-Fi PASS: initial recovery, WCL overlap, BUSY, late BSD expiry,"
              " bounded failure, generation, sleep, leave, pending teardown, Ethernet untouched");
#endif
    lane.close();
}
