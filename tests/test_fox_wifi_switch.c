// SPDX-License-Identifier: MIT
// Model the lower station, clock and DHCP state only. Reuse the actual
// menu lock, association client/slot, approval, profile and LEAVE handling.
#include "fixture.inc"
#include "candidate.h"
#include "session.h"

static struct yw_client client;
static struct yw_depart_slot leave;
static struct yw_station_query live;
static struct yd_ticket firstTicket;
static struct yw_key initialJoin;
static int ackCount;

static void yw_lease_release(void) { if(!yw_dhcp.key[0]) return; yw_dhcp.active=0; yw_dhcp.closing=1; }
struct wpa_global { int unused; };
static struct wpa_supplicant *wpa_supplicant_get_iface(struct wpa_global *g,const char *name)
{
    (void)g;
    assert(!strcmp(name,"wlan0"));
    return &sta;
}
static int yw_device(int mode) { assert(mode==O_RDWR);return 123; }
static int mockclose(int fd) { assert(fd==123);return 0; }
static ssize_t mockread(int fd,void *p,size_t n)
{
    assert(fd==123 && n==sizeof leave.ticket);
    if (leave.ticket.status!=YW_PENDING) return -1;
    memcpy(p,&leave.ticket,n);
    return n;
}
static ssize_t mockwrite(int fd,const void *p,size_t n)
{
    assert(fd==123 && n==sizeof leave.ticket);
    if (!yw_depart_ack(&leave,p,now,3,&live)) return -1;
    ++ackCount;
    return n;
}
#define read mockread
#define write mockwrite
#define close mockclose
#include "leave-producer.inc"
#undef read
#undef write
#undef close

static void init(void)
{
    put("boot","00000000-0000-4000-8000-000000000001");
    put("ifindex","7");
    now=145;
    sta=(struct wpa_supplicant){.drv_priv=1,.conf=&conf,.ifname="wlan0",
        .own_addr={2,17,34,51,68,85},.bss_update_idx=4};
    reported=(struct yw_station){.generation={7,3},.addr={2,17,34,51,68,85}};
    slot=(struct yw_slot){.key={7,5}};
    answer.status=YW_READY; answer.count=2;
    answer.records[0]=(struct yw_bss){.addr={2,1,2,3,4,5},.name_len=4,.name="test",
        .ie_len=6,.ie={0,4,'t','e','s','t'},.capabilities=1,.mhz=2437,.dbm=-45,.update=4};
    answer.records[1]=answer.records[0];
    answer.records[1].addr[5]=6;
    claim(1);
    assert(!conf.ssid && !slot.active);
}

static void scan(void)
{
    assert(yudi_wifi_begin(&client)==YW_PENDING);
    struct yw_job q={.operation=YW_BEGIN,.key=slot.key};
    ys_begin(&q);
    slot.bank=NULL;
    answer.key=slot.key;
    assert(yw_can_publish(&slot,&answer) && yw_bank_ok(&answer));
    slot.bank=&answer;
    yw_permit_scan(&answer);
    assert(yudi_wifi_next(&client)==YW_READY && client.total==2);
    assert(yudi_wifi_next(&client)==YW_READY && client.next==2);
    assert(yudi_wifi_stop(&client)==YW_READY);
}

static int submit(unsigned index,int stale)
{
    struct yd_ticket current={30,slot.key.serial,YD_ABI,0};
    unsigned char wcl[YW_ASSOC_PREFIX]={0};
    wcl[16]=wcl[532]=1; wcl[28]=4;
    memcpy(wcl+32,"test",4);
    memcpy(wcl+540,answer.records[index].addr,6);
    struct yw_target target;
    assert(!yw_open_target(wcl,sizeof wcl,&target));
    struct yd_reply approval;
    const char *addr=index ? "02:01:02:03:04:06" : "02:01:02:03:04:05";
    assert(yd_candidate(&approval,stale?firstTicket:current,1,"test",4,(const unsigned char *)addr,17));
    if (ui_final(ui_guard(1,1,current,current,10),1,1,current,&approval)!=UI_REVIEW) return 0;
    assert(yd_same(current,approval.ticket) && !memcmp(approval.address,target.addr,6) &&
           approval.length==target.len && !memcmp(approval.name,target.name,32));
    assert(yudi_wifi_join(&client,&target)==YW_PENDING);
    job=(struct yw_job){.operation=YW_JOIN,.key=slot.key,.target=slot.target};
    yw_permit_join(&sta,&job);
    if (!yw_once.profile) {
        struct yw_receipt no={.key=slot.key,.status=YW_ERROR};
        assert(yw_complete(&slot,&no));
        assert(yudi_wifi_next(&client)==YW_ERROR);
        assert(yudi_wifi_stop(&client)==YW_READY);
        return 0;
    }
    if (!index) { firstTicket=current; initialJoin=job.key; }
    assert(profile.disabled==1 && profile.temporary && yw_profile(&profile,&job.target));
    yw_prepare_owner(&sta,&job);
    assert(yw_same(yw_owner.grant.join,job.key));
    return 1;
}

static void acknowledge(void)
{
    // Synthetic WPA/DHCP success, followed by the real slot and owner checks.
    sta.wpa_state=WPA_COMPLETED;
    sta.current_ssid=&profile;
    profile.disabled=0;
    memcpy(sta.bssid,profile.bssid,6);
    yw_dhcp.key[0]='1';yw_dhcp.active=1;
    struct yw_receipt reply={.key=slot.key,.status=YW_READY};
    assert(yw_complete(&slot,&reply));
    yw_confirm_owner(&sta,&reply,1);
    assert(yw_owner.owned);
    yw_once.admitted=1;
    ys_admitted();
    yw_depart_admit(&leave,slot.key,&reported);
    assert(yudi_wifi_next(&client)==YW_READY);
    assert(yudi_wifi_stop(&client)==YW_READY);
}

static void disconnect(void)
{
    struct yw_depart correct=yw_owner.grant;
    struct yw_depart stale=correct;
    ++stale.join.serial;
    assert(yw_depart_request(&leave,&stale,now,3)==YW_STALE);
    assert(!yw_depart_turn(NULL) && !profile.disabled);
    assert(yw_depart_request(&leave,&correct,now,3)==YW_PENDING);
    assert(yw_depart_turn(NULL) && yw_owner.sent && !ackCount);
    assert(!sta.current_ssid && profile.disabled);
    live.station=reported;
    live.radio.status=YW_READY;
    live.radio.value.flags=YW_RADIO_ON|YW_RADIO_ASSOC;
    sta.wpa_state=WPA_DISCONNECTED;
    memset(sta.bssid,0,6);
    assert(yw_dhcp.closing && !yw_dhcp.active);
    yw_owner_event(&sta);yw_permit_radio(&sta);
    assert(yw_once.retire && !yw_once.pending);
    ys_turn(&sta,1);
    assert(yw_depart_turn(NULL) && !ackCount && yw_pair.phase==YS_LINKED);
    memset(&yw_dhcp,0,sizeof yw_dhcp);
    assert(yw_depart_turn(NULL) && !ackCount && yw_pair.phase==YS_LINKED);
    live.radio.value.flags=YW_RADIO_ON;
    assert(yw_depart_turn(NULL) && ackCount==1 && yw_pair.phase==YS_DRAIN);
    ys_turn(&sta,1);
    assert(!yw_once.pending && !yw_owner.owned);
    scan(); // A completed LEAVE alone cannot authorize a scan for B.
    assert(!yw_once.scan);
    yw_reap_selection(&sta);
    assert(!conf.ssid && !yw_once.pending && yw_pair.phase==YS_DRAIN);
}

int main(int argc,char **argv)
{
    assert(argc==2);
    init();
    if (!strcmp(argv[1],"single")) {
        assert(yw_pair.phase==YS_NONE);
        scan();assert(submit(0,0));
        assert(yw_author_fd==-1 && yw_pair.phase==YS_NONE);
        return 0;
    }
    assert(yw_pair.phase==YS_FIRST);
    scan();assert(!submit(1,0) && !conf.ssid && yw_once.pending);
    scan();assert(submit(0,0));
    assert(yw_pair.phase==YS_TRYING && yw_pair.held>=0 && yw_author_fd==-1);
    if (!strcmp(argv[1],"denied")) {
        yw_lose_selection(&sta);yw_reap_selection(&sta);ys_turn(&sta,1);
        assert(yw_pair.phase==YS_SPENT && !conf.ssid);
        return 0;
    }
    acknowledge();
    assert(yw_pair.phase==YS_LINKED);
    if (!strcmp(argv[1],"loss")) {
        sta.wpa_state=WPA_DISCONNECTED;
        yw_owner_event(&sta);ys_turn(&sta,1);
        assert(yw_pair.phase==YS_SPENT && !yw_once.pending);
        return 0;
    }
    if (!strcmp(argv[1],"lease-loss")) {
        // The supervisor can take this path on expired DHCP even without LEAVE.
        assert(yw_disconnect_once(&sta,&yw_owner.grant)==YW_PENDING);
        assert(yw_owner.sent && !yw_pair.explicit_leave);
        ys_turn(&sta,1);
        assert(yw_pair.phase==YS_SPENT && !yw_once.pending);
        return 0;
    }
    if (!strcmp(argv[1],"cancel")) {
        puts("REVOKE");fflush(stdout);assert(getchar()=='\n');
        ys_turn(&sta,1);
        assert(yw_pair.phase==YS_SPENT && yw_current_owner(&sta) && !yw_once.pending);
        return 0;
    }
    disconnect();
    if (!strcmp(argv[1],"expired")) now=430;
    if (!strcmp(argv[1],"radio")) ++reported.generation.serial;
    if (!strcmp(argv[1],"ifindex")) put("ifindex","8");
    ys_turn(&sta,strcmp(argv[1],"unload")!=0);
    if (strcmp(argv[1],"switch")) {
        assert(yw_pair.phase==YS_SPENT && !yw_once.pending && yw_pair.held==-1);
        return 0;
    }
    assert(yw_pair.phase==YS_SECOND && yw_once.pending && !yw_once.scan && !conf.ssid);
    yw_permit_scan(&answer);
    assert(!yw_once.scan && !submit(1,0) && !conf.ssid && yw_once.pending);
    // A stale WCL confirmation or previous host key can never authorize B.
    scan();assert(!submit(1,1) && !slot.active);
    struct yw_job old=job; old.key=initialJoin;
    yw_permit_join(&sta,&old); assert(yw_once.pending && !conf.ssid);
    assert(submit(1,0));
    assert(yw_pair.phase==YS_SPENT && yw_pair.held==-1 && !yw_once.pending);
    assert(profile.bssid[5]==6 && !yw_same(initialJoin,job.key));
    struct yw_receipt oldack={.key=initialJoin,.status=YW_READY};
    assert(!yw_complete(&slot,&oldack));
    acknowledge();
    assert(yw_pair.phase==YS_SPENT && yw_current_owner(&sta));
    ys_end();
    puts("PASS A -> LEAVE -> DHCP drain -> unassociated R2 -> new scan -> B");
}
