// SPDX-License-Identifier: MIT
// Reuse the switch fixture's private filesystem and WPA model. The real
// menu writer is running in a different process. No device descriptors.
static unsigned removals, failures;
#define yudi_wifi_query unused_fixture_query
#include "session.inc"
#undef yudi_wifi_query

void rec_begin(struct yw_station *station)
{
    init();
    assert(yw_pair.phase==YS_FIRST);
    *station=reported;
}

void rec_scan(struct yw_snapshot *bank)
{
    struct yw_job begin={.operation=YW_BEGIN,.key=bank->key};
    ys_begin(&begin);
    answer.key=bank->key;
    ++sta.bss_update_idx;
    for (unsigned i=0;i<answer.count;i++) answer.records[i].update=sta.bss_update_idx;
    yw_once.seen=++now; // time of synthetic radio scan completion
    assert(yw_bank_ok(&answer));
    yw_permit_scan(&answer);
    *bank=answer;
}

void rec_join(struct yw_key key,const struct yw_target *target,struct yw_receipt *reply)
{
    job=(struct yw_job){.operation=YW_JOIN,.key=key,.target=*target};
    yw_permit_join(&sta,&job);
    assert(yw_once.profile && profile.disabled && profile.temporary && yw_profile(&profile,target));
    yw_prepare_owner(&sta,&job);
    assert(yw_same(yw_owner.grant.join,key));
    // Synthetic lower-layer success. The lease supervisor and error paths
    // are driven separately by the workday suite against a fake /proc.
    profile.disabled=0;
    sta.wpa_state=WPA_COMPLETED;
    sta.current_ssid=&profile;
    memcpy(sta.bssid,profile.bssid,6);
    yw_dhcp.key[0]='1';
    yw_dhcp.active=1;
    *reply=(struct yw_receipt){.key=key,.status=YW_READY};
}

void rec_admitted(const struct yw_receipt *reply)
{
    yw_confirm_owner(&sta,reply,1);
    assert(yw_owner.owned);
    yw_once.admitted=1;
    ys_admitted();
    yw_depart_admit(&leave,reply->key,&reported);
}

void rec_depart(struct yw_depart *request)
{
    int prior=ackCount;
    assert(yw_depart_same(request,&yw_owner.grant));
    assert(yw_depart_request(&leave,request,now,3)==YW_PENDING);
    assert(yw_depart_turn(NULL) && yw_owner.sent && ackCount==prior);
    assert(!sta.current_ssid && profile.disabled && yw_dhcp.closing);
    sta.wpa_state=WPA_DISCONNECTED;
    memset(sta.bssid,0,6);
    live.station=reported;
    live.radio.status=YW_READY;
    live.radio.value.flags=YW_RADIO_ON;
    yw_owner_event(&sta);
    yw_permit_radio(&sta);
    memset(&yw_dhcp,0,sizeof yw_dhcp);
    assert(yw_depart_turn(NULL) && ackCount==prior+1);
    *request=leave.ticket;
    assert(request->status==YW_READY);
    yw_reap_selection(&sta);
    ys_turn(&sta,1);
    assert(!conf.ssid && !yw_owner.owned && removals==(unsigned)ackCount);
    assert(ackCount==1 ? yw_pair.phase==YS_SECOND : yw_pair.phase==YS_SPENT);
}
