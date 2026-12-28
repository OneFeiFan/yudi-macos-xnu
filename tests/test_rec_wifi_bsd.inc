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
        assert(!provider.child && !host.active && !registeredBSD);
        c=new YudiWifiAbi;
        assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
        assert(c->child && timer && registeredBSD && activeQueues.size()==3);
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
    auto tick=[](unsigned ms) {
        assert(wakeMock && wakeMock->delay);
        sleepTicks+=ms;
        wakeMock->delay=0;
        wakeMock->fn(wakeMock->target,wakeMock);
    };
    zeroBSD=true;
    auto *s=start();
    assert(s && wakeMock->delay==20);
    // REC 1874: four binds before configd's first naming event at +14.7 s.
#ifdef YW_PRIOR
    for (unsigned wait:{250u,500u,1000u,0u}) {
        tick(2001);
        assert(!registeredBSD && activeQueues.empty());
        if (wait) fire(wait);
    }
    assert(!timer->delay && bindCalls==4 && unbindCalls==4);
    zeroBSD=false;
    sleepTicks+=4900;
    assert(!registeredBSD && !timer->delay);
    stop();
    std::puts("Desktop Wi-Fi PASS: reproduced early retirement, 4 binds lost before naming");
#else
    tick(2001);
    assert(registeredBSD && wakeMock->delay==250 && bindCalls==1 && !unbindCalls);
    wired();
    // A real WCL scan must not replace the attach timer or borrow en0.
    apple80211ScanRequest req{}; req.bytes[64]=1;
    assert(!s->setWCL_SCAN_REQ(&req)); publish(1); fire(40);
    assert((events==std::vector<unsigned>{YW_RESULT,YW_DONE_EVENT}) && !doneStatus);
    events.clear();
    unsigned tries=0;
    while (tries<50) { tick(250); ++tries; }
    assert(registeredBSD && bindCalls==1 && !unbindCalls && wakeMock->delay==250);
    zeroBSD=false; tick(250);
    assert(registeredBSD && !wakeMock->delay && timer->delay==250 && !unbindCalls);
    fire(250);
    assert(registeredBSD && bindCalls==1 && activeQueues.size()==3);
    stop();

    zeroBSD=true; start(); tick(44999);
    assert(registeredBSD && wakeMock->delay==250);
    tick(1);
    assert(!registeredBSD && !timer->delay && activeQueues.empty());
    stop();

    start(); ++publishedStation.generation.serial; tick(2500);
    assert(!registeredBSD && activeQueues.empty());
    --publishedStation.generation.serial; stop();

    start(); radioFlags=0; tick(1000);
    assert(!registeredBSD && activeQueues.empty());
    radioFlags=YW_RADIO_ON; stop();

    start(); tick(3500); stop();
    zeroBSD=false; start(); assert(timer->delay==250); stop();
    std::puts("Desktop Wi-Fi PASS: one bind across 14.7s, WCL overlap, en0 untouched,"
              " bounded wait, identity loss, radio off, stop and immediate attach");
#endif
    lane.close();
}
