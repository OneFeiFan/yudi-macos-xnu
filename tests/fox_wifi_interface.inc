// SPDX-License-Identifier: MIT
// Synthetic queues model only ownership and ordering. No Skywalk packet
// objects, credentials, kernel interfaces, or network calls are made here.
static void replay_interface(IOService &provider)
{
    resources = &provider;
#ifdef YUDI_WIFI_SKYWALK
    // The manual path still accepts an existing external queue owner.
    auto *c = yudi_wifi_start_radio(resources);
    assert(c);
#else
    auto *c = new YudiWifiAbi;
    // Enter exactly as IOKit matching would, without the manual prepare().
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
#endif
    auto *sta=static_cast<YudiStationProbe *>(c->child);
    assert(sta && !sta->getNumTxQueues());
    OSObject owner;
    IOSkywalkPacketQueue tx, tc, rc;
    IOSkywalkPacketBufferPool tp, rp;
    yw_queues q{&owner, &tx, &tc, &rc, &tp, &rp, publishedStation, {}};
    unsigned char payload[YW_FRAME_BYTES] = {};
    yw_transfer req{yw_io::bind,&q,&owner,{},0,payload,64};
    auto call=[&](yw_io op) { req.op=op; return yudi_wifi_transfer(c,&req); };
    auto bind=[&]{ return call(yw_io::bind); };
    auto unbind=[&]{
        assert(!call(yw_io::unbind) && !registeredBSD && owner.refs==1 && !sta->getNumTxQueues());
    };
    assert(bind()==kIOReturnBadArgument);
    q.registration[0]=1;
    q.registration[4]=YW_REG_BYTES&255;
    q.registration[5]=YW_REG_BYTES>>8;
    assert(bind()==kIOReturnBadArgument);
    memcpy(q.registration+YW_REG_MAC,q.station.addr,6);
    q.txPool=nullptr; assert(bind()==kIOReturnBadArgument); q.txPool=&tp;
    q.submit=&tc; assert(bind()==kIOReturnBadArgument); q.submit=&tx;
    assert(!bindCalls && !unbindCalls);
    refuseBind=true; assert(bind()==kIOReturnError && owner.refs==1); refuseBind=false;
    zeroBSD=true; assert(bind()==kIOReturnNotReady && owner.refs==1); zeroBSD=false;
    assert(!registeredBSD && bindCalls==2 && unbindCalls==1);
    rotateAt=statusReads+2;
    assert(bind()==kIOReturnNotReady && owner.refs==1 && !registeredBSD);
    publishedStation=q.station; // restore the synthetic host, not an on-device path
    assert(!bind() && req.serial && owner.refs==2);
    auto old=req;
    assert(sta->getRxPacketPool()==&rp);
    assert(call(yw_io::check)==kIOReturnNotReady && !sent);
    ethernet=true; radioFlags|=YW_RADIO_ASSOC;
    memcpy(payload+6,q.station.addr,6);
    assert(call(yw_io::transmit)==kIOReturnNotReady && !sent);
    req.count=sizeof payload;
    assert(call(yw_io::receive)==kIOReturnNotReady && !received && !req.count);
    ethernet=false;
#ifdef YUDI_WIFI_HANDOFF
    handoff(c, req);
#endif
    req.count=64;
    radioStatus=YW_BUSY;
    assert(call(yw_io::transmit)==kIOReturnBusy && !sent);
    radioStatus=YW_READY;
    payload[6]^=2; assert(call(yw_io::transmit)==kIOReturnBadArgument && !sent); payload[6]^=2;
    sendCount=63; assert(call(yw_io::transmit)==kIOReturnError && sent==1);
    sendCount=64; assert(!call(yw_io::transmit) && sent==2);
    auto rx=[&]{ req.count=sizeof payload; return call(yw_io::receive); };
    assert(rx()==kIOReturnNotReady && !req.count);
    receiveCount=64;
    assert(rx()==kIOReturnError && !req.count); // other unicast destination
    memcpy(incoming,q.station.addr,6);
    assert(!rx() && req.count==64 && !memcmp(payload,incoming,64));
    rotateOnRead=true; assert(rx()==kIOReturnError && !req.count); rotateOnRead=false;
    for (auto b:payload) assert(!b);
#ifdef YUDI_WIFI_HANDOFF
    receiveCount=0;
    wiredDrain(); // association vanished while receive was in progress
    assert(resources->refs==1);
    req.lease=0;
#endif
    radioFlags|=YW_RADIO_ASSOC;
    assert(call(yw_io::check)==kIOReturnNotReady);
    refuseRemoval=true; assert(call(yw_io::unbind)==kIOReturnBusy && owner.refs==2);
    refuseRemoval=false; unbind();
    assert(!bind());
    old.op=yw_io::receive; old.count=sizeof payload;
    assert(yudi_wifi_transfer(c,&old)==kIOReturnNotReady && !old.count);
    ++req.generation.serial;
    assert(call(yw_io::check)==kIOReturnNotReady); --req.generation.serial;
#ifdef YUDI_WIFI_HANDOFF
    assert(!call(yw_io::borrow));
#endif
    radioFlags=YW_RADIO_ON; fire(250);
#ifdef YUDI_WIFI_HANDOFF
    wiredDrain(); assert(resources->refs==1); req.lease=0;
#endif
    radioFlags|=YW_RADIO_ASSOC; assert(call(yw_io::check)==kIOReturnNotReady);
    unbind(); assert(!bind());
    ++publishedStation.addr[5]; fire(250); assert(call(yw_io::check)==kIOReturnNotReady);
    unbind(); publishedStation=q.station;
    radioFlags=YW_RADIO_ON;
    apple80211ScanRequest scan{}; scan.bytes[64]=1;
    apple80211AssocCandidates request{};
    auto join=[&]{
        assert(!sta->setWCL_SCAN_REQ(&scan)); publish(1); fire(40); completed(kIOReturnSuccess);
        auto *b=request.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
        assert(!sta->setWCL_ASSOCIATE(&request));
        yw_receipt ticket{host.key,YW_READY,0};
        assert(yw_complete(&host,&ticket));
    };
    join(); fire(40);
    assert((events==std::vector<unsigned>{YW_ASSOC_DONE,YW_CONNECTED}) && !lastLink);
    events.clear();
    join(); radioFlags|=YW_RADIO_ASSOC; fire(40);
    assert((events==std::vector<unsigned>{YW_ASSOC_DONE,YW_LINK_STATUS,YW_CONNECTED}) && lastLink);
    events.clear();
    radioStatus=YW_BUSY; fire(250); assert(events.empty());
    radioStatus=YW_READY; radioFlags=YW_RADIO_ON; fire(250);
    assert((events==std::vector<unsigned>{YW_LINK_STATUS}) && !lastLink && !timer->delay);
    events.clear();
    assert(!bind() && owner.refs==2);
#ifdef YUDI_WIFI_HANDOFF
    radioFlags|=YW_RADIO_ASSOC;
    assert(!call(yw_io::borrow) && !wiredPoll());
#endif
    assert(yudi_wifi_terminate_radio(c) && owner.refs==1 && !registeredBSD);
#ifdef YUDI_WIFI_HANDOFF
    wiredDrain();
    assert(resources->refs==1 && wiredPoll() && !lane.reclaim());
    lane.endPoll();
    lane.close();
    bool stopped=false;
    assert(!lane.beginPoll(stopped) && stopped && !wiredTx());
    std::puts("WIFI-5 PASS: single FIFO, poll and TX contention, expiry, stale callback, link loss, explicit return, teardown");
#endif
    std::puts("WIFI-4 PASS: emulated provider, BSD checks, owner rollback, en0 exclusion, TX/RX, stale link and late callback");
}
