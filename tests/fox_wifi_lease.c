// SPDX-License-Identifier: MIT
// Run the projected lease and WCL depart producers without a device, child or route.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include "leave-slot.h"

static struct wpa_supplicant { int interface_removed; } sta;
static struct wpa_global { int dummy; } world;
static struct yw_station reported;
static struct { struct yw_depart grant; int owned,sent; } yw_owner;
static struct yw_job job;
static struct yw_depart request;
static unsigned now,signals,disables,cleanups,ack;
static int network,associated,child,fail_cleanup,permit;
static char row[80];
static int yw_current_owner(const struct wpa_supplicant *s)
{
    return s && !s->interface_removed && associated && yw_same_station(&reported,&yw_owner.grant.station);
}
static unsigned yw_disconnect_once(struct wpa_supplicant *s,const struct yw_depart *q)
{
    if (!s || !yw_owner.owned || !yw_depart_same(q,&yw_owner.grant)) return YW_ERROR;
    if (!yw_owner.sent) {
        assert(yw_current_owner(s)); ++disables; yw_owner.sent=1;
        return YW_PENDING;
    }
    return associated ? YW_PENDING : YW_READY;
}
static pid_t yw_join_open(const struct yw_target *t,const char *path,const char *key,int *handle)
{
    assert(t==&job.target && strstr(path,"link.sh") && strlen(key)==32);
    *handle=permit ? 8 : -1;
    return 71;
}
static int fake_wait(pid_t p,int *status)
{
    assert(p==71 || p==72);
    if (p==71 && child) return 0;
    *status=p==72 && fail_cleanup ? 256 : 0;
    return p;
}
static int fake_fork(void) { ++cleanups; return 72; }
static void fake_signal(int fd,int sig) { assert(fd==8 && sig==SIGTERM); ++signals; }
static int fake_stat(struct stat *s)
{
    *s=(struct stat){ .st_mode=S_IFREG|0600, .st_size=(off_t)strlen(row) }; return 0;
}
static ssize_t fake_read(int fd,void *p,size_t n)
{
    if (fd==3) { assert(n>=strlen(row)); memcpy(p,row,strlen(row)); return strlen(row); }
    assert(fd==4 && n==sizeof request); memcpy(p,&request,n); return n;
}
static ssize_t fake_write(int fd,const struct yw_depart *p,size_t n)
{
    assert(fd==4 && n==sizeof request && !ack); ack=p->status; return n;
}
static void fake_close(int fd) { assert(fd==3 || fd==4 || fd==8); }
static int fake_clock(clockid_t id,struct timespec *t)
{
    assert(id==CLOCK_BOOTTIME); t->tv_sec=now; return 0;
}
static struct wpa_supplicant *wpa_supplicant_get_iface(struct wpa_global *g,const char *name)
{
    assert(g==&world && !strcmp(name,"wlan0")); return &sta;
}
#define clock_gettime fake_clock
#define access(path,mode) (network ? 0 : -1)
#define waitpid(pid,status,flags) fake_wait(pid,status)
#define open(path,flags) (row[0] ? 3 : -1)
#define fstat(fd,s) fake_stat(s)
#define read fake_read
#define write fake_write
#define close fake_close
#define fork fake_fork
#define execl(...) abort()
#define syscall(n,fd,sig,arg,flags) fake_signal(fd,sig)
#define yw_device(mode) 4
#include "supervisor.inc"
#include "leave-producer.inc"

static void start(void)
{
    memset(&yw_dhcp,0,sizeof yw_dhcp);
    memset(&yw_owner,0,sizeof yw_owner);
    now=10; row[0]=0; signals=cleanups=ack=disables=0; fail_cleanup=sta.interface_removed=0;
    network=associated=child=permit=1;
    job.key=(struct yw_key){4,10};
    reported=(struct yw_station){.generation={4,1},.addr={2,0,0,0,0,2}};
    yw_owner.grant=request=(struct yw_depart){job.key,reported,YW_DEPART_ABI,YW_PENDING};
}
static void stamp(unsigned deadline)
{
    snprintf(row,sizeof row,"%s %u\n",yw_dhcp.key,deadline);
}
static void active(void)
{
    start(); assert(yw_lease_start(&job)); assert(!yw_lease_start(&job));
    assert(yw_lease_turn(&sta)==YW_PENDING);
    stamp(70); assert(yw_lease_turn(&sta)==YW_READY);
    yw_owner.owned=1;
}

int main(void)
{
    active(); now=35; stamp(95); now=81; assert(yw_lease_turn(&sta)==YW_READY);
    now=95; assert(yw_lease_turn(&sta)==YW_ERROR);
    assert(signals==1 && disables==1 && !cleanups);
    yw_lease_release(); assert(signals==1);
    child=0; yw_lease_turn(&sta); assert(cleanups==1 && yw_dhcp.key[0]);
    yw_lease_turn(&sta); assert(!yw_dhcp.key[0]);

    active(); assert(yw_depart_turn(&world)); assert(!ack && signals==1 && disables==1);
    associated=child=0; yw_lease_turn(&sta); yw_depart_turn(&world);
    assert(!ack && cleanups==1);
    yw_lease_turn(&sta); yw_depart_turn(&world); assert(ack==YW_READY && !yw_owner.owned);
    active(); request.join.serial++; yw_depart_turn(&world);
    assert(ack==YW_ERROR && !disables && !signals && yw_dhcp.active);
    active(); reported.generation.serial++; yw_lease_turn(&sta);
    assert(signals==1 && !disables);
    active(); network=0; assert(yw_lease_turn(&sta)==YW_ERROR && signals==1);
    active(); sta.interface_removed=1; yw_lease_turn(&sta); assert(!disables && signals==1);
    active(); child=0; yw_lease_turn(&sta); assert(disables==1 && cleanups==1);
    active(); row[31]='b'; assert(yw_lease_turn(&sta)==YW_ERROR);
    start(); assert(yw_lease_start(&job)); now=38; stamp(80);
    assert(yw_lease_turn(&sta)==YW_ERROR && !disables);
    start(); permit=0; assert(!yw_lease_start(&job) && !signals);
    active(); fail_cleanup=1; yw_depart_turn(&world); associated=child=0;
    for (int i=0;i<10;++i) { yw_lease_turn(&sta); yw_depart_turn(&world); }
    assert(!ack && cleanups==3 && signals==1 && !yw_lease_start(&job));
    puts("lease producer: renewal, expiry, LEAVE, stale reply, exit and retry limit OK");
}
