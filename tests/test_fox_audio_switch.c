// SPDX-License-Identifier: GPL-3.0-or-later
// Same-slot hotplug fixture. The only descriptors are memfds, Unix sockets,
// eventfds and short pipes with synthetic sysfs field values.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sound/asound.h>

#ifdef YUDI_TEST_AUDIO_LEGACY
// Compile this case against the actual, unstaged one-format reader.
#include <sys/eventfd.h>
#include "audio-host/arc-replug.h"
#include "audio-source.h"
int main(void)
{
    int pair[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK,0,pair));
    struct yas_source s={.attached=true,.slot=pair[0],.shm=eventfd(0,EFD_NONBLOCK),.quantum=256};
    struct audio_msg op={.type=ARC_PARK};
    assert(s.shm>=0 && send(pair[1],&op,sizeof(op),0)==sizeof(op));
    assert(yas_tick(&s)==-1 && !s.attached);
    close(pair[1]);
    puts("offline legacy reader: replug rejected");
    return 0;
}
#else
enum availability { INITIAL, WRONG, RACE, MATCH, NO_SERIAL, BAD_SERIAL };
static atomic_int usb;
static atomic_uint polls_seen;
static atomic_bool unplug;
static unsigned race_reads;
static const char *original="../../../1-2:1.0";

static ssize_t switch_link(const char *name,char *link,size_t count)
{
    unsigned card;
    assert(sscanf(name,"/sys/class/sound/card%u/device",&card)==1);
    if (card==0) ++polls_seen;
    int mode=usb;
    if (card!=1 && (card!=4 || (mode!=RACE && mode!=MATCH && mode!=WRONG))) {
        errno=ENOENT; return -1;
    }
    const char *which=(card==4 && mode==WRONG) ? "../../../1-8:1.0" : original;
    assert(strlen(which)<count);
    memcpy(link,which,strlen(which));
    return (ssize_t)strlen(which);
}

static int switch_field(const char *path)
{
    unsigned card;
    char field[16]={0};
    assert(sscanf(path,"/sys/class/sound/card%u/device/../%15s",&card,field)==2);
    int mode=usb;
    const char *v;
    if (!strcmp(field,"idVendor")) v="1234\n";
    else if (!strcmp(field,"idProduct")) v="0ab3\n";
    else {
        assert(!strcmp(field,"serial"));
        if (mode==NO_SERIAL) { errno=ENOENT; return -1; }
        if (mode==BAD_SERIAL) v="000000\n";
        else if ((card==1 && mode!=INITIAL) || (card==4 && mode==RACE && ++race_reads>=2))
            v="FAKE_OTHER\n";
        else v="FAKE_FIRST\n";
    }
    int p[2];
    assert(!pipe2(p,O_CLOEXEC|O_NONBLOCK));
    assert(write(p[1],v,strlen(v))==(ssize_t)strlen(v));
    close(p[1]);
    return p[0];
}

static int flow_write(struct snd_xferi *,unsigned,atomic_bool *,atomic_uint *);
#define YUDI_TEST_AUDIO_FLOW 1
#define YUDI_TEST_AUDIO_SWITCH 1
#include "test_fox_audio_session.h"

static unsigned total;
static uint8_t *area;

static int flow_write(struct snd_xferi *x,unsigned n,atomic_bool *underflow,atomic_uint *played)
{
    (void)n; (void)underflow;
    if (atomic_exchange(&unplug,false)) { errno=ENODEV; return -1; }
    assert((usb==INITIAL && test_card==1) || (usb==MATCH && test_card==4));
    const int16_t *data=x->buf;
    for (unsigned i=0;i<x->frames;i++) {
        ++total;
        assert(data[i*2]==(int)total && data[i*2+1]==-(int)total);
    }
    x->result=x->frames;
    *played+=x->frames;
    return 0;
}
static void mix(unsigned first)
{
    uint64_t *w=(void *)(area+YAS_WRITTEN);
    uint64_t at=__atomic_load_n(w,__ATOMIC_RELAXED);
    int16_t *ring=(void *)(area+YAS_RING);
    for (unsigned i=0;i<64;i++) {
        unsigned j=2*((at+i)%YAS_CAPACITY);
        ring[j]=(int16_t)(first+i);
        ring[j+1]=-ring[j];
    }
    __atomic_store_n(w,at+64,__ATOMIC_RELEASE);
}
static void follow(unsigned run)
{
    for (int i=0;i<1900 && arc.clock.synced_run!=run;++i) usleep(1000);
    assert(arc.clock.synced_run==run && !arc.clock.exited);
}
static void attach(anland_device *d)
{
    start_session(d);
    publication=memfd_create("switch",MFD_CLOEXEC);
    assert(publication>=0 && !ftruncate(publication,YAS_SIZE));
    area=mmap(NULL,YAS_SIZE,PROT_READ|PROT_WRITE,MAP_SHARED,publication,0);
    assert(area!=MAP_FAILED);
    *(uint64_t *)(area+YAS_RUNS)=1;
    *(uint32_t *)area=YAS_MAGIC;
    arc_pump(&arc,d,201);
    assert(arc.clock.started);
    follow(1);
}
static void disconnect(void)
{
    unsigned prior=drops;
    unplug=true;
    mix(2000);
    progress(&drops,prior+1);
    assert(!unplug);
}
static void one_shot(enum availability mode)
{
    anland_device d={.fd=-1};
    usb=mode;
    attach(&d);
    disconnect();
    for (int i=0;i<1000 && !arc.clock.exited;i++) usleep(1000);
    assert(arc.clock.exited);
    end_session(&d);
    assert(!munmap(area,YAS_SIZE));
}

static void withdraw(void)
{
    // Only the publication lifetime is emulated. There is no ring access.
    int pair[2],pipefd[2],stop=eventfd(0,EFD_NONBLOCK);
    assert(stop>=0 && !socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    assert(!pipe2(pipefd,O_CLOEXEC));
    struct yas_clock clock={0};
    assert(!yas_attach(&clock.source,pair[0],&pipefd[0]));
    clock.source.quantum=256;
    assert(!yas_clock_start(&clock));
    assert(!arc_barrier(stop,pair[1],ARC_PARK));
    close(pipefd[1]);
    struct pollfd waiter={pair[1],POLLIN,0};
    assert(poll(&waiter,1,1000)==1 && (waiter.revents&POLLHUP));
    yas_clock_stop(&clock);
    assert(!clock.source.attached && fcntl(pair[0],F_GETFD)>=0);
    close(pair[0]);close(pair[1]);close(stop);
    puts("parked publication: HUP closed audio, borrowed fd intact");
}

int main(void)
{
    alarm(15);
    withdraw();
    unsetenv("YUDI_REC_MUTE");
    unsetenv("YUDI_REC_REPLUG");
    assert(!setenv("YUDI_REC_ARC","1",1));
    one_shot(INITIAL);
    assert(!setenv("YUDI_REC_REPLUG","1",1));
    one_shot(NO_SERIAL);
    one_shot(BAD_SERIAL);
    assert(!polls_seen);
    anland_device d={.fd=-1};
    usb=INITIAL;
    attach(&d);
    int same_fd=d.fd;
    mix(1);
    progress(&frames,64);
    disconnect();
    follow(0);
    unsigned prior=opens, old=drops;
    usb=WRONG;
    assert(!raise(SIGUSR1));
    ++sleep_seconds;
    for (int i=0;i<180;++i) mix(8000); // overwrite the whole ring while parked
    progress(&polls_seen,2);
    assert(opens==prior && frames==64);
    usb=RACE;
    progress(&drops,old+1); // post-open identity changed, never write
    assert(opens==prior+1 && frames==64);
    usb=MATCH;
    follow(1);
    assert(opens==prior+2 && d.fd==same_fd);
    mix(4000);
    usleep(50000);
    assert(frames==64);
    old=drops;
    assert(!raise(SIGUSR2));
    progress(&drops,old+1);
    mix(65);
    progress(&frames,128);
    assert(d.fd==same_fd);
    disconnect();
    follow(0);
    usb=WRONG;
    unsigned checked=polls_seen;
    ya_stop(&out);
    for (int i=0;i<1000 && !arc.clock.exited;++i) usleep(1000);
    assert(arc.clock.exited && polls_seen==checked);
    end_session(&d);
    assert(!munmap(area,YAS_SIZE));
    printf("ARC switch: default=oneshot missing_or_invalid=oneshot stale=0 wrong_route=0 race=closed "
           "card=1->4 same_slot=1 mute=preserved resume=ok parked_stop=ok frames=%u\n",(unsigned)frames);
    return 0;
}
#endif
