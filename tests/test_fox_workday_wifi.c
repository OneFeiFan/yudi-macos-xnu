// SPDX-License-Identifier: MIT
// The socket pair never connects to a real supplicant or device.
#define _GNU_SOURCE
#include <sys/socket.h>
#include <sys/un.h>
#include <assert.h>
#include <fcntl.h>
#include <stdint.h>
#include <time.h>
#include "scan-slot.h"

static long long awake, boot;
static int channels[2], busy, published;
static struct yw_snapshot bank, *answer;
static struct yw_slot slot;
static int sample(clockid_t id,struct timespec *ts)
{
    assert(id==CLOCK_BOOTTIME || id==CLOCK_MONOTONIC);
    long long now=id==CLOCK_BOOTTIME ? boot : awake;
    if (now<0) return -1;
    *ts=(struct timespec){.tv_sec=now/1000,.tv_nsec=(now%1000)*1000000};
    return 0;
}
#define clock_gettime sample
#define socket(a,b,c) channels[0]
#define bind(a,b,c) ((void)(b),0)
#define connect(a,b,c) ((void)(b),0)
#include "scan.c"

static struct yw_scan operation;
static int publishing;
enum {YS_SECOND=2};
static struct {struct yw_key scan,waiting; int phase,busy; int64_t scan_until;} yw_pair;
static struct {uint64_t boot,seen,update,scan; int pending; struct yw_target ap;} yw_once;
static int yw_device(int mode)
{
    assert(mode==O_WRONLY);
    return open(".",O_DIRECTORY|O_RDONLY);
}
static ssize_t publish(int fd, const struct yw_snapshot *s, size_t len)
{
    assert(fd>=0 && len==sizeof *s && yw_can_publish(&slot,s));
    if (busy) { errno=busy; busy=0; return -1; }
    assert(yw_bank_ok(s));
    bank=*s;
    ++published;
    return len;
}
#define write publish
#define eloop_unregister_read_sock(fd) ((void)(fd))
#define os_free free
#include "offer.inc"

static void start(int fault)
{
    awake=boot=10000;
    published=0;
    busy=fault;
    answer=calloc(1,sizeof *answer);
    assert(answer && !socketpair(AF_UNIX,SOCK_DGRAM|SOCK_NONBLOCK,0,channels));
    answer->key=(struct yw_key){1,7};
    slot=(struct yw_slot){.key=answer->key,.active=YW_BEGIN};
    yw_pair.phase=YS_SECOND;
    yw_pair.scan=answer->key;
    yw_once.boot=yw_once.pending=1;
    yw_once.ap=(struct yw_target){.addr={2,1,2,3,4,5},.len=4,.name="test"};
    assert(!yw_scan_open(&operation,answer->records) && operation.until_ms==28000);
    // Isolate the final BSS datagram from unrelated ATTACH and SCAN traffic.
    operation.phase=YW_PAGE;
    const char row[]="id=0\nbssid=02:01:02:03:04:05\nfreq=2437\nbeacon_int=100\n"
                     "capabilities=1\nlevel=-45\nie=000474657374\nupdate_idx=4\n####\n";
    assert(send(channels[1],row,sizeof row-1,0)==sizeof row-1);
}

static void finish(int valid,int seen)
{
    assert(!answer && !publishing && published==1);
    if (valid) {
        assert(bank.status==YW_READY && bank.count==1 && yw_once.scan==7);
        assert(yw_once.seen==(uint64_t)seen);
    } else {
        assert(bank.status==YW_ERROR && !bank.count && !yw_once.scan && !yw_once.seen);
        static struct yw_bss empty[YW_SCAN_MAX];
        assert(!memcmp(bank.records,empty,sizeof empty));
    }
    close(channels[1]);
}

int main(int argc,char **argv)
{
    assert(argc==2);
    int old=!strcmp(argv[1],"before");
    start(0);
    boot=28000; // suspend before the last scan page arrives
    yw_input(operation.fd,NULL,NULL);
    finish(old,28);
    start(EAGAIN);
    yw_input(operation.fd,NULL,NULL);
    assert(answer && publishing && !published);
    boot=172800000;
    yw_publish();
    finish(old,172800);
    start(EINTR);
    yw_input(operation.fd,NULL,NULL);
    boot=27999;
    yw_publish();
    finish(1,old ? 27 : 10);
    if (old) {
        puts("before: late scan and late write both READY, timestamp refreshed on retry");
        return 0;
    }
    for (int i=0;i<4;i++) {
        start(EAGAIN);
        if (!i) operation.until_ms=25000; // inherited drain budget
        yw_input(operation.fd,NULL,NULL);
        boot=(long long[]){25000,28000,9999,-1}[i];
        busy=EINTR;
        yw_publish();
        assert(answer && publishing && !published);
        boot=30000;
        yw_publish();
        finish(0,0);
    }
    puts("after: elapsed suspend, blocked slot, drain, rollback and invalid clock rejected;"
         " at deadline-1ms accepted with original observed timestamp");
    return 0;
}
