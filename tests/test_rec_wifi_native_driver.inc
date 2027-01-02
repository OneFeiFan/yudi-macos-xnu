// SPDX-License-Identifier: MIT
// Every step is what WCL and airportd do for one click. REC is this function.
static void native(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    now=100; radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
    supported=true; reported=publishedStation;
    auto *c=new YudiWifiAbi;
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
    auto *s=static_cast<YudiStationProbe *>(c->child);
    assert(s && registeredBSD && !host.active);

    // 26B123 exposes bytes 4..26 as the station capability bitmap. Check
    // TKIP group + CCMP unicast on WPA2, without enabling WEP or WPA1.
    unsigned char reply[30];
    memset(reply, 0xa5, sizeof reply);
    assert(!c->getCARD_CAPABILITIES(reinterpret_cast<IO80211SkywalkInterface *>(s),
                                    reinterpret_cast<apple80211_capability_data *>(reply+1)));
    assert(reply[0]==0xa5 && reply[29]==0xa5 && yw_u32(reply+1)==1);
    unsigned char expectedCaps[24]{};
    expectedCaps[0]=0x0e; // TKIP, AES, CCMP
    expectedCaps[1]=0x40; // WPA2 only
    expectedCaps[5]=0x40; // scan completion
    expectedCaps[9]=0x08; // SAE
    assert(!memcmp(reply+5,expectedCaps,sizeof expectedCaps));

    struct Reply { unsigned char head; apple80211_beacon_msg b; unsigned char tail; };
    auto queryBss=[&](unsigned last) {
        Reply r;
        memset(&r, 0xa5, sizeof r);
        const auto status=s->getWCL_BSS_INFO(&r.b);
        assert(r.head==0xa5 && r.tail==0xa5);
        struct Extra { unsigned char head; apple80211_extended_bss_info ext; unsigned char tail; } extra;
        memset(&extra, 0xa5, sizeof extra);
        assert(s->getWCL_EXTENDED_BSS_INFO(&extra.ext)==status);
        assert(extra.head==0xa5 && extra.tail==0xa5);
        unsigned char expected[0x224]{};
        if (last) {
            expected[4]=3;
            expected[12]=1; expected[16]=1; // 1 Mbps basic
            expected[24]=2;
            expected[36]=54;
        }
        assert(!memcmp(extra.ext.data,expected,sizeof expected));
        if (!last) {
            assert(status==kIOReturnNotReady);
            for (unsigned char v : r.b.data) assert(!v);
            return;
        }
        const auto *b=r.b.data;
        assert(!status && yw_u32(b)==14 && b[38]==4 && !memcmp(b+6,"test",4));
        assert(b[39]==1 && b[46]==last && b[58]==(last==5 ? 1 : 0x11));
        assert(!b[68] && b[69]==4 && !memcmp(b+70,"test",4));
        for (unsigned i=82;i<sizeof r.b.data;i++) assert(!b[i]);
    };
    {   // The menu's bars and the rate. REC's last word holds while it writes the next.
        const unsigned flags=radioFlags, status=radioStatus;
        apple80211_rssi_data rssi; apple80211_rate_data rate;
        auto ask=[&](IOReturn a, IOReturn b) {
            memset(&rssi,0xa5,sizeof rssi); memset(&rate,0xa5,sizeof rate);
            assert(s->getRSSI(&rssi)==a && s->getRATE(&rate)==b);
            assert(rate.v[3]==int(0xa5a5a5a5));         // the family's buffer is longer, the answer is not
        };
        assert(s->getRSSI(nullptr)==kIOReturnBadArgument && s->getRATE(nullptr)==kIOReturnBadArgument);
        radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
        ask(kIOReturnNotReady,kIOReturnNotReady);
        assert(!rssi.v[1] && !rate.v[1]);
        radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC|YW_RADIO_SIGNAL|866u<<16; radioDbm=-57;
        ask(kIOReturnSuccess,kIOReturnSuccess);
        const int expected[13]={1,1,0,-57,0,0,0,-57};   // version, radios, dBm, first chain, all
        assert(!memcmp(rssi.v,expected,sizeof expected) && rate.v[0]==1 && rate.v[1]==1 && rate.v[2]==866);
        radioStatus=YW_BUSY; ask(kIOReturnSuccess,kIOReturnSuccess);
        assert(rssi.v[7]==-57 && rate.v[2]==866);
        radioStatus=YW_STALE; ask(kIOReturnNotReady,kIOReturnNotReady);
        radioStatus=YW_READY; radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC; radioDbm=0;
        ask(kIOReturnNotReady,kIOReturnNotReady);       // linked, and the driver does not say
        radioFlags=flags; radioStatus=status;
    }
    assert(s->getWCL_EXTENDED_BSS_INFO(nullptr)==kIOReturnBadArgument);
    assert(s->setWCL_UPDATE_FAST_LANE(nullptr)==kIOReturnBadArgument);
    apple80211_fastlane enabled{1,1};
    assert(s->setWCL_UPDATE_FAST_LANE(&enabled)==kIOReturnUnsupported);
    {
        yw_message rates{};
        rates.data[0]=22;
        auto *ie=rates.data+YW_BEACON_BYTES;
        ie[0]=50; ie[1]=20; memset(ie+2,12,20);
        apple80211_extended_bss_info ext{};
        assert(!yw_extended_bss(rates,ext.data) && ext.data[4]==15);
        for (unsigned i=0xbc;i<sizeof ext.data;++i) assert(!ext.data[i]);
        ie[1]=21;
        assert(yw_extended_bss(rates,ext.data)==kIOReturnBadArgument);
    }
    assert(s->getWCL_BSS_INFO(nullptr)==kIOReturnBadArgument);
    queryBss(0);
    apple80211ScanRequest find{}; find.bytes[64]=1;
    // Row 0 (…:05) stays open, row 1 (…:06) becomes a protected network.
    auto fill=[&] {
        publish(2);
        for (unsigned i=0;i<2;i++) {
            auto &b=snapshot.records[i];
            const unsigned char bssid[6]={2,1,2,3,4,static_cast<unsigned char>(5+i)}, ie[]={0,4,'t','e','s','t',1,2,0x82,4,50,2,108,0xff};
            memcpy(b.addr,bssid,6); memcpy(b.name,"test",4); b.name_len=4; memcpy(b.ie,ie,sizeof ie); b.ie_len=sizeof ie;
            b.capabilities=i ? 0x11 : 1;
        }
    };
    auto scan=[&] {
        assert(!s->setWCL_SCAN_REQ(&find)); fill(); fire(40);
        assert(!doneStatus && events.back()==YW_DONE_EVENT); events.clear();
    };
    auto put=[](unsigned char *p,unsigned v) { memcpy(p,&v,4); };
    apple80211AssocCandidates ap{};
    auto click=[&](unsigned char last,unsigned upper,unsigned cipher,const void *key,unsigned len) {
        auto *w=ap.bytes; memset(w,0,sizeof ap.bytes);
        put(w+0x10,1); put(w+0x14,upper); put(w+0x1c,4); memcpy(w+0x20,"test",4);
        put(w+0x44,len); put(w+0x48,cipher); if (len) memcpy(w+0x50,key,len<=64 ? len : 64);
        put(w+0x214,1); const unsigned char bssid[6]={2,1,2,3,4,last}; memcpy(w+0x218+4,bssid,6);
        return s->setWCL_ASSOCIATE(&ap);
    };
    auto connected=[&](unsigned char last,unsigned char kind,const void *key,unsigned len) {
        const unsigned previous=bssDuringAssoc;
        queryBss(0);
        assert(host.active==YW_JOIN && host.target.addr[5]==last && host.target.len==4);
        yw_secret taken{},again{};
        assert(yw_take_secret(&host,&taken)==(kind!=YW_SEC_OPEN));
        assert(taken.value.kind==kind && taken.value.len==len && (!len || !memcmp(taken.value.data,key,len)));
        assert(!yw_take_secret(&host,&again)); // the key exists once
        radioFlags|=YW_RADIO_ASSOC;
        yw_receipt ack{host.key,YW_READY,0};
        assert(yw_complete(&host,&ack));
        yw_depart_admit(&departureSlot,ack.key,&reported);
        fire(40);
        assert(!lastLink && !wiredPoll() && wakeMock->delay==10);
        bool up; assert(lane.beginCarrier(up) && !up); lane.endCarrier(up,true);
        now+=10; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
        assert(bssDuringAssoc==previous+1);
        queryBss(last);
        assert(!host.selected);
        // macOS sees association, link and completion, and owns the traffic.
        assert(lastLink && !wiredPoll() && !host.active);
        assert(events==(std::vector<unsigned>{YW_ASSOC_DONE,YW_LINK_STATUS,YW_CONNECTED})); events.clear();
        // The family opens no queue by itself. Closed, en2 is up and mute.
        assert(submission->open && s->getTxCompQueue()->open && s->getRxCompQueue()->open);
        asked=false; now+=300; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
        assert(asked && events==std::vector<unsigned>{0x27}); events.clear(); // still hears the access point
        for (int i=0;i<3;i++) { now+=300; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock); }
        assert(events.empty());                                               // not with every tick
    };
    auto leave=[&](bool hold=false) {
        // Accepted at once: WCL drops a change of networks over a busy leave.
        assert(!s->setWCL_LEAVE_NETWORK(nullptr));
        queryBss(0);
        // en2 stays, silent. The family cannot take a second one beside it.
        assert(!lastLink && registeredBSD && !submission->open && wakeMock->delay==100);
        wiredDrain(); bool up; assert(lane.beginCarrier(up) && up); lane.endCarrier(up,true); assert(wiredPoll()); lane.endPoll();
        // A click before the old link is gone waits its turn.
        if (hold) assert(!click(5,0,0,nullptr,0) && !host.active);
        radioFlags=YW_RADIO_ON;
        yw_station_query live{{YW_STATION_ABI,YW_READY,{YW_RADIO_ON,0,0}},reported};
        auto q=departureSlot.ticket; q.status=YW_READY;
        assert(yw_depart_ack(&departureSlot,&q,mach_continuous_time(),3000,&live));
        now+=100; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
        assert(host.active == (hold ? YW_JOIN : 0));
        if (!hold) assert(!s->setWCL_LEAVE_NETWORK(nullptr));
        events.clear();
    };

    // Nothing has been seen yet: refused, without harming the first real try.
    assert(click(5,0,0,nullptr,0)==kIOReturnNotReady && !host.active);

    // The private address macOS uses by default no longer blocks anything.
    scan();
    mloAddrArray mac{{2,0,0,0,0,9}};
    assert(!s->setMacAddress(mac));
    assert(!click(5,0,0,nullptr,0));
    connected(5,YW_SEC_OPEN,nullptr,0);
    leave();

    // The next network uses the same interface and queues.
    scan();
    const auto beforeBind=bindCalls;
    factoryStep=0;
    assert(!click(5,0,0,nullptr,0));
    connected(5,YW_SEC_OPEN,nullptr,0);
    assert(bindCalls==beforeBind && !factoryStep);
    // Straight from one network to another.
    leave(true);
    connected(5,YW_SEC_OPEN,nullptr,0);
    std::printf("SAME_INTERFACE binds=%u queues_created=%u held_join=1\n",unsigned(bindCalls-beforeBind),unsigned(factoryStep));
    leave();

    // WPA2 with the PMK from the keychain, then the typed passphrase, WPA3.
    unsigned char pmk[32]; for (unsigned i=0;i<32;i++) pmk[i]=static_cast<unsigned char>(i*7);
    scan(); assert(!click(6,0x8,6,pmk,32)); connected(6,YW_SEC_PMK,pmk,32); leave();
    scan(); assert(!click(6,0x8,10,"correct horse",13)); connected(6,YW_SEC_PASS,"correct horse",13); leave();
    scan(); assert(!click(6,0x1000,10,"p#ss \"wo\\rd$1",13)); connected(6,YW_SEC_PASS,"p#ss \"wo\\rd$1",13); leave();

    // Choosing a network ends a scan that is still running.
    scan(); assert(!s->setWCL_SCAN_REQ(&find) && host.active==YW_BEGIN);
    assert(!click(5,0,0,nullptr,0));
    assert(events==std::vector<unsigned>{YW_DONE_EVENT} && doneStatus==kIOReturnAborted); events.clear();
    connected(5,YW_SEC_OPEN,nullptr,0); leave();

    // REC refuses (wrong key). The same click works again without a new scan.
    scan(); assert(!click(6,0x8,10,"wrong password",14));
    { yw_secret t; assert(yw_take_secret(&host,&t)); yw_receipt no{host.key,YW_ERROR,0}; assert(yw_complete(&host,&no)); }
    fire(40); assert(!host.active && !lastLink && events==(std::vector<unsigned>{YW_ASSOC_DONE,YW_CONNECTED})); events.clear();
    queryBss(0);
    assert(!click(6,0x8,10,"right password",14)); connected(6,YW_SEC_PASS,"right password",14); leave();

    // Cancel from the menu, and a REC that never answers.
    scan(); assert(!click(5,0,0,nullptr,0)); assert(!s->setWCL_JOIN_ABORT(nullptr)); assert(!host.active && !lastLink); events.clear();
    scan(); assert(!click(5,0,0,nullptr,0));
    unsigned waited=0; while (host.active) { fire(40); waited+=40; assert(waited<17000); }
    assert(waited>=15000 && !lastLink); events.clear();

    // The status heartbeat is busy for a moment.
    scan(); radioStatus=YW_BUSY; busyReads=3;
    assert(!click(5,0,0,nullptr,0) && radioStatus==YW_READY); connected(5,YW_SEC_OPEN,nullptr,0); leave();

    // The same for a scan, which Location Services asks for at any time,
    // also while connected.
    radioStatus=YW_BUSY; busyReads=3; scan();
    assert(!click(5,0,0,nullptr,0)); connected(5,YW_SEC_OPEN,nullptr,0);
    radioStatus=YW_BUSY; busyReads=3; scan();
    assert(lastLink && !host.active);
    // A later scan can reuse its scratch and replace the host bank.
    snapshot.records[0].addr[5]=77;
    radioStatus=YW_BUSY; busyReads=3; queryBss(5);
    ++publishedStation.generation.serial;
    queryBss(0);
    --publishedStation.generation.serial;
    radioFlags=YW_RADIO_ON;
    queryBss(0);
    radioFlags|=YW_RADIO_ASSOC;
    queryBss(5); leave();

    // A new packet starts without prepared buffers. The station must
    // prepare it without a source queue before inspecting its fragments.
    scan(); assert(!click(5,0,0,nullptr,0)); connected(5,YW_SEC_OPEN,nullptr,0);
    auto dataTick=[&](unsigned delay) {
        assert(wakeMock->delay==delay);
        now+=delay; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    };
    const unsigned beforeRx=rxDone, beforeReturn=rxReturned, beforeRead=received;
    const unsigned beforePrepare=prepareCalls;
    const unsigned reads=hostRx, writes=hostTx;
    failPrepare=true; dataTick(10); failPrepare=false;
    assert(prepareCalls==beforePrepare+1 && rxReturned==beforeReturn+1 && received==beforeRead);
    for (auto fragments : {0u,2u}) {
        prepareFragments=fragments;
        dataTick(10);
        assert(received==beforeRead && lastLink);
    }
    assert(rxReturned==beforeReturn+3);
    prepareFragments=1;
    memset(incoming,0,sizeof incoming); memset(incoming,0xff,6);
    receiveCount=64;
    dataTick(10);
    // This scaffold consumes a single frame, then returns an empty FIFO.
    assert(rxDone==beforeRx+1 && prepareCalls==beforePrepare+5 && lastLink);
    assert(received==beforeRead+2 && !receiveCount && rxReturned==beforeReturn+4);
    // Reject an otherwise valid frame. The pool still owns it, and
    // neither this path nor the empty FIFO has a submission callback.
    blockRx=true; receiveCount=64;
    dataTick(1);
    blockRx=false;
    assert(!receiveCount && rxDone==beforeRx+1 && rxReturned==beforeReturn+5);
    // Verify other local returns also keep the lease. Discard frames
    // for a different endpoint before handing the next frame to the stack.
    rejectSize=true; receiveCount=64;
    dataTick(10);
    rejectSize=false;
    assert(!receiveCount && rxDone==beforeRx+1 && rxReturned==beforeReturn+6);
    memcpy(incoming,&mac,6); incoming[5]^=1;
    receiveCount=64;
    dataTick(10);
    assert(!receiveCount && rxDone==beforeRx+1 && rxReturned==beforeReturn+7);

    // TX uses a real submission queue. Refusing completion must not
    // retransmit. An RX tick clears the pending completion before reading.
    ModelPacket request(s->getTxPacketPool());
    request.start=16; request.len=64;
    memcpy(request.bytes+request.start+6,&mac,6);
    IOSkywalkPacket *packet=&request;
    auto offer=[&] { return callback(target,submission,&packet,1,target); };
    const auto txBefore=txDone, sentBefore=sent;
    sendCount=64;
    // What cannot be sent is completed, or it would hold up the queue.
    request.fragments=2; assert(offer()==1); request.fragments=1;
    request.capacity=79; assert(offer()==1); request.capacity=2048;
    request.bytes[request.start+6]^=2; assert(offer()==1); request.bytes[request.start+6]^=2;
    assert(sent==sentBefore && txDone==txBefore+3);
    blockTx=true;
    assert(offer()==1 && !offer() && sent==sentBefore+1 && txDone==txBefore+3);
    memcpy(incoming,&mac,6);
    // Same frame length as the interrupted host copy. The mock only sees
    // the station scratch. Check that the stack still sees the exact tail.
    incoming[69]=0xa7;
    rxLength=70;
    receiveCount=70;
    dataTick(10);
    assert(receiveCount==70 && txDone==txBefore+3 && sent==sentBefore+1);
    blockTx=false;
    dataTick(10);
    assert(!receiveCount && txDone==txBefore+4 && sent==sentBefore+1);
    assert(rxDone==beforeRx+2 && rxReturned==beforeReturn+8);
    assert(hostRx==reads+5 && hostTx==writes+1);
    incoming[YW_FRAME_BYTES-1]=0xeb;
    receiveCount=rxLength=YW_FRAME_BYTES;
    dataTick(1);
    assert(rxDone==beforeRx+3 && !receiveCount && hostRx==reads+6);
    rxLength=64;
    dataTick(1);
    assert(lastLink && rxAllocated==rxDone+rxReturned);
    leave();

    // A local receive failure must revoke only this accepted REC join.
    // WCL can ask to leave after the queue is already gone.
    scan(); assert(!click(5,0,0,nullptr,0)); connected(5,YW_SEC_OPEN,nullptr,0);
    const auto ticket=departureSlot.ticket;
    assert(!ticket.status);
    auto wakeData=[&](unsigned delay) {
        assert(wakeMock->delay==delay);
        now+=delay; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    };
    receiveCount=0;
    for (unsigned i=0;i<12;++i) wakeData(10);
    assert(lastLink && !departureSlot.ticket.status);
    noMemory=true;
    for (unsigned i=0;i<7;++i) wakeData(10);
    assert(lastLink && !departureSlot.ticket.status);
    wakeData(10);
    noMemory=false;
    assert(!lastLink && registeredBSD && !submission->open);
    assert(yw_depart_same(&ticket,&departureSlot.ticket) && departureSlot.ticket.status==YW_PENDING);
    leave();
    scan(); assert(!click(5,0,0,nullptr,0)); connected(5,YW_SEC_OPEN,nullptr,0); leave();

    // Never a weaker or different connection than the one that was asked for.
    scan();
    assert(click(5,0x4,0,nullptr,0)==kIOReturnUnsupported);          // enterprise
    assert(click(6,0,0,nullptr,0)==kIOReturnNotReady);               // protected, no key
    assert(click(5,0x8,10,"correct horse",13)==kIOReturnNotReady);   // key, but open
    assert(click(9,0,0,nullptr,0)==kIOReturnNotReady);               // not in the scan
    assert(click(6,0x8,10,"short",5)==kIOReturnUnsupported);
    assert(click(6,0x8,3,"correct horse",13)==kIOReturnUnsupported); // WEP and others
    unsigned char longKey[64]; memset(longKey,65,64);
    assert(click(6,0x8,10,longKey,200)==kIOReturnUnsupported);
    assert(!host.active && !lastLink && events.empty());
    for (unsigned char b : host.secret.data) assert(!b);
    std::puts("NATIVE-DRIVER OK: open, PMK, passphrase, WPA3, private address, busy scan, retry, cancel, deadline, refusals");
    assert(yudi_wifi_terminate_radio(c));
    lane.close();
}
