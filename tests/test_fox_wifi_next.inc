// SPDX-License-Identifier: MIT
#include "candidate.h"
static void replay_desktop(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    now=100; radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
    supported=true; reported=publishedStation;
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    auto start=[&] {
        auto *ctrl=new YudiWifiAbi;
        assert(ctrl->init(nullptr) && ctrl->attach(resources) && ctrl->start(resources) && ctrl->child);
        return ctrl;
    };
    refuseBind=true;
    auto *c=start();
    auto *s=static_cast<YudiStationProbe *>(c->child);
    refuseBind=false;
    assert(!registeredBSD && timer->delay==250 && bindCalls==1);
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady);
    fire(250);
#ifdef YW_PRIOR
    assert(!registeredBSD && bindCalls==1 && !timer->delay);
    assert(yudi_wifi_terminate_radio(c));
    c=start();
    s=static_cast<YudiStationProbe *>(c->child);
#else
    assert(registeredBSD && bindCalls==2);
#endif
    assert(registeredBSD && !host.active);

    // Reuse answer, respond, ackJoin, leave and settle from the existing
    // explicit-switch harness. Only hardware, time and service objects are fake.
    // NEXT_SWITCH_HELPERS
    auto scan=[&](unsigned variant) {
        apple80211ScanRequest req{}; req.bytes[64]=1;
        if (variant==1) { req.bytes[20]=2; req.bytes[25]=1; }
        if (variant==2) { req.bytes[84]=1; req.bytes[92]=6; }
        if (variant==3) { req.bytes[28]=1; req.bytes[32]='z'; }
        if (variant==8) { req.bytes[20]=2; }
        assert(!s->setWCL_SCAN_REQ(&req));
        const unsigned count=variant==9?128u:2u;
        publish(count);
        for (unsigned i=0;i<count;++i) {
            auto &row=snapshot.records[i];
            row.update=9;
            row.capabilities=1;
        }
        auto &first=snapshot.records[0];
        if (variant==4) first.capabilities|=0x10;
        if (variant==5) snapshot.records[1].addr[5]=0;
        if (variant==6) first.update=0;
        if (variant==7) first.ie[1]=2; // truncated name cannot be published
        if (variant==10) first.capabilities=2;
        fire(40);
        for (unsigned i=8;i<count;i+=8) fire(1);
        const unsigned emitted=(variant==2 || variant==3)?0:
            (variant==1 || variant==7 || variant==8)?1:count;
        assert(!host.active && !doneStatus && events.size()==emitted+1 &&
               events.back()==YW_DONE_EVENT);
        for (unsigned i=0;i<emitted;++i) assert(events[i]==YW_RESULT);
        events.clear();
    };
    scan(1); // Host bank contains both, WCL asked only for the second.
#ifdef YW_PRIOR
    (void)ackJoin; (void)leave; (void)settle;
    assert(!s->setWCL_ASSOCIATE(&ap) && yd_live(pending));
    auto stale=answer(0);
    assert(!respond(stale) && host.active==YW_JOIN && host.target.addr[5]==0);
    yw_receipt denied{host.key,YW_ERROR,0};
    assert(yw_complete(&host,&denied)); fire(40); events.clear();
    std::puts("Desktop Wi-Fi PASS: old stale request cancelled first BSD retry; filtered AP still prompted and reached JOIN after explicit reply (mock host denial)");
#else
    auto refused=[&] {
        assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady && !yd_live(pending));
        assert(!host.active && events.empty() && !lastLink);
    };
    refused();
    for (unsigned kind:{2u,3u,4u,5u,6u,7u,10u}) { scan(kind); refused(); }
    scan(9);
    b[545]=127;
    assert(!s->setWCL_ASSOCIATE(&ap) && yd_live(pending));
    assert(!s->setWCL_JOIN_ABORT(nullptr) && !yd_live(pending) && !host.active);
    events.clear();
    b[545]=0;
    scan(8);
    b[32]='z'; refused(); b[32]='y';
    b[545]=1; refused(); b[545]=0;
    assert(!s->setWCL_ASSOCIATE(&ap));
    auto old=answer(0);
    assert(!respond(old));
    ackJoin(0);
    scan(1);
    leave();
    settle();
    b[545]=1;
    refused(); // background result cannot be used after departure
    scan(1);
    b[545]=0; refused(); b[545]=1;
    assert(!s->setWCL_ASSOCIATE(&ap));
    auto next=answer(1);
    assert(respond(old)==kIOReturnNotReady && yd_same(pending,next.ticket) && !host.active);
    assert(!respond(next));
    ackJoin(1);
    leave(); settle();
    std::puts("Desktop Wi-Fi PASS: stale request leaves initial retry live; directed/empty/filter/duplicate/IE/privacy/update, 128 rows, explicit A -> LEAVE -> fresh B and en0 return");
#endif
    assert(yudi_wifi_terminate_radio(c));
    lane.close();
}
