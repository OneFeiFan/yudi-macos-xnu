// SPDX-License-Identifier: GPL-3.0-or-later
// The actual projected REC ARM source running natively against the playback
// fixture. Only in-memory PCM counters and private socketpairs. No devices.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdatomic.h>
#include <sys/socket.h>

static atomic_uint refusals, blocked, drains, finished;
static unsigned refuse_n, block_n;
static int reason, selected;

// Observe the exact end of the stale-packet drain before sending fresh PCM.
static ssize_t observe_recv(int fd,void *p,size_t n,int flags)
{
    ssize_t rc=recv(fd,p,n,flags);
    if (n==1 && flags==(MSG_DONTWAIT|MSG_TRUNC) && rc<0 && errno==EAGAIN) ++drains;
    return rc;
}

static void packet(int base);
#define recv observe_recv
#include "test_fox_audio_sink.h"
#undef recv

static struct ya_task task;
static int ctl;
static bool lost;
static pthread_t thread;

static void packet(int base)
{
    struct {struct audio_msg msg; short s[128];} m={{AUDIO_MSG_PCM,sizeof m.s},{0}};
    for (int i=0;i<64;i++) {
        m.s[2*i]=base+i+1;
        m.s[2*i+1]=-m.s[2*i];
    }
    assert(send(sender,&m,sizeof m,MSG_NOSIGNAL)==(ssize_t)sizeof m);
}

static void *worker(void *arg)
{
    (void)arg;
    struct ya_pcm pcm={.fd=selected,.rate=48000,.period=256};
    lost=ya_play(&task,&pcm,false);
    finished=1;
    return NULL;
}

static void start(unsigned suspend_n,unsigned again_n,int err)
{
    int pair[2],choice[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,choice));
    selected=eventfd(0,EFD_NONBLOCK|EFD_CLOEXEC);
    task=(struct ya_task){.stop=eventfd(0,EFD_NONBLOCK|EFD_CLOEXEC),
                          .socket=pair[1],.selector=choice[1]};
    assert(task.stop>=0 && selected>=0);
    sender=pair[0];
    ctl=choice[0];
    refuse_n=again_n;
    block_n=suspend_n;
    reason=err;
    finished=refusals=blocked=drains=prepares=writes=frames=drops=0;
    arc_request=0;
    assert(!pthread_create(&thread,NULL,worker,NULL));
    struct {struct audio_msg h;struct audio_format f;} reply;
    assert(recv(sender,&reply,sizeof reply,0)==(ssize_t)sizeof reply);
    assert(reply.h.type==AUDIO_MSG_FORMAT && reply.f.rate==48000);
    packet(900);
}

static void finish(int parked,int reselect)
{
    progress(&finished,1);
    assert(!pthread_join(thread,NULL));
    assert(!opens && lost==parked && task.reselect==reselect);
    assert((task.socket>=0)==parked);
    if (parked) {
        assert(task.negotiated);
        close(task.socket);
    }
    close(selected);
    close(task.stop);
    close(task.selector);
    if (ctl>=0) close(ctl);
    if (sender>=0) close(sender);
}

int main(void)
{
    (void)out;
#ifdef REPEATED
    // A device returning PREPARED then suspending on every next write must
    // not bypass the retry cap. Start with a failed write, then seven retries.
    start(8,0,0);
    for (unsigned i=1;i<=7;i++) {
        progress(&drains,i);
        packet(500);
    }
    finish(1,0);
    assert(prepares==7 && blocked==8 && !frames);
    puts("after: PREPARED without progress cannot reset retry budget");
#elif defined(BEFORE)
    start(2,0,0);
    progress(&drains,1);
    packet(800);
    finish(0,0);
    assert(blocked==2 && prepares==1 && !frames);
    start(1,1,EAGAIN);
    finish(0,0);
    assert(refusals==1 && !frames);
    puts("before: second ESTRPIPE or one PREPARE EAGAIN ends playback");
#else
    for (unsigned i=0;i<2;i++) {
        start(2,i?2:0,EAGAIN);
        progress(&drains,1);
        packet(800);
        progress(&drains,2);
        packet(0);
        progress(&frames,64);
        assert(eventfd_write(task.stop,1)==0);
        finish(0,0);
        assert(blocked==2 && prepares==2 && refusals==2*i && writes==1 && frames==64);
    }
    puts("after: repeated suspend with/without temporary busy, same FD, fresh frames only");

    start(1,100,EBUSY);
    finish(1,0);
    assert(refusals==7 && !frames);
    start(1,1,ENODEV);
    finish(1,0);
    assert(refusals==1 && !frames);
    start(1,1,EIO);
    finish(0,0);
    assert(refusals==1 && !frames);
    puts("after: bounded busy -> park, unplug -> park, fatal error -> cancel, no reopen");

    for (int action=0;action<4;action++) {
        start(1,100,EAGAIN);
        progress(&refusals,2);
        if (action==0) assert(eventfd_write(task.stop,1)==0);
        if (action==1) {close(ctl);ctl=-1;}
        if (action==2) {close(sender);sender=-1;}
        if (action==3) assert(send(ctl,"off",3,MSG_NOSIGNAL)==3);
        finish(action==3,action==3);
        assert(refusals<7 && !frames);
    }
    puts("after: stop, parent HUP, slot HUP and new choice interrupt backoff");
#endif
    return 0;
}
