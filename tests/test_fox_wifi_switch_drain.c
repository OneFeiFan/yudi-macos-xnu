// SPDX-License-Identifier: MIT
// No device, radio, socket, WPA process, actual lease or real network.
#define _GNU_SOURCE
#include <sys/socket.h>
#include <stdint.h>
#include <assert.h>
#include <string.h>
static int64_t clock_ms;
static const char *command_reply;
static int64_t now_ms(void) {return clock_ms;}
static unsigned failures, removals, opens, publications, schedules;
static ssize_t fake_recv(int fd,void *dst,size_t size,int flags)
{
    assert(fd==37 && command_reply && flags==MSG_TRUNC);
    size_t n=strlen(command_reply);
    assert(n<size); memcpy(dst,command_reply,n); command_reply=NULL;
    return (ssize_t)n;
}
static ssize_t fake_send(int fd,const void *src,size_t size,int flags)
{
    assert(fd==37 && src && flags==MSG_NOSIGNAL);
    return (ssize_t)size;
}
#define send fake_send
#define recv fake_recv
#include "session.inc"
#undef recv
#undef send

static struct yw_snapshot *current;
static struct yw_snapshot output;
static int publishing;
static struct yw_receipt ack;
static int busy_read, busy_write;
static int station_fd(int mode)
{
    assert(mode==O_RDONLY || mode==O_WRONLY);
    return 29;
}
static int station_close(int fd) {assert(fd==29);return 0;}
static ssize_t station_read(int fd,void *dst,size_t n)
{
    assert(fd==29 && n==sizeof(struct yw_job));
    if (busy_read || !slot.active || yw_is_ready(&slot)) {busy_read=0;errno=EAGAIN;return -1;}
    *(struct yw_job *)dst=(struct yw_job){slot.key,slot.active,slot.target,{0}};
    return (ssize_t)n;
}
static ssize_t station_write(int fd,void *src,size_t n)
{
    assert(fd==29 && n==sizeof output);
    if (busy_write) {busy_write=0;errno=EAGAIN;return -1;}
    assert(yw_bank_ok(src));
    if (!yw_can_publish(&slot,src)) {errno=ESTALE;return -1;}
    output=*(struct yw_snapshot *)src;
    slot.bank=&output; ++publications;
    return (ssize_t)n;
}
int yw_scan_open(struct yw_scan *s,struct yw_bss *out)
{
    assert(s==&operation && out);
    *s=(struct yw_scan){.fd=37,.phase=YW_START,.records=out,.until_ms=clock_ms+18000};
    ++opens;
    return 0;
}
void yw_scan_close(struct yw_scan *s) {s->fd=-1;}
static void yw_report_radio(struct wpa_global *g)
{
    assert(g);
    yw_owner_event(&sta);
    if (yw_dhcp.active && !yw_current_owner(&sta)) yw_lease_release();
    yw_permit_radio(&sta);
}
static unsigned lease_delay;
static unsigned yw_lease_turn(struct wpa_supplicant *s)
{
    assert(s==&sta);
    if (yw_dhcp.closing) {
        if (lease_delay) --lease_delay;
        else memset(&yw_dhcp,0,sizeof yw_dhcp);
    }
    return YW_ERROR;
}
static int yw_lease_start(const struct yw_job *j) {(void)j;abort();}
static void yw_cleanup_start(void) {abort();}
static void yw_publish_link(struct wpa_global *g,unsigned status) {(void)g;(void)status;abort();}
static int simulated_access(const char *p,int mode) {assert(!strcmp(p,"/dev/xnu-wifi") && mode==F_OK);return 0;}
static void eloop_unregister_read_sock(int fd) {assert(fd==37);}
static int eloop_register_timeout(int s,int us,void (*fn)(void *,void *),void *ctx,void *arg)
{
    assert(!s && us==500000 && fn && ctx && !arg); ++schedules;return 0;
}
static int eloop_register_read_sock(int fd,void (*fn)(int,void *,void *),void *ctx,void *arg)
{
    assert(fd==37 && fn && !ctx && !arg); return 0;
}
#define access simulated_access
#define yw_device station_fd
#define close station_close
#define read station_read
#define write station_write
#define os_zalloc(size) calloc(1,(size))
#define os_free free
#define answer current
#include "tick.inc"
#undef answer
#undef access
#undef yw_device
#undef close
#undef read
#undef write
#undef os_zalloc
#undef os_free
static void tick(void)
{
    static struct wpa_global g;
    clock_ms+=500; now=(unsigned)(clock_ms/1000);
    unsigned n=schedules;
    yw_tick(&g,NULL);
    assert(schedules==n+1);
}
static void input(const char *msg)
{
    assert(current && operation.fd==37);
    command_reply=msg;
    yw_input(37,NULL,NULL);
    assert(!command_reply);
}
static void complete(void)
{
    input("OK\n");
    input("<3>CTRL-EVENT-SCAN-RESULTS");
    input("id=0\nbssid=02:01:02:03:04:05\nfreq=2437\nbeacon_int=100\ncapabilities=1\n"
          "level=-45\nie=000474657374\nupdate_idx=4\n====\n"
          "id=1\nbssid=02:01:02:03:04:06\nfreq=2437\nbeacon_int=100\ncapabilities=1\n"
          "level=-47\nie=000474657374\nupdate_idx=4\n####\n");
}
static void use_results(void)
{
    assert(publications && yudi_wifi_next(&client)==YW_READY && client.total==2);
    assert(yudi_wifi_next(&client)==YW_READY && client.next==2);
    assert(yudi_wifi_stop(&client)==YW_READY);
}
static void expect_error(void)
{
    assert(yudi_wifi_next(&client)==YW_ERROR && client.total==0 && !current);
    assert(yudi_wifi_stop(&client)==YW_READY);
}
static void enter(unsigned stuck)
{
    init(); clock_ms=now*1000;
    scan();assert(submit(0,0));acknowledge();
    assert(yw_pair.phase==YS_LINKED);
    struct yw_depart q=yw_owner.grant;
    assert(yw_depart_request(&leave,&q,now,3)==YW_PENDING);
    tick(); assert(yw_owner.sent && !ackCount && yw_dhcp.closing);
    sta.wpa_state=WPA_DISCONNECTED; memset(sta.bssid,0,6);
    live.station=reported; live.radio.status=YW_READY; live.radio.value.flags=YW_RADIO_ON;
    failures=stuck;
    tick();
    assert(ackCount==1 && yw_pair.phase==YS_DRAIN && !yw_owner.owned && !yw_dhcp.key[0]);
    assert(!yw_depart_ack(&leave,&leave.ticket,now,3,&live));
    assert(yudi_wifi_begin(&client)==YW_PENDING);
}
static void select_b(void)
{
    use_results();
    assert(yw_once.pending && yw_once.scan==slot.key.serial);
    assert(!submit(1,1) && !slot.active && !conf.ssid);
    assert(submit(1,0) && profile.bssid[5]==6 && !yw_same(initialJoin,job.key));
    struct yw_receipt old={.key=initialJoin,.status=YW_READY};
    assert(!yw_complete(&slot,&old));
    acknowledge();
    assert(yw_pair.phase==YS_SPENT && yw_current_owner(&sta));
}
int main(int argc,char **argv)
{
    assert(argc==2);
    const char *name=argv[1];
    int baseline=!strncmp(name,"before-",7);
    int busy=!strcmp(name,"busy") || !strcmp(name,"before-busy") || !strcmp(name,"exhaust");
    int revoked=!strcmp(name,"revoke"), timeout=!strcmp(name,"timeout");
    enter(timeout ? 20 : busy ? 0 : 2);
    struct yw_key first=slot.key;
    tick();
    if (baseline) {
        assert(opens==1 && current);
        if (busy) {input("FAIL-BUSY\n");expect_error();}
        else {
            assert(yw_pair.phase==YS_DRAIN && yw_once.profile);
            complete(); use_results(); tick();
            assert(yw_pair.phase==YS_SECOND && !yw_once.scan && !submit(1,0) && !conf.ssid);
        }
    } else if (busy) {
        assert(opens==1 && current && yw_pair.phase==YS_SECOND);
        int64_t limit=operation.until_ms;
        for (int i=0;i<2;++i) {
            input("FAIL-BUSY\n");
            assert(!current && !publications && yudi_wifi_next(&client)==YW_PENDING);
            tick();assert(current && operation.until_ms==limit && yw_same(first,current->key));
        }
        if (!strcmp(name,"exhaust")) {
            input("FAIL-BUSY\n");expect_error();assert(!conf.ssid && yw_once.pending);
        } else {
            busy_write=1;complete();assert(publishing && !publications);
            tick();assert(publications==1 && opens==3);
            select_b();
        }
    } else {
        assert(!opens && !current && !yw_once.scan && !publications);
        assert(yudi_wifi_next(&client)==YW_PENDING);
        if (revoked) {
            puts("REVOKE");fflush(stdout);assert(getchar()=='\n');
            tick();expect_error();
            assert(!opens && !conf.ssid && yw_pair.phase==YS_SPENT);
        } else if (timeout) {
            for (int i=0;i<6;++i) tick();
            expect_error();
            assert(!opens && yw_pair.phase==YS_SPENT && !yw_once.pending && yw_pair.held<0);
            failures=0;tick();assert(!conf.ssid);
            assert(yudi_wifi_begin(&client)==YW_PENDING);tick();complete();use_results();
            assert(!submit(1,0) && !conf.ssid);
        } else {
            if (!strcmp(name,"cancel")) {
                assert(yudi_wifi_stop(&client)==YW_READY);
                tick();assert(!opens && !current && !slot.active && !conf.ssid);
                assert(yudi_wifi_begin(&client)==YW_PENDING && !yw_same(slot.key,first));
            }
            busy_read=1;tick();assert(!current && !opens);
            tick();assert(opens==1 && current && !yw_once.profile && yw_pair.phase==YS_SECOND);
            assert(yw_same(current->key,slot.key));
            complete();select_b();
        }
    }
    assert(!current && !publishing && !slot.active);
    ys_end();
    printf("PASS %s opens=%u publications=%u removals=%u ticks=%u\n",name,opens,publications,removals,schedules);
}
