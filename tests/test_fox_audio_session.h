// SPDX-License-Identifier: GPL-3.0-or-later
// Build only against the staged ARC pair. No real device descriptors or PCM.
#define _GNU_SOURCE
#include <time.h>
#include <stdatomic.h>
static atomic_int sleep_seconds;
static int arc_test_time(clockid_t id,struct timespec *ts)
{
    int ret=clock_gettime(id,ts);
    if (id==CLOCK_BOOTTIME && !ret) ts->tv_sec+=sleep_seconds;
    return ret;
}
#define clock_gettime arc_test_time
#include "../tools/boot-native/audio-host/arc-sleep.h"
#undef clock_gettime
#include "test_fox_audio_sink.h"

typedef struct {int fd; void (*release)(void *); void *owner;} anland_device;
static int anland_device_audio_fd(anland_device *d) {return d->fd;}
static void anland_device_set_pre_release_cb(anland_device *d,void (*cb)(void *),void *p)
{
    d->release=cb;
    d->owner=p;
}
static int publication=-1;
static unsigned attempts;
static int open_publication(const char *name,int flags)
{
    assert(!strcmp(name,"/dev/xnu-shm") && (flags&O_NONBLOCK) && (flags&O_NOFOLLOW));
    ++attempts;
    if (publication<0) {errno=ENOENT; return -1;}
    return fcntl(publication,F_DUPFD_CLOEXEC,3);
}
static int stat_publication(int fd,struct stat *s)
{
    assert(fd>=0);
    *s=(struct stat){.st_mode=S_IFCHR|0600,.st_rdev=makedev(10,9)};
    return 0;
}
#define open open_publication
#define fstat stat_publication
#include "../tools/boot-native/audio-host/arc-bridge.h"
#undef open
#undef fstat

static struct arc_bridge arc;
static void await_slot(int fd)
{
    struct pollfd p={fd,POLLIN,0};
    assert(poll(&p,1,1000)==1 && (p.revents&POLLIN));
}
static void start_session(anland_device *d)
{
    int channels[CHANNELS],control[2],count;
    struct panel panel={.hz=60};
    struct client cl={.index=MAP_FAILED};
    for (int i=0;i<CHANNELS;i++) cl.fd[i]=cl.peer[i]=-1;
    for (int i=0;i<SLOTS;i++) assert((panel.dma[i]=eventfd(0,EFD_CLOEXEC))>=0);
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,control));
    struct ctrl_msg msg[]={{CTRL_MSG_PRODUCER_HELLO,0},{CTRL_MSG_PICKUP_FDS,0}};
    assert(!send_all(control[0],msg,sizeof(msg)));
    assert(!accept_producer(&cl,&panel,control[1]));
    struct screen_info screen;
    assert(!recv_all(control[0],msg,sizeof(msg[0])) && msg[0].type==CTRL_MSG_SCREEN_INFO);
    assert(!recv_all(control[0],&screen,sizeof(screen)));
    assert(recv_fds(control[0],msg,sizeof(msg[0]),channels,CHANNELS,&count)==sizeof(msg[0]));
    assert(count==5 && AUDIO==4 && msg[0].type==CTRL_MSG_FDS_READY);
    sender=d->fd=channels[AUDIO];
    arc_attach(&arc,d);
    assert(arc.waiting && d->release && !arc.clock.started);
    unsigned prior=attempts;
    arc_pump(&arc,d,0);
    assert(attempts==prior);
    assert(!arc_enable(path) && !ya_launch(&out,&cl.fd[AUDIO],path));
    await_slot(sender);
    arc_pump(&arc,d,100);
    assert(arc.waiting && !arc.clock.started && attempts==prior+1);
    arc_pump(&arc,d,150);
    assert(attempts==prior+1);
    for (int i=0;i<CHANNELS;i++) if (i!=AUDIO) close(channels[i]);
    for (int i=0;i<SLOTS;i++) close(panel.dma[i]);
    close(control[0]); close(control[1]);
    release(&cl);
}
static void end_session(anland_device *d)
{
    d->release(d->owner);
    assert(!arc.waiting && !arc.clock.started && !arc.clock.source.attached);
    assert(fcntl(d->fd,F_GETFD)>=0);
    close(d->fd); d->fd=-1;
    ya_stop(&out);
    close(publication);
    publication=-1;
}
