// SPDX-License-Identifier: MIT
#include "candidate.h"
// Exercise the actual projected station, including workloop, timeout,
// public ticket lifetime, JOIN and delivery of a denial from REC.
static void replay_desktop(IOService &provider)
{
    host.key.boot=publishedStation.generation.boot;
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    now=100; radioStatus=YW_READY; radioFlags=YW_RADIO_ON;
    auto *c=new YudiWifiAbi;
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
    auto *s=static_cast<YudiStationProbe *>(c->child);
    assert(s && registeredBSD && !host.active);
    apple80211ScanRequest req{}; req.bytes[64]=1;
    auto scan=[&] {
        assert(!s->setWCL_SCAN_REQ(&req)); publish(1); fire(40);
        assert((events==std::vector<unsigned>{YW_RESULT,YW_DONE_EVENT}) && !doneStatus);
        events.clear();
    };
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    auto prompt=[&] {
        assert(!s->setWCL_ASSOCIATE(&ap) && !host.active && yd_live(pending));
        assert((!wakeMock || !wakeMock->delay) && !lastLink && !sent && events.empty());
        assert(s->setWCL_SCAN_REQ(&req)==kIOReturnBusy);
        yd_reply reply{};
        auto parse=[&](const char *bssid, int open=1, unsigned length=1) {
            return yd_candidate(&reply,pending,open,"y",length,
                                reinterpret_cast<const unsigned char *>(bssid),strlen(bssid));
        };
        assert(!parse("02:00:00:00:00") && !parse("02:00:00:00:00:00 ",1));
        assert(!parse("02x00:00:00:00:00") && !parse("02:00:00:00:00:0G"));
        assert(!parse("02:00:00:00:00:00",0) && !parse("02:00:00:00:00:00",1,33));
        assert(!parse("01:02:03:04:05:06") && !parse("00:00:00:00:00:00"));
        assert(!yd_live(reply.ticket));
        assert(parse("02:00:00:00:ab:CD") && reply.address[4]==0xab && reply.address[5]==0xcd);
        assert(parse("02:00:00:00:00:00"));
        return reply;
    };
    auto respond=[&](yd_reply *reply) {
        OSData d(reply); OSDictionary request(&d);
        return s->setProperties(&request);
    };
    auto ended=[&] {
        assert(!host.active && !yd_live(pending) && !lastLink && !sent);
        assert((events==std::vector<unsigned>{YW_ASSOC_DONE,YW_CONNECTED}));
        assert(wiredPoll() && !lane.reclaim()); lane.endPoll();
        events.clear();
    };
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady);
    scan();
    failPublish=true; assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnError);
    failPublish=false; assert(!yd_live(pending) && !host.active);
    auto old=prompt(); fire(250);
    assert(yd_same(pending,old.ticket) && !host.active);
    for (const char *key : {"console","consolesession","foreground"}) {
        deny=key;
        assert(respond(&old)==kIOReturnNotPrivileged && yd_same(old.ticket,pending));
    }
    deny=nullptr;
    {
        OSData d(&old); OSDictionary malformed(&d);
        d.n=63; assert(s->setProperties(&malformed)==kIOReturnBadArgument);
        d.n=64; malformed.count=2; assert(s->setProperties(&malformed)==kIOReturnBadArgument);
        assert(yd_same(old.ticket,pending) && !host.active);
    }
    old.action=YD_CANCEL; assert(!respond(&old)); ended();
    old.action=YD_CONFIRM;
    auto p=prompt();
    assert(respond(&old)==kIOReturnNotReady && yd_same(pending,p.ticket));
    ++p.address[1]; assert(respond(&p)==kIOReturnNotReady); ended();
    p=prompt(); p.name[31]=1; assert(respond(&p)==kIOReturnNotReady); ended();
    p=prompt(); p.name[0]='z'; assert(respond(&p)==kIOReturnNotReady); ended();
    p=prompt(); p.action=3; assert(respond(&p)==kIOReturnNotReady); ended();
    p=prompt(); assert(!s->setWCL_JOIN_ABORT(nullptr)); ended();
    assert(respond(&p)==kIOReturnNotReady);
    p=prompt(); ++b[540]; assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnBusy); --b[540];
    ended(); assert(respond(&p)==kIOReturnNotReady);
    p=prompt(); sleepTicks+=15000; fire(250); ended();
    assert(respond(&p)==kIOReturnNotReady);
    sleepTicks+=15000; assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady);
    scan(); p=prompt(); sleepTicks+=15000; assert(respond(&p)==kIOReturnTimeout); ended();
    p=prompt(); radioFlags|=YW_RADIO_ASSOC;
    assert(respond(&p)==kIOReturnNotReady); ended();
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnBusy); radioFlags=YW_RADIO_ON;
    scan(); p=prompt(); ++publishedStation.generation.serial;
    assert(respond(&p)==kIOReturnNotReady); ended(); --publishedStation.generation.serial;
    scan(); p=prompt(); assert(!respond(&p));
    assert(host.active==YW_JOIN && !yd_live(pending) && !lastLink);
    assert(host.target.name[0]=='y' && host.target.len==1 && host.target.addr[0]==2);
    assert(respond(&p)==kIOReturnNotReady && host.active==YW_JOIN);
    yw_receipt denied{host.key,YW_ERROR,0};
    assert(yw_complete(&host,&denied)); fire(40); ended();
    assert(s->setWCL_ASSOCIATE(&ap)==kIOReturnNotReady);
    scan(); prompt();
    assert(yudi_wifi_terminate_radio(c) && !host.active && !yd_live(pending));
    lane.close();
    std::puts("Desktop Wi-Fi PASS: real setProperties and WCL, rejected privilege/shape, no automatic request, explicit cancel, "
              "stale reply, AP/SSID mismatch, WCL abort/switch, sleep, expired scan, stale R2, "
              "single confirmed submission, host denial, teardown");
}
