// SPDX-License-Identifier: GPL-3.0-or-later
// No actual device. USB control handles are read-only pipes whose values
// expire on a simulated unplug. PCM writes consume stereo counters only.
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
#include <sys/wait.h>
#include <dirent.h>

static _Thread_local int lifetime=4;
static int proof(unsigned card)
{
    unsigned char values[4];
    memset(values,card,sizeof values);
    int p[2];
    assert(!pipe2(p,O_NONBLOCK|O_CLOEXEC));
    assert(write(p[1],values,lifetime)==lifetime);
    close(p[1]);
    return p[0];
}

static int switch_field(const char *name)
{
    (void)name; assert(!"unexpected sysfs"); return -1;
}
static ssize_t switch_link(const char *name,char *buf,size_t n)
{
    (void)name; (void)buf; (void)n; assert(!"unexpected sysfs"); return -1;
}
static int flow_write(unsigned,struct snd_xferi *,unsigned,atomic_bool *,atomic_uint *);
static void before_format(int);
#define YUDI_TEST_AUDIO_FLOW 1
#define YUDI_TEST_AUDIO_SWITCH 1
#include "test_fox_audio_session.h"

static atomic_uint expected_card;
static atomic_bool unplug;
static unsigned frame_count;
static int left;
static const char *other="/dev/snd/pcmC4D2p";
static uint8_t *area;

static int flow_write(unsigned card,struct snd_xferi *x,unsigned seq,atomic_bool *xrun,
                      atomic_uint *played)
{
    (void)seq; (void)xrun;
    assert(card==expected_card);
    if (atomic_exchange(&unplug,false)) {errno=ENODEV; return -1;}
    const int16_t *p=x->buf;
    for (unsigned i=0;i<x->frames;i++) {
        int expected=(int)++frame_count;
        assert(p[i*2]==expected && p[i*2+1]==-expected);
    }
    x->result=x->frames;
    *played+=x->frames;
    return 0;
}

static void expect(int status)
{
    unsigned char ack;
    await_slot(left);
    assert(recv(left,&ack,1,MSG_DONTWAIT|MSG_TRUNC)==1 && ack==status);
}
static void choose(const char *name,int ack)
{
    if (!name) assert(!aw_select(left,NULL));
    else {
        struct aw_choice cmd;
        assert(!aw_offer(name,&cmd));
        assert(!aw_select(left,&cmd));
        close(cmd.control);
    }
    expect(ack);
}

// Exercise truncation and repeated descriptors. Neither may leak an FD.
static void malformed(void)
{
    int fd=proof(1);
    int files[4]={fd,fd,fd,fd};
    unsigned char cmd[3]={1,1,2};
    struct iovec v={cmd,sizeof cmd};
    union {struct cmsghdr align; unsigned char data[CMSG_SPACE(sizeof files)];} aux={0};
    struct msghdr m={.msg_iov=&v,.msg_iovlen=1,.msg_control=aux.data,.msg_controllen=sizeof aux};
    struct cmsghdr *h=CMSG_FIRSTHDR(&m);
    h->cmsg_level=SOL_SOCKET;
    h->cmsg_type=SCM_RIGHTS;
    h->cmsg_len=CMSG_LEN(sizeof files);
    memcpy(CMSG_DATA(h),files,sizeof files);
    assert(sendmsg(left,&m,0)==sizeof cmd);
    close(fd);
    expect(AW_REJECT);
}

static void before_format(int slot)
{
    struct pollfd p={slot,POLLIN,0};
    struct aw_choice dummy;
    assert(aw_offer("/dev/snd/pcmC1D2c",&dummy)<0);
    choose(NULL,AW_OFF);
    malformed();
    lifetime=1; // removed before the worker consumes the command
    choose(path,AW_REJECT);
    assert(!opens && !prepares);
    lifetime=2; // removed after the pinned card check, while opening PCM
    choose(path,AW_REJECT);
    assert(opens==1 && drops==1 && !writes);
    lifetime=4;
    assert(!poll(&p,1,50)); // no valid device, no FORMAT
    expected_card=1;
    choose(path,AW_ON);
}
static void mix(unsigned first)
{
    uint64_t *w=(void *)(area+YAS_WRITTEN);
    uint64_t at=__atomic_load_n(w,__ATOMIC_RELAXED);
    int16_t *ring=(void *)(area+YAS_RING);
    for (unsigned i=0;i<64;i++) {
        unsigned off=2*((at+i)%YAS_CAPACITY);
        ring[off]=(int16_t)(first+i);
        ring[off+1]=-ring[off];
    }
    __atomic_store_n(w,at+64,__ATOMIC_RELEASE);
}
static void follow(unsigned run)
{
    for (int i=0;i<1200 && arc.clock.synced_run!=run;i++) usleep(1000);
    assert(arc.clock.synced_run==run && !arc.clock.exited);
}

static int descriptors(void)
{
    int n=0;
    DIR *d=opendir("/proc/self/fd");
    assert(d);
    while (readdir(d)) n++;
    closedir(d);
    return n;
}

static void launch_check(void)
{
    assert(aw_inherit()==-1);
    int f[2],slot[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,f));
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,slot));
    char buf[32];
    snprintf(buf,sizeof buf,"%d",f[1]);
    assert(!setenv("YUDI_REC_ROUTE_FD",buf,1));
    assert(aw_inherit()==-2); // a same-process channel is not the parent
    pid_t child=fork();
    assert(child>=0);
    if (!child) {
        close(f[0]);
        aw_selector=aw_inherit();
        assert(aw_selector==f[1] && (fcntl(f[1],F_GETFD)&FD_CLOEXEC));
        assert(aw_launch(&out,&slot[1]) && slot[1]>=0 && out.stop<0); // ARC absent
        _exit(0);
    }
    int status;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
    close(f[0]);close(f[1]);close(slot[0]);close(slot[1]);
    unsetenv("YUDI_REC_ROUTE_FD");
}
int main(void)
{
    alarm(12);
    int initial=descriptors();
    launch_check();
    assert(!setenv("YUDI_REC_ARC","1",1));
    int f[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,f));
    left=f[0];aw_selector=f[1];
    anland_device d={.fd=-1};
    start_session(&d);
    int same=d.fd;
    publication=memfd_create("audio-work",MFD_CLOEXEC);
    assert(publication>=0 && !ftruncate(publication,YAS_SIZE));
    area=mmap(NULL,YAS_SIZE,PROT_READ|PROT_WRITE,MAP_SHARED,publication,0);
    assert(area!=MAP_FAILED);
    *(uint64_t *)(area+YAS_RUNS)=1;
    *(uint32_t *)area=YAS_MAGIC;
    arc_pump(&arc,&d,201);
    assert(arc.clock.started);
    follow(1);
    mix(1);
    progress(&frames,64);
    expected_card=4;
    unsigned old=drops;
    choose(other,AW_ON); // switch while the first playback node is still live
    assert(drops==old+1 && d.fd==same);
    follow(1);
    mix(65);
    progress(&frames,128);
    unplug=true;
    mix(9000);
    expect(AW_LOST);
    follow(0);
    old=opens;
    ++sleep_seconds;
    assert(!raise(SIGUSR1)); // only the test worker's mute flag
    for (int i=0;i<180;i++) mix(7000);
    usleep(50000);
    assert(opens==old && frames==128);
    expected_card=1;
    choose(path,AW_ON);
    follow(1);
    mix(2000);
    usleep(40000);
    assert(frames==128);
    old=drops;
    assert(!raise(SIGUSR2));
    progress(&drops,old+1);
    usleep(10000);
    mix(129);
    progress(&frames,192);
    choose(NULL,AW_OFF);
    follow(0);
    mix(8000);
    expected_card=4;
    choose(other,AW_ON);
    follow(1);
    mix(193);
    progress(&frames,256);
    close(left);
    for (int i=0;i<1000 && !arc.clock.exited;i++) usleep(1000);
    assert(arc.clock.exited && d.fd==same);
    end_session(&d);
    assert(!munmap(area,YAS_SIZE));
    assert(descriptors()==initial);
    puts("offline ARC output: inherited parent, no ARC denied, late attach, no early FORMAT, "
         "capture denied, stale and racing handles rejected, no extra fds, card 1 -> 4 -> gone -> 1 "
         "-> off -> 4, mute and wake, selector HUP, one slot, 256 stereo frames");
}
