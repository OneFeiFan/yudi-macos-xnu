// SPDX-License-Identifier: MIT
// In-process WIFI-8 replay. No file descriptors, radios or device calls.
struct wpa_ssid {
    const char *id_str;
    unsigned key_mgmt;
    int bssid_set;
    unsigned char *ssid;
    unsigned ssid_len;
    unsigned char bssid[6];
    int id, disabled;
    wpa_ssid *next;
};
struct wpa_config { wpa_ssid *ssid; };
enum { WPA_KEY_MGMT_NONE=1, WPA_COMPLETED=9, WPA_INACTIVE=2, WPA_DISCONNECTED=0 };
struct wpa_supplicant {
    wpa_config *conf;
    wpa_ssid *current_ssid;
    unsigned char own_addr[6], bssid[6];
    const char *ifname;
    bool disconnected, drv_priv, interface_removed;
    int wpa_state;
};
static yw_station reported;
static void wpa_supplicant_disable_network(wpa_supplicant *,wpa_ssid *);
#include "leave-radio.inc"
static yw_depart_slot departureSlot;
static unsigned disableCalls;
static bool supported;
static void wpa_supplicant_disable_network(wpa_supplicant *s,wpa_ssid *ap)
{
    assert(s && ap && ap==s->current_ssid && !ap->disabled);
    ++disableCalls;
    // Synchronous state notification and duplicate operation. Never recurse.
    yw_owner_event(s);
    assert(yw_disconnect_once(s,&departureSlot.ticket)==YW_PENDING);
    ap->disabled=1;
}
extern "C" unsigned yudi_wifi_depart(const yw_depart *q)
{
    return supported ? yw_depart_request(&departureSlot,q,mach_continuous_time(),3000) : 0;
}

static void replay_depart(IOService &provider)
{
    // Start as a new IOResources match, not a test-only manual registration.
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC; receiveCount=0; events.clear();
    supported=true; reported=publishedStation;
    auto *c=new YudiWifiAbi;
    assert(c->init(nullptr) && c->attach(resources) && c->start(resources));
    auto *s=static_cast<YudiStationProbe *>(c->child);
    apple80211AssocCandidates ap{};
    auto *b=ap.bytes; b[16]=1; b[28]=1; b[32]='y'; b[532]=1; b[540]=2;
    unsigned char name[]={'y'};
    wpa_ssid profile{"yudi-optin",WPA_KEY_MGMT_NONE,1,name,1,{2},7,1,nullptr};
    wpa_config config{&profile};
    wpa_supplicant sta{&config,nullptr,{},{}, "wlan0",false,true,false,WPA_DISCONNECTED};
    memcpy(sta.own_addr,reported.addr,6);
    auto enter=[&](bool already){
        radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC;
        apple80211ScanRequest req{}; req.bytes[64]=1;
        assert(!s->setWCL_SCAN_REQ(&req)); publish(1); fire(40);
        assert(events.back()==YW_DONE_EVENT && !doneStatus); events.clear();
        assert(!s->setWCL_ASSOCIATE(&ap));
        yw_job chosen{host.key,YW_JOIN,host.target,{}};
        profile.disabled=already ? 0 : 1;
        sta.current_ssid=already ? &profile : nullptr;
        sta.wpa_state=already ? WPA_COMPLETED : WPA_DISCONNECTED;
        memset(sta.bssid,0,6); if (already) memcpy(sta.bssid,profile.bssid,6);
        yw_prepare_owner(&sta,&chosen);
        sta.current_ssid=&profile; profile.disabled=0; sta.wpa_state=WPA_COMPLETED;
        memcpy(sta.bssid,profile.bssid,6);
        yw_receipt ack{host.key,YW_READY,0};
        assert(yw_complete(&host,&ack));
        yw_depart_admit(&departureSlot,ack.key,&reported);
        yw_confirm_owner(&sta,&ack,1);
        assert(yw_owner.owned==!already);
        fire(40); assert(lastLink && !wiredPoll());
        events.clear();
    };
    auto leave=[&]{ return s->setWCL_LEAVE_NETWORK(nullptr); };
    auto begin=[&]{
        assert(leave()==kIOReturnBusy && !lastLink && !registeredBSD && wakeMock->delay==100);
        assert(events==std::vector<unsigned>{YW_LINK_STATUS}); events.clear();
        assert(leave()==kIOReturnBusy && events.empty());
        wiredDrain(); assert(wiredPoll()); lane.endPoll();
        return departureSlot.ticket;
    };
    auto tick=[&]{
        assert(wakeMock && wakeMock->delay==100); now+=100; wakeMock->delay=0;
        wakeMock->fn(wakeMock->target,wakeMock);
    };
    yw_station_query live{{YW_STATION_ABI,YW_READY,{YW_RADIO_ON|YW_RADIO_ASSOC,0,0}},reported};
    auto publishAck=[&](yw_depart q,unsigned result) {
        q.status=result;
        return yw_depart_ack(&departureSlot,&q,mach_continuous_time(),3000,&live);
    };
    enter(false);
    auto first=begin();
    auto wrong=first; ++wrong.join.boot;
    assert(yudi_wifi_depart(&wrong)==YW_STALE && yw_disconnect_once(&sta,&wrong)==YW_ERROR);
    wrong=first; ++wrong.station.generation.serial;
    assert(yudi_wifi_depart(&wrong)==YW_STALE && yw_disconnect_once(&sta,&wrong)==YW_ERROR);
    assert(!disableCalls && yw_disconnect_once(&sta,&first)==YW_PENDING && disableCalls==1);
    assert(!publishAck(first,YW_READY)); // R2 still associated
    tick(); assert(leave()==kIOReturnBusy);
    sta.current_ssid=nullptr; sta.wpa_state=WPA_DISCONNECTED;
    assert(yw_disconnect_once(&sta,&first)==YW_READY && disableCalls==1);
    live.radio.value.flags=YW_RADIO_ON;
    assert(publishAck(first,YW_READY) && !publishAck(first,YW_READY));
    tick(); assert(!leave() && !wakeMock->delay && !events.size());

    enter(true); auto old=begin();
    assert(!publishAck(first,YW_ERROR) && yw_disconnect_once(&sta,&old)==YW_ERROR);
    assert(publishAck(old,YW_ERROR)); tick(); assert(leave()==kIOReturnError && disableCalls==1);
    enter(false); auto changed=begin();
    sta.bssid[5]=8; yw_owner_event(&sta); sta.bssid[5]=0;
    assert(yw_disconnect_once(&sta,&changed)==YW_ERROR && disableCalls==1);
    assert(publishAck(changed,YW_ERROR)); tick(); assert(leave()==kIOReturnError);

    enter(false); auto timed=begin();
    sleepTicks+=3001; tick();
    assert(!wakeMock->delay && leave()==kIOReturnError && !publishAck(timed,YW_READY));
    enter(false);
    assert(yudi_wifi_depart(&timed)==YW_STALE && !publishAck(timed,YW_ERROR));
    auto newer=begin();
    assert(!yw_depart_same(&timed,&newer));
    assert(yw_disconnect_once(&sta,&timed)==YW_ERROR && disableCalls==1);
    assert(yudi_wifi_terminate_radio(c) && !registeredBSD && !wakeMock && activeQueues.empty());
    lane.close();
    std::puts("WIFI-8 PASS: true WCL leave, existing host AP untouched, exact ownership, duplicate and late reply, generation change, continuous timeout, en0 return");
}
