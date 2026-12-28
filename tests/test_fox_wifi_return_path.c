// SPDX-License-Identifier: MIT
// Only the private test directory's files and advisory locks are real.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <net/if.h>
#include <net/route.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <signal.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "leave-slot.h"
#include "scan-slot.h"

static struct wpa_supplicant { int interface_removed; } sta;
static struct wpa_global { int unused; } world;
static struct yw_station reported;
static struct { struct yw_depart grant; int owned,sent; } yw_owner;
static struct { int admitted,profile; } yw_once;
static struct yw_slot slot;
static int ticks, enabled=1, notified, disabled, child=1, cleaned, busy;
static char fault[24];
static int yw_current_owner(const struct wpa_supplicant *s) { return s==&sta && enabled; }
static int yw_disconnect_once(struct wpa_supplicant *s,const struct yw_depart *grant)
{
    assert(yw_current_owner(s) && grant==&yw_owner.grant && !yw_owner.sent);
    ++disabled; yw_owner.sent=1;
    return YW_PENDING;
}
static void yw_confirm_owner(struct wpa_supplicant *s,const struct yw_receipt *ack,int accepted)
{
    assert(accepted && s==&sta);
    yw_owner.owned=ack->status==YW_READY;
}
static void ys_admitted(void) { assert(yw_owner.owned); }
static void yw_lose_selection(struct wpa_supplicant *s) { assert(s==&sta); }
static void yw_reap_selection(struct wpa_supplicant *s) { assert(s==&sta); }
static pid_t yw_join_open(const struct yw_target *t,const char *script,const char *key,int *handle)
{
    assert(t && script && strlen(key)==32);
    *handle=open(".",O_RDONLY|O_DIRECTORY); assert(*handle>=0); return 71;
}
static int fake_wait(pid_t p,int *status)
{
    assert(p==71 || p==72);
    *status=0;
    return p==71 && child ? 0 : p;
}
static int fake_clock(clockid_t id,struct timespec *t)
{
    assert(id==CLOCK_BOOTTIME); t->tv_sec=ticks; return 0;
}
static struct wpa_supplicant *wpa_supplicant_get_iface(struct wpa_global *ctx,const char *name)
{
    assert(ctx==&world && !strcmp(name,"wlan0")); return &sta;
}
static ssize_t reply(int fd, const struct yw_receipt *r, size_t len)
{
    assert(fd>=0 && len==sizeof *r);
    if (busy) { busy=0; errno=EAGAIN; return -1; }
    assert(yw_complete(&slot,r));
    return len;
}
#ifdef CHECK_PATH
static int fake_ioctl(int fd,unsigned long cmd,struct ifreq *req)
{
    assert(fd>=0);
    if (cmd==SIOCGIFFLAGS) {
        assert(!strcmp(req->ifr_name,"xnu0"));
        req->ifr_flags=!strcmp(fault,"down")?0:IFF_UP;
        return 0;
    }
    assert(!strcmp(req->ifr_name,"wlan0:y0000000a"));
    if (!strcmp(fault,"label")) return -1;
    struct sockaddr_in sin={.sin_family=AF_INET};
    if (cmd==SIOCGIFNETMASK)
        sin.sin_addr.s_addr=htonl(!strcmp(fault,"mask") ? 0xffff0000u : 0xffffff00u);
    else {
        assert(cmd==SIOCGIFADDR);
        const char *ip=!strcmp(fault,"ip")?"10.0.0.9":!strcmp(fault,"renew")?"10.0.0.12":"10.0.0.10";
        assert(inet_pton(AF_INET,ip,&sin.sin_addr)==1);
    }
    memcpy(&req->ifr_addr,&sin,sizeof sin);
    return 0;
}
#define socket(a,b,c) open(".",O_RDONLY|O_DIRECTORY)
#define ioctl fake_ioctl
#include "line.inc"
#endif
#define clock_gettime fake_clock
#define waitpid(pid,status,flags) fake_wait(pid,status)
#define access(path,mode) 0
#define syscall(...) (++notified)
#define execl(...) abort()
#define fork() (++cleaned,72)
#define yw_device(mode) open(".",O_RDONLY|O_DIRECTORY)
#define write reply
#include "supervisor.inc"
#include "reply.inc"

int main(void)
{
    struct yw_job job={.key={1,10}};
    slot=(struct yw_slot){.key=job.key,.active=YW_JOIN,.completion=YW_PENDING};
    reported=(struct yw_station){.generation={1,1},.addr={2,0,0,0,0,2}};
    yw_owner.grant=(struct yw_depart){job.key,reported,YW_DEPART_ABI,YW_PENDING};
    ack.key=job.key; ack.status=YW_PENDING;
    yw_once.profile=1; ticks=10;
    assert(yw_lease_start(&job));
    while (scanf("%d %23s",&ticks,fault)==2) {
        if (!strcmp(fault,"lost")) enabled=0;
        if (!strcmp(fault,"exit")) child=0;
        if (!strcmp(fault,"busy")) busy=1;
        unsigned result=yw_lease_turn(&sta);
        if (ack.status) yw_publish_link(&world,result);
        printf("%u %u %d %d %d %d %d\n", result,slot.completion,notified,disabled,cleaned,
               !!yw_dhcp.key[0],yw_once.admitted);
        fflush(stdout);
    }
    return 0;
}
