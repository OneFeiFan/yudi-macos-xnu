// SPDX-License-Identifier: MIT
// Simulate only IOResources delivery and backend replies. The controller,
// queue lifecycle, station scan and JOIN gate use the staged implementation.
static void replay_resume(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    YwMatchWatch watch{};
    IOService owner;
    auto step=[&]{
        assert(watch.next>=now);
        now=watch.next;
        watch.poll(&owner);
    };
    auto start=[&]() -> YudiWifiAbi * {
        assert(!provider.child);
        auto *c=new YudiWifiAbi;
        assert(c->init(nullptr) && c->attach(resources));
        if (c->start(resources)) return c;
        c->detach(resources); c->release();
        return nullptr;
    };
    auto wired=[&]{ assert(wiredPoll() && !lane.reclaim()); lane.endPoll(); };
    // Prior one-shot matching can consume the only opportunity before
    // the first REC station sample is visible.
    radioStatus=YW_STALE;
    assert(!start() && !published && !provider.child);
    step(); assert(!offers && !gateOwner); wired();
    radioStatus=YW_BUSY; step(); assert(!offers); wired();
    radioStatus=YW_READY; radioFlags=0; step(); assert(!offers);
    radioFlags=YW_RADIO_ON; step(); assert(offers==1 && gateOwner==&owner);
    auto reads=statusReads;
    watch.poll(&owner); assert(statusReads==reads);
    // Issued, then BUSY during start. The next valid opportunity retries.
    radioStatus=YW_BUSY; assert(!start());
    radioStatus=YW_READY; step(); assert(offers==2);
    auto *c=start();
    assert(c && c->child && registeredBSD && !host.active);
    step(); assert(offers==2 && !host.active && !lastLink); wired();
    auto scan=[&]{
        auto *s=static_cast<YudiStationProbe *>(c->child);
        apple80211ScanRequest req{}; req.bytes[64]=1;
        assert(!s->setWCL_SCAN_REQ(&req));
        publish(1); fire(40);
        assert(events.back()==YW_DONE_EVENT && !doneStatus); events.clear();
    };
    scan();
    auto *s=static_cast<YudiStationProbe *>(c->child);
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    // No REC grant is available. No synthetic association and no data lease.
    assert(!s->setWCL_ASSOCIATE(&ap) && host.active==YW_JOIN);
    yw_receipt denied{host.key,YW_ERROR,0};
    assert(yw_complete(&host,&denied)); fire(40);
    assert(!lastLink && !host.active && !sent); wired(); events.clear();

    // Sleep alone, contention, or an older previous identity may not
    // terminate a current station without two valid equal observations.
    radioStatus=YW_STALE; step();
    radioStatus=YW_BUSY; step();
    assert(provider.child==c && !c->isInactive());
    radioStatus=YW_READY; step(); assert(offers==2);
    ++publishedStation.generation.serial;
    step(); assert(!c->isInactive());
    apple80211ScanRequest req{}; req.bytes[64]=1;
    assert(s->setWCL_SCAN_REQ(&req)==kIOReturnNotReady && !host.active);
    radioStatus=YW_BUSY; step();
    radioStatus=YW_READY; step(); assert(!c->isInactive());
    fail=terminateRefused; step();
    assert(!c->isInactive() && provider.child==c && offers==2);
    fail=ok; step(); assert(c->isInactive() && !provider.child && !registeredBSD);
    c->release(); wired();
    step(); assert(offers==3 && !host.active);
    c=start(); assert(c && c->child && registeredBSD && !host.active);
    step(); scan(); wired();
    // An in-flight scan is retired, never replayed against a new station.
    s=static_cast<YudiStationProbe *>(c->child);
    assert(!s->setWCL_SCAN_REQ(&req) && host.active);
    ++publishedStation.generation.serial; ++publishedStation.addr[5];
    step(); step();
    assert(c->isInactive() && !host.active && !provider.child); c->release();
    wired();

    // Bounded re-probes when no client accepts this generation. The next
    // valid identity opens its own retry budget.
    for (unsigned i=0;i<8;++i) step();
    assert(offers==7 && !host.active && !sent);
    ++publishedStation.generation.serial; step(); assert(offers==8);
    IOService foreign;
    assert(foreign.attach(&provider)); step(); step();
    assert(!foreign.isInactive() && offers==8);
    foreign.detach(&provider);
    auto *manual=yudi_wifi_start_radio(&provider);
    assert(manual);
    ++publishedStation.generation.serial; step(); step();
    assert(!manual->isInactive() && offers==8);
    assert(yudi_wifi_terminate_radio(manual));
    // Now take a simulated approved data path and lose R2 while leased.
    // The replacement must not replay the target, accept the old ticket
    // or own xnu0 before link-up and a new explicit selection.
    step(); assert(offers==9 && !host.active);
    c=start(); assert(c && registeredBSD);
    step(); scan();
    s=static_cast<YudiStationProbe *>(c->child);
    assert(!s->setWCL_ASSOCIATE(&ap) && host.active==YW_JOIN);
    radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC;
    yw_receipt approved{host.key,YW_READY,0};
    assert(yw_complete(&host,&approved)); fire(40);
    bool up=true;
    assert(lane.beginCarrier(up) && !up);
    lane.endCarrier(false,true);
    assert(wakeMock && wakeMock->delay==10);
    now+=10; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    assert(lastLink && !wiredPoll() && !wiredTx());
    ++publishedStation.generation.serial;
    step(); step(); assert(c->isInactive() && !registeredBSD); c->release();
    wiredDrain(); assert(lane.beginCarrier(up) && up);
    lane.endCarrier(true,true); wired();
    step(); assert(offers==10 && !host.active);
    c=start(); step();
    assert(c && registeredBSD && !host.active && !sent && !yw_complete(&host,&approved));
    wired(); assert(yudi_wifi_terminate_radio(c));
    gateOwner=&foreign; watch.close(&owner); assert(gateOwner==&foreign);
    step(); assert(offers==10 && gateOwner==&foreign);
    gateOwner=&owner; owner.inactive=true; watch.close(&owner);
    step(); assert(!gateOwner && offers==10 && !host.active);
    lane.close();
    std::puts("WIFI-13 PASS: early miss, retry, WCL scan, denied join, stale epoch, "
              "inflight cancel, refusal, ownership, stale live lease, bounded retries, worker stop");
}
