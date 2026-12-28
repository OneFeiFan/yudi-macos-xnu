// SPDX-License-Identifier: MIT
// The optional fixtures contain synthetic Ethernet frames from the exact
// paired ARM64 libslirp. No live socket, system network, or client required.
#include <string>
static unsigned read_record(std::FILE *f,unsigned char *p)
{
    int hi=std::fgetc(f),lo=std::fgetc(f);
    assert(hi>=0 && lo>=0);
    unsigned n=hi*256+lo;
    assert(n>=285 && n<=YW_FRAME_BYTES && std::fread(p,1,n,f)==n);
    return n;
}

static void replay_route(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC;
    sent=received=0; sendCount=64; receiveCount=0; events.clear();
    auto *controller=new YudiWifiAbi;
    assert(controller->init(nullptr) && controller->attach(resources) && controller->start(resources));
    auto *s=static_cast<YudiStationProbe *>(controller->child);
    auto wired=[&]{ assert(wiredPoll() && !lane.reclaim()); lane.endPoll(); };
    auto wake=[&](unsigned ms){
        assert(wakeMock && wakeMock->delay==ms);
        now+=ms; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    };
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    auto join=[&]{
        radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC;
        apple80211ScanRequest req{}; req.bytes[64]=1;
        assert(!s->setWCL_SCAN_REQ(&req)); publish(1); fire(40);
        assert(events.back()==YW_DONE_EVENT && !doneStatus); events.clear();
        assert(!s->setWCL_ASSOCIATE(&ap));
        yw_receipt reply{host.key,YW_READY,0};
        assert(yw_complete(&host,&reply)); fire(40);
        assert(!lastLink && events.empty() && !wiredPoll() && !wiredTx());
        assert(wakeMock->delay==10);
    };
    bool up=false;
    auto recover=[&]{
        assert(lane.beginCarrier(up) && up);
        assert(!wiredPoll());
        lane.endCarrier(up,true);
        wired(); assert(!lane.beginCarrier(up));
    };
    wired(); assert(!lane.beginCarrier(up));
    join();
    // The worker may lag behind the workloop. Renew attempts cannot
    // duplicate the lease or publish an association result before down.
    wake(10); assert(events.empty());
    assert(lane.beginCarrier(up) && !up);
    assert(!wiredTx() && !wiredPoll() && !lane.beginCarrier(up));
    wake(10); assert(events.empty());
    lane.endCarrier(false,true);
    ModelPacket early(s->getTxPacketPool()); early.len=64;
    memcpy(early.bytes+6,publishedStation.addr,6);
    IOSkywalkPacket *earlyArray[]={&early};
    assert(!callback(target,submission,earlyArray,1,target) && !sent);
    wake(10); assert(lastLink && !wiredPoll() && !wiredTx()); events.clear();

    const char *frames=std::getenv("YUDI_ROUTE_FRAMES");
    std::FILE *req=nullptr,*resp=nullptr;
    if (frames) {
        req=std::fopen((std::string(frames)+"/requests.bin").c_str(),"rb");
        resp=std::fopen((std::string(frames)+"/responses.bin").c_str(),"rb");
        assert(req && resp);
        for (int i=0;i<2;i++) { // skip en0 DISCOVER and REQUEST
            read_record(req,incoming); read_record(resp,incoming);
        }
    }
    for (unsigned i=0;i<2;i++) {
        ModelPacket packet(s->getTxPacketPool());
        unsigned char reference[YW_FRAME_BYTES]{};
        if (frames) {
            txLength=read_record(req,reference);
            rxLength=read_record(resp,incoming);
            assert(!memcmp(reference+6,publishedStation.addr,6));
            assert(!memcmp(incoming+70,publishedStation.addr,6));
            assert(!memcmp(reference+46,incoming+46,4)); // xid
            assert(incoming[61]==17 && incoming[284]==(i ? 5 : 2)); // ACK / OFFER
        } else {
            txLength=rxLength=64;
            memcpy(reference+6,publishedStation.addr,6);
            memcpy(incoming,publishedStation.addr,6);
        }
        packet.len=txLength; memcpy(packet.bytes,reference,txLength);
        IOSkywalkPacket *array[]={&packet};
        expectTx=reference;
        assert(callback(target,submission,array,1,target)==1 && txDone==i+1 && sent==i+1);
        expectTx=nullptr;
        receiveCount=rxLength;
        wake(1); assert(rxDone==i+1 && !wiredPoll() && !wiredTx());
    }
    if (frames) { std::fclose(req); std::fclose(resp); }
    // A disabled station must revoke the lease. A stale FIFO frame is
    // discarded, then the worker restores carrier. Fail and retry once.
    radioFlags=YW_RADIO_ON; wake(1);
    assert(!lastLink && !registeredBSD && !lane.beginCarrier(up));
    receiveCount=64; wiredDrain(); assert(!receiveCount && !wiredPoll());
    assert(lane.beginCarrier(up) && up);
    lane.endCarrier(up,false);
    UInt64 stale=0;
    assert(lane.request(yw_route::borrow,stale,nullptr,nullptr)==kIOReturnBusy && !stale);
    assert(!wiredPoll() && !wiredTx() && !lane.beginCarrier(up));
    now+=250; recover();
    // Link-down failure cancels the route without a false WCL success.
    join(); assert(lane.beginCarrier(up) && !up);
    lane.endCarrier(up,false); wake(10);
    assert(!lastLink && !registeredBSD && !events.empty());
    assert(!lane.beginCarrier(up)); wiredDrain(); now+=250; recover();
    // Abort while publication runs outside the lock. A late callback
    // must be followed by restoration and cannot attach a newer borrower.
    join(); assert(lane.beginCarrier(up) && !up);
    assert(!s->setWCL_JOIN_ABORT(nullptr));
    assert(!lastLink && !registeredBSD && !wiredPoll());
    lane.endCarrier(false,true); wiredDrain(); recover();
    // A lost down request cannot keep a reserved lane or later resurrect it.
    join(); sleepTicks+=1001; wake(10);
    assert(!lastLink && !registeredBSD);
    wiredDrain(); assert(!lane.beginCarrier(up)); wired();
    // WIFI-8 old REC cannot confirm disassociation, but still gets en0 back.
    join(); assert(lane.beginCarrier(up) && !up);
    lane.endCarrier(false,true); wake(10); assert(lastLink);
    assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnUnsupported);
    assert(!lastLink && !registeredBSD); wiredDrain(); recover();
    // The worker itself takes back a lease after a sleep gap, without
    // needing the station timer to execute first.
    join(); assert(lane.beginCarrier(up) && !up);
    lane.endCarrier(up,true); wake(10); assert(lastLink);
    sleepTicks+=1001;
    assert(!lane.beginCarrier(up)); wiredDrain(); recover();
    wake(1); assert(!lastLink && !registeredBSD); wired();
    assert(yudi_wifi_terminate_radio(controller));
    lane.close(); assert(!lane.beginCarrier(up));
    std::printf("WIFI-10 PASS: en0 down/up, %s, delayed publish, failed down/up, abort, leave, expiry\n",
                frames ? "ARM64 DHCP TX/RX" : "TX/RX");
}
