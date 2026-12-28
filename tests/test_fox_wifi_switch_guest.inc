// SPDX-License-Identifier: MIT
#include "candidate.h"
static void replay_desktop(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    now=100; radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
    supported=true; reported=publishedStation;
    auto *c=new YudiWifiAbi;
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
    auto *s=static_cast<YudiStationProbe *>(c->child);
    assert(s && registeredBSD && !host.active);
    apple80211ScanRequest req{}; req.bytes[64]=1;
    auto scan=[&] {
        assert(!s->setWCL_SCAN_REQ(&req)); publish(2); fire(40);
        assert((events==std::vector<unsigned>{YW_RESULT,YW_RESULT,YW_DONE_EVENT}) && !doneStatus);
        events.clear();
    };
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    auto answer=[&](unsigned which) {
        yd_reply reply{};
        assert(yd_candidate(&reply,pending,1,"y",1,reinterpret_cast<const unsigned char *>(
            which ? "02:00:00:00:00:01" : "02:00:00:00:00:00"),17));
        return reply;
    };
    auto respond=[&](yd_reply &reply) {
        OSData d(&reply); OSDictionary request(&d);
        return s->setProperties(&request);
    };
    auto ackJoin=[&](unsigned which) {
        assert(host.active==YW_JOIN && host.target.addr[5]==which && !yd_live(pending));
        radioFlags|=YW_RADIO_ASSOC;
        yw_receipt ack{host.key,YW_READY,0};
        assert(yw_complete(&host,&ack));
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
        q.status=YW_READY;
        assert(yw_depart_ack(&departureSlot,&q,mach_continuous_time(),3000,&live));
        assert(wakeMock && wakeMock->delay==100);
        now+=100; wakeMock->delay=0;
        wakeMock->fn(wakeMock->target,wakeMock);
        assert(!s->setWCL_LEAVE_NETWORK(nullptr) && !wakeMock->delay && events.empty());
    };
    scan();
    assert(!s->setWCL_ASSOCIATE(&ap));
    auto old=answer(0);
    assert(!respond(old));
    ackJoin(0);
    scan();
    leave();
    b[545]=1;
#ifndef BEFORE_SWITCH
    // R2 may say disconnected before the separate LEAVE reply arrives.
    radioFlags=YW_RADIO_ON;
    assert(s->setWCL_SCAN_REQ(&req)==kIOReturnBusy);
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnBusy && !yd_live(pending) && !host.active);
    assert(respond(old)==kIOReturnNotReady && !host.active);
#endif
    settle();
    const auto stale=s->setWCL_ASSOCIATE(&ap);
#ifdef BEFORE_SWITCH
    assert(!stale && yd_live(pending));
    auto wrongTime=answer(1);
    assert(!respond(wrongTime));
    assert(host.active==YW_JOIN && host.target.addr[5]==1);
    yw_receipt denied{host.key,YW_ERROR,0};
    assert(yw_complete(&host,&denied)); fire(40); events.clear();
    std::puts("Desktop Wi-Fi PASS: baseline reproduced pre-LEAVE cache, B prompted and JOIN sent after explicit reply, REC denial simulated");
#else
    assert(stale==kIOReturnNotReady && !yd_live(pending) && !host.active);
    scan(); assert(!s->setWCL_ASSOCIATE(&ap));
    auto wrong=answer(0);
    assert(respond(wrong)==kIOReturnNotReady && !host.active && !yd_live(pending));
    events.clear();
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
    settle(); b[545]=0;
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady && !yd_live(pending));
    assert(respond(next)==kIOReturnNotReady && !host.active);
    std::puts("Desktop Wi-Fi PASS: same-name A -> explicit LEAVE -> fresh B, pending scan/JOIN held, "
              "stale cache/answer/wrong AP denied, END retry on in-flight scan, en0 restored twice");
#endif
    assert(yudi_wifi_terminate_radio(c));
    lane.close();
}
