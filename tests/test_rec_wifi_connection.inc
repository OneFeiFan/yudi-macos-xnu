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

#include "candidate.h"
#include "window.h"
extern "C" {
void rec_begin(yw_station *);
void rec_scan(yw_snapshot *);
void rec_join(yw_key,const yw_target *,yw_receipt *);
void rec_admitted(const yw_receipt *);
void rec_depart(yw_depart *);
}
static void replay_desktop(IOService &provider)
{
    rec_begin(&publishedStation);
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    now=100; radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
    supported=true; reported=publishedStation;
    auto *c=new YudiWifiAbi;
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
    auto *s=static_cast<YudiStationProbe *>(c->child);
    assert(s && registeredBSD && !host.active);
    apple80211ScanRequest req{}; req.bytes[64]=1;
    auto scan=[&](unsigned channel=6) {
        req.bytes[84]=1; req.bytes[92]=channel;
        assert(!s->setWCL_SCAN_REQ(&req)); publish(2);
        rec_scan(&snapshot); fire(40);
        assert(!doneStatus && events.back()==YW_DONE_EVENT);
        assert(events.size()==(channel==6 ? 3u : 1u));
        events.clear();
    };
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=4; memcpy(b+32,"test",4); b[532]=1;
    const unsigned char addr[6]={2,1,2,3,4,5};
    memcpy(b+540,addr,6);
    auto answer=[&](unsigned which) {
        yd_reply reply{};
        assert(yd_candidate(&reply,pending,1,"test",4,reinterpret_cast<const unsigned char *>(
            which ? "02:01:02:03:04:06" : "02:01:02:03:04:05"),17));
        return reply;
    };
    auto respond=[&](yd_reply &reply) {
        OSData d(&reply); OSDictionary request(&d);
        return s->setProperties(&request);
    };
    auto ackJoin=[&](unsigned which) {
        assert(host.active==YW_JOIN && host.target.addr[5]==which+5 && !yd_live(pending));
        radioFlags|=YW_RADIO_ASSOC;
        yw_receipt ack{};
        rec_join(host.key,&host.target,&ack);
        assert(yw_complete(&host,&ack));
        rec_admitted(&ack);
        yw_depart_admit(&departureSlot,ack.key,&reported);
        fire(40);
        assert(!lastLink && !wiredPoll() && wakeMock->delay==10);
        bool up;
        assert(lane.beginCarrier(up) && !up);
        lane.endCarrier(up,true); now+=10; wakeMock->delay=0;
        wakeMock->fn(wakeMock->target,wakeMock);
        assert(lastLink && !wiredPoll() && !host.active);
        events.clear();
    };
    auto leave=[&] {
        assert(s->setWCL_LEAVE_NETWORK(nullptr)==kIOReturnBusy);
        assert(!lastLink && !registeredBSD && wakeMock->delay==100);
        wiredDrain(); bool up; assert(lane.beginCarrier(up) && up); lane.endCarrier(up,true); assert(wiredPoll()); lane.endPoll();
        events.clear();
    };
    auto settle=[&] {
        radioFlags=YW_RADIO_ON;
        yw_station_query live{{YW_STATION_ABI,YW_READY,{YW_RADIO_ON,0,0}},reported};
        auto q=departureSlot.ticket;
        rec_depart(&q);
        assert(yw_depart_ack(&departureSlot,&q,mach_continuous_time(),3000,&live));
        assert(wakeMock && wakeMock->delay==100);
        now+=100; wakeMock->delay=0;
        wakeMock->fn(wakeMock->target,wakeMock);
        assert(!s->setWCL_LEAVE_NETWORK(nullptr) && !wakeMock->delay && events.empty());
    };
    // A real cancellation arrived 10.237 s after the initial offer. WCL
    // acceptance does not authorize a JOIN, renew the timer or assert link.
    scan();
    mloAddrArray mac{{2,0,0,0,0,7}};
    assert(memcmp(mac.primary,publishedStation.addr,6));
    assert(!s->setMacAddress(mac));
    assert(!s->setWCL_ASSOCIATE(&ap));
    auto expired=answer(0);
    for (unsigned i=0;i<40;i++) { fire(250); assert(!host.active && !lastLink); }
    now+=237;
    assert(!s->setWCL_JOIN_ABORT(nullptr));
    assert(!yd_live(pending) && respond(expired)==kIOReturnNotReady && !host.active);
    events.clear();
    scan(); scan(36);
    assert(!s->setWCL_ASSOCIATE(&ap));
    assert(!yq_preview(0,1,1,pending) && !yq_preview(1,0,1,pending));
    assert(!yq_preview(1,1,2,pending) && yq_preview(1,1,1,pending));
    assert(yq_selected(1000,1000,2)<0 && yq_selected(1003,1000,2)<0);
    fire(250);
    auto old=answer(0);
    assert(yq_selected(1001,1000,2)==0);
    assert(ui_guard(1,1,expired.ticket,pending,4)==UI_REPLACED);
    assert(ui_final(UI_REVIEW,1,0,pending,&old)==UI_CHANGED_AP);
    assert(ui_final(ui_guard(1,1,old.ticket,pending,4),1,1,pending,&old)==UI_REVIEW);
    assert(!respond(old));
    auto joinKey=host.key;
    assert(respond(old)==kIOReturnNotReady && yw_same(joinKey,host.key));
    ackJoin(0);
    auto wake=[&](unsigned ms){
        assert(wakeMock && wakeMock->delay==ms);
        now+=ms; wakeMock->delay=0; wakeMock->fn(wakeMock->target,wakeMock);
    };
    {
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
            assert(!memcmp(reference+6,mac.primary,6));
            assert(!memcmp(incoming+70,mac.primary,6));
            assert(!memcmp(reference+46,incoming+46,4)); // xid
            assert(incoming[61]==17 && incoming[284]==(i ? 5 : 2)); // ACK / OFFER
        } else {
            txLength=rxLength=64;
            memcpy(reference+6,mac.primary,6);
            memcpy(incoming,mac.primary,6);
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
    }
    scan();
    leave();
    b[545]=6;
    // R2 may say disconnected before the separate LEAVE reply arrives.
    radioFlags=YW_RADIO_ON;
    assert(s->setWCL_SCAN_REQ(&req)==kIOReturnBusy);
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnBusy && !yd_live(pending) && !host.active);
    assert(respond(old)==kIOReturnNotReady && !host.active);
    settle();
    const auto stale=s->setWCL_ASSOCIATE(&ap);
    assert(stale==kIOReturnNotReady && !yd_live(pending) && !host.active);
    scan(); assert(!s->setWCL_ASSOCIATE(&ap));
    auto wrong=answer(0);
    assert(respond(wrong)==kIOReturnNotReady && !host.active && !yd_live(pending));
    events.clear();
    assert(!s->setMacAddress(mac));
    assert(!s->setWCL_ASSOCIATE(&ap));
    auto next=answer(1);
    assert(respond(old)==kIOReturnNotReady && yd_same(pending,next.ticket) && !host.active);
    assert(!respond(next));
    ackJoin(1);
    // A scan in flight on the second link must not authorize a third JOIN.
    // Let its END operation contend once and return through the normal timer.
    assert(!s->setWCL_SCAN_REQ(&req)); publish(2);
    busyEnds=1;
    leave();
    assert(!yd_live(pending) && host.active==YW_BEGIN && timer->delay==5);
    fire(5);
    assert(!host.active && events==std::vector<unsigned>{YW_DONE_EVENT});
    assert(doneStatus==kIOReturnAborted);
    events.clear();
    settle(); b[545]=5;
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady && !yd_live(pending));
    assert(respond(next)==kIOReturnNotReady && !host.active);
    std::puts(std::getenv("YUDI_ROUTE_FRAMES") ? "DHCP DISCOVER/OFFER/REQUEST/ACK via station" : "synthetic RX/TX only");
    std::puts("Desktop Wi-Fi PASS: abort, split scan, foreground choice, same-name A -> explicit LEAVE -> fresh B, pending scan/JOIN held, "
              "stale cache/answer/wrong AP denied, END retry on in-flight scan, en0 restored twice");
    assert(yudi_wifi_terminate_radio(c));
    lane.close();
}
