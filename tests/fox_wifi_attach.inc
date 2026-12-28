// SPDX-License-Identifier: MIT
// Model separate accepted, attached and enabled states. Use the exact
// delayed registration, WCL and FIFO code compiled by the KC experiment.
static void replay_attachment(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC;
    sent=received=0; sendCount=64; receiveCount=0; events.clear();
    zeroBSD=true;
    auto *controller=new YudiWifiAbi;
    assert(controller->init(nullptr) && controller->attach(resources) && controller->start(resources));
    auto *s=static_cast<YudiStationProbe *>(controller->child);
    assert(registeredBSD && activeQueues.size()==3 && !timer->delay && !unbindCalls);
    auto wired=[&]{ assert(wiredPoll() && !lane.reclaim()); lane.endPoll(); };
    auto wake=[&](unsigned ms){
        assert(wakeMock && wakeMock->delay==ms);
        now+=ms; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    };
    yw_transfer current{};
    auto ask=[&](yw_io op){ current.op=op; return yudi_wifi_transfer(controller,&current); };
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    auto choose=[&]{ return s->setWCL_ASSOCIATE(&ap); };
    auto pending=[&]{
        assert(registeredBSD && wakeMock && wakeMock->delay==20 && activeQueues.size()==3);
        assert(ask(yw_io::current)==kIOReturnBusy && choose()==kIOReturnBusy);
        assert(!host.active); wired();
    };
    auto gone=[&]{
        assert(!registeredBSD && !host.active && !wakeMock->delay && !timer->delay);
        assert(activeQueues.empty() && !s->getNumTxQueues()); wired();
    };
    auto scan=[&]{
        apple80211ScanRequest req{}; req.bytes[64]=1;
        assert(!s->setWCL_SCAN_REQ(&req));
        publish(1);
    };
    pending(); wake(20); pending();
    scan(); assert(timer->delay==40);
    zeroBSD=false; stackOn=false;
    wake(20); assert(timer->delay==40 && !wakeMock->delay);
    fire(40); assert(timer->delay==250 && events.back()==YW_DONE_EVENT); events.clear();
    assert(!ask(yw_io::current) && current.serial && !current.lease);
    auto oldTicket=current;
    assert(ask(yw_io::borrow)==kIOReturnNotReady && !current.lease);
    assert(choose()==kIOReturnNotReady && !host.active && !received); wired();
    stackOn=true; fire(250); wired(); assert(!received);
    assert(!choose() && host.active==YW_JOIN && !received);
    yw_receipt reply{host.key,YW_READY,0};
    assert(yw_complete(&host,&reply)); fire(40);
    assert(lastLink && !wiredPoll() && wakeMock->delay==1); events.clear();
    stackOn=false; wake(1); assert(!lastLink); events.clear(); wiredDrain(); gone();
    stackOn=true;
    unsigned boundary=received;
    auto *old=wakeMock;
    old->retain(); // A callback from a previously cancelled event source.
    zeroBSD=true;
    assert(choose()==kIOReturnBusy && wakeMock!=old);
    zeroBSD=false; old->fn(old->target,old); old->release(); pending();
    // Expiry wins even if an ifnet materializes during sleep.
    sleepTicks+=2000; wake(20); gone();
    phantomBSD=true; // fail closed when an old ifnet remains visible before registration
    assert(choose()==kIOReturnNotReady && !registeredBSD && activeQueues.empty());
    phantomBSD=false;
    zeroBSD=true; assert(choose()==kIOReturnBusy);
    pending(); zeroBSD=false; radioStatus=YW_BUSY;
    wake(20); pending();
    zeroBSD=true; radioStatus=YW_READY; wake(20); gone(); // vanished after prior sighting
    assert(choose()==kIOReturnBusy); ++publishedStation.generation.serial;
    wake(20); gone(); --publishedStation.generation.serial;
    assert(choose()==kIOReturnBusy); pending(); zeroBSD=false; wake(20);
    assert(!ask(yw_io::current) && current.serial!=oldTicket.serial);
    oldTicket.op=yw_io::borrow;
    assert(yudi_wifi_transfer(controller,&oldTicket)==kIOReturnNotReady);
    assert(!current.lease && received==boundary); wired();
    zeroBSD=true; fire(250); gone();
    // A refused deregistration retains the queue owner. Poll without
    // admitting a second attachment or another network reader.
    assert(choose()==kIOReturnBusy); pending(); refuseRemoval=true;
    assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnUnsupported);
    assert(registeredBSD && activeQueues.size()==3 && choose()==kIOReturnBusy);
    wake(5); refuseRemoval=false; wake(10); gone();
    fail=createTimer; refuseRemoval=true;
    assert(choose()==kIOReturnNotReady && registeredBSD && !wakeMock);
    assert(choose()==kIOReturnBusy && activeQueues.size()==3);
    fail=ok; refuseRemoval=false;
    assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnUnsupported);
    assert(!registeredBSD && !wakeMock && activeQueues.empty());
    wired();
    fail=armTimer;
    assert(choose()==kIOReturnNotReady); fail=ok; gone();
    assert(choose()==kIOReturnBusy); pending();
    auto *late=wakeMock; late->retain(); s->retain();
    assert(yudi_wifi_terminate_radio(controller) && !registeredBSD && !wakeMock && activeQueues.empty());
    late->fn(late->target,late); late->release(); s->release();
    assert(!host.active && received==boundary);
    wired(); lane.close(); zeroBSD=false;
    std::puts("WIFI-9 PASS: late attach, scan overlap, disabled gating, lease loss, sleep timeout, stale timer/ticket, recovery, teardown");
}
