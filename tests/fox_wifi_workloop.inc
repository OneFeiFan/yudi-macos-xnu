// SPDX-License-Identifier: MIT
// Drive actual WCL handlers with model REC receipts and two IOKit event sources.
static void replay_workloop(IOService &provider)
{
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    sent=received=0; sendCount=64; receiveCount=0;
    radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC; events.clear();
    auto *c=new YudiWifiAbi;
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
    auto *s=static_cast<YudiStationProbe *>(c->child);
    assert(registeredBSD && !wakeMock && timer->delay==250);
    auto wired=[&]{ assert(wiredPoll() && !lane.reclaim()); lane.endPoll(); };
    auto wake=[&](unsigned ms){
        assert(wakeMock && wakeMock->delay==ms);
        now+=ms; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    };
    auto scan=[&]{
        assert(events.empty());
        apple80211ScanRequest req{}; req.bytes[64]=1;
        assert(!s->setWCL_SCAN_REQ(&req)); publish(1); fire(40);
        assert((events==std::vector<unsigned>{YW_RESULT,YW_DONE_EVENT}) && !doneStatus);
        events.clear();
    };
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    auto request=[&]{
        scan(); wired();
        assert(!s->setWCL_ASSOCIATE(&ap) && host.active==YW_JOIN);
        assert(wakeMock && !wakeMock->delay);
        assert(host.target.name[0]=='y' && host.target.len==1 && host.target.addr[0]==2);
    };
    auto result=[&](bool success){
        if (success)
            assert((events==std::vector<unsigned>{YW_ASSOC_DONE,YW_LINK_STATUS,YW_CONNECTED}) && lastLink);
        else
            assert((events==std::vector<unsigned>{YW_ASSOC_DONE,YW_CONNECTED}) && !lastLink);
        events.clear();
    };
    auto linkDown=[&]{
        assert((events==std::vector<unsigned>{YW_LINK_STATUS}) && !lastLink);
        events.clear();
    };
    auto receipt=[&](unsigned status){
        yw_receipt r{host.key,status,0}; assert(yw_complete(&host,&r)); fire(40);
    };
    auto connect=[&]{
        request(); receipt(YW_READY); result(true);
        assert(!wiredPoll() && wakeMock->delay==1);
    };
    // Existing association and passive scans do not grant a lease.
    fire(250); wired(); scan(); wired();
    b[68]=1; assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnUnsupported); b[68]=0;
    assert(!received && !wakeMock);
    request(); auto stale=host.key;
    assert(!s->setWCL_JOIN_ABORT(nullptr)); result(false); wired();
    yw_receipt late{stale,YW_READY,0}; assert(!yw_complete(&host,&late));
    request(); assert(!yw_complete(&host,&late));
    receipt(YW_ERROR); result(false); wired(); assert(!received);
    request(); sleepTicks+=33000; // mach uptime was frozen, REC receipt is now stale
    receipt(YW_READY); result(false); wired(); assert(!received);
    request(); radioFlags=YW_RADIO_ON;
    receipt(YW_READY); result(false); wired(); assert(!received && !registeredBSD);
    radioFlags|=YW_RADIO_ASSOC;
    // An in-flight original poll owns the FIFO. Delay success until it ends.
    request(); assert(wiredPoll()); receipt(YW_READY);
    assert(events.empty() && wakeMock->delay==10 && !received);
    assert(!s->setWCL_JOIN_ABORT(nullptr)); result(false); lane.endPoll(); wired();
    assert(!registeredBSD && !wakeMock->delay);
    request();
    // The pinned REC target can briefly drop the old link before joining.
    radioFlags=YW_RADIO_ON; fire(40);
    assert(events.empty() && !received);
    radioFlags|=YW_RADIO_ASSOC;
    assert(wiredPoll()); receipt(YW_READY);
    assert(events.empty()); lane.endPoll(); wake(10); result(true);
    assert(!wiredPoll() && received==1);
    // Poll bursts are bounded. Empty polling backs off without resetting
    // the independent 250 ms lease deadline or competing for scan ticks.
    unsigned baseline=rxDone;
    memcpy(incoming,publishedStation.addr,6); receiveCount=64;
    wake(1); assert(rxDone==baseline+8);
    receiveCount=0; wake(1); assert(wakeMock->delay==10);
    scan(); assert(!wiredPoll());
    for (unsigned n=0;n<125;++n) wake(10);
    assert(!wiredPoll() && rxDone==baseline+8);
    // A full TX completion queue requires another workloop turn and no
    // duplicate network send. Disassociation is local, not a fake REC ACK.
    ModelPacket packet(s->getTxPacketPool()); packet.len=64;
    memcpy(packet.bytes+6,publishedStation.addr,6); IOSkywalkPacket *pkts[]={&packet};
    blockTx=true;
    assert(callback(target,submission,pkts,1,target)==1 && sent==1);
    assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnUnsupported);
    linkDown(); assert(registeredBSD && wakeMock->delay==5);
    wiredDrain(); wired();
    blockTx=false; refuseRemoval=true; wake(5);
    assert(registeredBSD && wakeMock->delay==10 && sent==1);
    refuseRemoval=false; wake(10);
    assert(!registeredBSD && activeQueues.empty() && !wakeMock->delay);
    // A long suspended interval must expire even without a timer callback.
    connect(); sleepTicks+=1300; wiredDrain(); wake(1); linkDown(); wired();
    assert(!registeredBSD && !wakeMock->delay);
    // The REC process can vanish while a packet is being copied.
    connect(); receiveCount=64; rotateOnRead=true;
    wake(1); linkDown(); assert(rxDone==baseline+8 && !registeredBSD);
    rotateOnRead=false; receiveCount=0; wiredDrain(); wired();
    radioFlags|=YW_RADIO_ASSOC;
    // Errors are distinct from a genuine empty FIFO, including an
    // unanswered 817. A failed radio must eventually give Ethernet back.
    connect(); ignoreReply=true; wake(1);
    for (unsigned i=1; i<8; ++i) wake(10);
    ignoreReply=false; linkDown(); wiredDrain(); wired();
    assert(!registeredBSD && !wakeMock->delay);
    // A failed wakeup cannot publish the connection or keep the lease.
    request(); fail=armTimer; receipt(YW_READY); result(false); fail=ok;
    assert(!registeredBSD && !wakeMock->delay); wiredDrain(); wired();
    // Bounded deregistration failure retains all objects. A later local
    // leave retries the same attachment after the family recovers.
    connect(); refuseRemoval=true; radioFlags=YW_RADIO_ON;
    fire(250); linkDown(); wiredDrain(); wired();
    for (unsigned dt : {5u,10u,20u,40u,80u}) wake(dt);
    assert(!wakeMock->delay && registeredBSD && activeQueues.size()==3);
    refuseRemoval=false;
    assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnUnsupported && !registeredBSD);
    radioFlags|=YW_RADIO_ASSOC;
    connect(); assert(yudi_wifi_terminate_radio(c));
    assert(!wakeMock && !registeredBSD && activeQueues.empty() && rxAllocated==rxDone+rxReturned);
    wiredDrain(); wired(); lane.close();
    std::puts("WIFI-7 PASS: WCL receipt, FIFO contention, cancel and stale completion, 8-packet budget, renewal, sleep expiry, RX failure, leave, bounded retries, stop");
}
