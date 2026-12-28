// SPDX-License-Identifier: MIT
// Synthetic WPA object model. File ownership and flock use real private files.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/file.h>
#include <time.h>
#include <limits.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <string.h>
#include "scan.h"
#include "octets.inc"
#define YW_PERMIT_REPLAY 1
#define YW_PERMIT_UID getuid()
#define YW_PERMIT_GID getgid()
#define YW_PERMIT_DIR "."
#define YW_PERMIT_BOOT "boot"
#define YW_PERMIT_IFINDEX "ifindex"
#define WPA_KEY_MGMT_NONE 4
#define WPA_COMPLETED 9
#define WPA_DISCONNECTED 0
#define WPA_INACTIVE 2
static struct wpa_ssid {
    struct wpa_ssid *next; const char *id_str; int key_mgmt,bssid_set,disabled,id,temporary;
    size_t ssid_len; unsigned char *ssid,bssid[6];
} profile;
static struct wpa_config { struct wpa_ssid *ssid; } conf;
static struct wpa_supplicant {
    struct wpa_config *conf;
    struct wpa_ssid *current_ssid;
    int drv_priv,interface_removed,wpa_state,disconnected;
    unsigned bss_update_idx;
    unsigned char own_addr[6],bssid[6]; char ifname[6];
} sta;
static struct yw_station reported;
static struct yw_scan operation;
static struct yw_snapshot answer;
static struct yw_job job;
static unsigned now;
static int issuer=-1,force_error;
static uint64_t yw_seconds(void) {return now;}
static struct wpa_ssid *wpa_supplicant_add_network(struct wpa_supplicant *s)
{
    assert(!s->conf->ssid);
    profile=(struct wpa_ssid){.id=8,.disabled=1};
    return s->conf->ssid=&profile;
}
static struct wpa_ssid *wpa_config_get_network(struct wpa_config *c,int id)
{
    return c->ssid && c->ssid->id==id ? c->ssid : NULL;
}
static void wpa_supplicant_disable_network(struct wpa_supplicant *s,struct wpa_ssid *p)
{ assert(s->conf->ssid==p && p->temporary); p->disabled=1; s->current_ssid=NULL; }
static int wpa_supplicant_remove_network(struct wpa_supplicant *s,int id)
{
    assert(id==8 && s->conf->ssid && s->conf->ssid->temporary);
    s->conf->ssid=NULL; return 0;
}
static int wpa_config_set(struct wpa_ssid *p,const char *field,const char *v,int line)
{
    (void)line;
    if (force_error) return -1;
    if (!strcmp(field,"ssid")) {
        static uint8_t name[32]; p->ssid_len=strlen(v)/2;
        assert(!octets(v,name,p->ssid_len,0)); p->ssid=name;
    } else if (!strcmp(field,"bssid")) {
        assert(!octets(v,p->bssid,6,1)); p->bssid_set=1;
    } else if (!strcmp(field,"key_mgmt")) {
        assert(!strcmp(v,"NONE")); p->key_mgmt=WPA_KEY_MGMT_NONE;
    } else {
        assert(!strcmp(field,"id_str") && !strcmp(v,"\"yudi-optin\""));
        p->id_str="yudi-optin";
    }
    return 0;
}
#include "leave-radio.inc"
#include "permit.inc"
static const char *uuid="12345678-1234-1234-1234-123456789abc";
static void put(const char *path,const char *data)
{
    FILE *f=fopen(path,"w"); assert(f); assert(fprintf(f,"%s\n",data)>0); fclose(f);
}
static void start(unsigned boot,int lock)
{
    if (issuer>=0) close(issuer);
    now=120; force_error=0;
    assert(!conf.ssid && !yw_once.profile);
    sta=(struct wpa_supplicant){.drv_priv=1,.conf=&conf,.ifname="wlan0",.own_addr={2,0,0,0,0,1},
        .bss_update_idx=4};
    reported=(struct yw_station){.generation={boot,3},.addr={2,0,0,0,0,1}};
    job=(struct yw_job){.operation=YW_JOIN,.key={boot,7},.target={{2,0,0,0,0,2},3,"lab"}};
    operation.skipped=0; answer.key=(struct yw_key){boot,6}; answer.status=YW_READY; answer.count=1;
    answer.records[0]=(struct yw_bss){.addr={2,0,0,0,0,2},.name_len=3,.name="lab",
        .ie_len=5,.ie={0,3,'l','a','b'},.capabilities=1,.mhz=2437,.dbm=-45,.update=4};
    put("boot",uuid); put("ifindex","7");
    issuer=open("allow-once",O_RDWR|O_CREAT|O_TRUNC,0600); assert(issuer>=0);
    if (lock) assert(!flock(issuer,LOCK_EX|LOCK_NB));
    assert(dprintf(issuer,"YWA1 %s 100 300 7 020000000001 020000000002 6c6162\n",uuid)>0);
}
static void claim(int valid)
{
    yw_permit_radio(&sta);
    assert(yw_once.pending==valid && access("allow-once",F_OK));
    assert(valid==(yw_author_fd>=0));
}
static void create(int allowed)
{
    yw_permit_join(&sta,&job);
    assert(!yw_once.pending && yw_author_fd<0 && yw_once.profile==allowed);
    if (allowed) {
        assert(profile.disabled==1 && profile.temporary && yw_profile(&profile,&job.target));
        yw_prepare_owner(&sta,&job);
        assert(yw_same(yw_owner.grant.join,job.key));
    }
}
static void menu(int accept)
{
    put("boot","00000000-0000-4000-8000-000000000001");
    put("ifindex","7");
    now=134;
    sta=(struct wpa_supplicant){.drv_priv=1,.conf=&conf,.ifname="wlan0",
        .own_addr={2,17,34,51,68,85},.bss_update_idx=4};
    reported=(struct yw_station){.generation={7,3},.addr={2,17,34,51,68,85}};
    job=(struct yw_job){.operation=YW_JOIN,.key={7,7},.target={{2,1,2,3,4,5},4,"test"}};
    answer.key=(struct yw_key){7,6}; answer.status=YW_READY; answer.count=1;
    answer.records[0]=(struct yw_bss){.addr={2,1,2,3,4,5},.name_len=4,.name="test",
        .ie_len=6,.ie={0,4,'t','e','s','t'},.capabilities=1,.mhz=2437,.dbm=-45,.update=4};
    claim(1);
    assert(!conf.ssid);
    yw_permit_scan(&answer);
    assert(!conf.ssid);
    puts("CLAIMED"); fflush(stdout);
    assert(getchar()=='\n');
    create(accept);
    yw_lose_selection(&sta);
    yw_reap_selection(&sta);
    assert(!conf.ssid);
    create(0);
}

// The actual guest iterator and host request slot run in one process here.
// Substitute only transport. The real radio and WCL events remain untested.
#include "wcl-scan.h"
#include "scan-slot.h"
static struct yw_slot slot;
unsigned yudi_wifi_query(struct yw_query *q,unsigned op,unsigned index)
{
    q->operation=op;
    q->index=index;
    yw_query_slot(&slot,q);
    return q->status;
}
static void request_sequence(void)
{
    start(32,1); claim(1);
    struct yw_client client={0};
    slot=(struct yw_slot){.key={32,5}};
    answer.count=2;
    answer.records[1]=answer.records[0];
    answer.records[1].addr[5]=3; // same name, different access point
    for (int pass=0;pass<2;pass++) {
        assert(yudi_wifi_begin(&client)==YW_PENDING);
        slot.bank=NULL;
        answer.key=slot.key;
        assert(yw_can_publish(&slot,&answer) && yw_bank_ok(&answer));
        slot.bank=&answer;
        yw_permit_scan(&answer);
        assert(yudi_wifi_next(&client)==YW_READY && client.total==2);
        assert(yudi_wifi_next(&client)==YW_READY && client.next==2);
        assert(yudi_wifi_stop(&client)==YW_READY);
        unsigned char wcl[YW_ASSOC_PREFIX]={0};
        wcl[16]=wcl[532]=1; wcl[28]=3;
        memcpy(wcl+32,"lab",3);
        memcpy(wcl+540,answer.records[1-pass].addr,6);
        struct yw_target target;
        assert(!yw_open_target(wcl,sizeof wcl,&target));
        assert(yudi_wifi_join(&client,&target)==YW_PENDING);
        job=(struct yw_job){.key=slot.key,.operation=YW_JOIN,.target=slot.target};
        yw_permit_join(&sta,&job);
        assert(yw_once.pending==!pass && yw_once.profile==pass);
        assert(!yw_once.scan && !!conf.ssid==pass);
        // Never simulate association success. End both jobs before DHCP.
        struct yw_receipt denial={.key=job.key,.status=YW_ERROR};
        assert(yw_complete(&slot,&denial));
        assert(yudi_wifi_next(&client)==YW_ERROR);
        assert(yudi_wifi_stop(&client)==YW_READY);
        assert(yudi_wifi_join(&client,&target)==YW_STALE);
    }
    yw_lose_selection(&sta);
    yw_reap_selection(&sta);
    assert(!conf.ssid && !yw_once.pending);
    puts("PASS WCL -> scan client -> slot -> WPA, same SSID wrong BSSID then rescan, no stale JOIN");
}

int main(int argc,char **argv)
{
    umask(077);
    if (argc>1) { menu(!strcmp(argv[1],"live")); return 0; }
    request_sequence();
    start(1,0); claim(0);
    start(2,1); now=300; claim(0);
    start(3,1); put("boot","wrong"); claim(0);
    start(4,1); put("ifindex","8"); claim(0);
    start(5,1); reported.addr[4]=1; claim(0);
    start(6,1); assert(!fchmod(issuer,0644)); claim(0);
    start(7,1); assert(dprintf(issuer,"extra\n")>0); claim(0);
    start(8,1); claim(1); yw_permit_scan(&answer); assert(!flock(issuer,LOCK_UN)); create(0);
    start(9,1); claim(1); create(0);
    start(10,1); claim(1); answer.records[0].capabilities|=16; yw_permit_scan(&answer); create(0);
    start(11,1); claim(1); answer.records[0].ie_len=7; answer.records[0].ie[5]=48; yw_permit_scan(&answer); create(0);
    start(12,1); claim(1); answer.count=2; answer.records[1]=answer.records[0]; yw_permit_scan(&answer); create(0);
    start(13,1); claim(1); operation.skipped=1; yw_permit_scan(&answer); create(0);
    start(14,1); claim(1); yw_permit_scan(&answer); job.target.addr[5]++;
    yw_permit_join(&sta,&job);
    assert(yw_once.pending && yw_author_fd>=0 && !conf.ssid && !yw_once.scan);
    job.target.addr[5]--; create(0); // replay without a fresh scan
    start(15,1); claim(1); yw_permit_scan(&answer); job.target.name[0]++; create(0);
    start(16,1); claim(1); yw_permit_scan(&answer); job.key.serial++; create(0);
    start(17,1); claim(1); yw_permit_scan(&answer); sta.bss_update_idx++; create(0);
    start(18,1); claim(1); yw_permit_scan(&answer); now+=31; create(0);
    start(19,1); claim(1); yw_permit_scan(&answer); reported.generation.serial++; create(0);
    start(20,1); claim(1); yw_permit_scan(&answer); force_error=1; create(0);
    start(21,1); claim(1); yw_permit_scan(&answer); create(1);
    profile.disabled=0; sta.current_ssid=&profile; sta.wpa_state=WPA_COMPLETED;
    memcpy(sta.bssid,profile.bssid,6);
    struct yw_receipt ack={.status=YW_READY,.key=job.key};
    yw_confirm_owner(&sta,&ack,1); assert(yw_owner.owned);
    yw_owner_event(&sta); yw_once.admitted=1;
    assert(yw_disconnect_once(&sta,&yw_owner.grant)==YW_PENDING);
    sta.wpa_state=WPA_DISCONNECTED; yw_permit_radio(&sta); yw_reap_selection(&sta);
    assert(!conf.ssid && !yw_once.profile);
    create(0);
    start(21,1); yw_permit_radio(&sta); assert(!yw_once.pending); unlink("allow-once");
    start(22,1); claim(1); yw_permit_scan(&answer); create(1);
    yw_lose_selection(&sta); yw_reap_selection(&sta); assert(!conf.ssid);
    start(24,1); claim(1); yw_permit_scan(&answer);
    uint64_t expiry=yw_once.expires;
    for (unsigned i=0;i<2;i++) {
        job.target.addr[5]++;
        if (i) job.target.name[0]++;
        yw_permit_join(&sta,&job);
        assert(yw_once.pending && !yw_once.profile && yw_author_live() &&
               !yw_once.scan && !conf.ssid && yw_once.expires==expiry);
        job.target.addr[5]--;
        if (i) job.target.name[0]--;
        answer.key.serial+=2; job.key.serial+=2;
        answer.records[0].update=++sta.bss_update_idx;
        now++;
        yw_permit_scan(&answer);
    }
    create(1);
    yw_lose_selection(&sta); yw_reap_selection(&sta); create(0);
    for (int n=0;n<3;n++) {
        start(25+n,1); claim(1); yw_permit_scan(&answer);
        job.target.addr[5]++;
        yw_permit_join(&sta,&job); assert(yw_once.pending && !conf.ssid);
        job.target.addr[5]--; answer.key.serial+=2; job.key.serial+=2;
        if (!n) assert(!flock(issuer,LOCK_UN));
        if (n==1) now=yw_once.expires;
        if (n==2) reported.generation.serial++;
        yw_permit_scan(&answer); create(0);
    }
    puts("PASS foreign BSSID isolated, fresh scan needed, original lock, expiry and station enforced");
    start(23,1); claim(1); yw_permit_scan(&answer);
    profile.temporary=0; conf.ssid=&profile; create(0);
    yw_prepare_owner(&sta,&job); yw_lose_selection(&sta); yw_reap_selection(&sta);
    assert(conf.ssid==&profile && yw_owner.grant.join.boot==23);
    close(issuer);
    puts("PASS lease owner grant, LEAVE, replay, stale/foreign choices, radio restart and manual profile");
}
