// SPDX-License-Identifier: GPL-3.0-or-later
// Same five-slot pickup and host workers as ARC. Replace only ALSA hardware
// and the clock discontinuity. The upstream callbacks run in another process.
#define _GNU_SOURCE
#include <stdatomic.h>
#include <stdbool.h>
#include <sound/asound.h>
static int flow_write(struct snd_xferi *,unsigned,atomic_bool *,atomic_uint *);
#define YUDI_TEST_AUDIO_FLOW 1
#include "test_fox_audio_session.h"
#include <spawn.h>
#include <sys/wait.h>

static atomic_uint next_error,expected,gain;
static atomic_bool forbid;
static atomic_uint xruns,suspends,unplugs;
static uint64_t last_usb,first_usb;
static int media,control_fd;
static unsigned written;

// ALSA accepts one period at a time. Model a separate 48 kHz device clock,
// including a short initial write, and return real errno or negative result.
static int flow_write(struct snd_xferi *x,unsigned n,atomic_bool *underflow,atomic_uint *played)
{
    assert(!atomic_load(&forbid));
    unsigned error=atomic_exchange(&next_error,0);
    if (error==EPIPE) { ++xruns; *underflow=true; errno=EPIPE; return -1; }
    if (error==ESTRPIPE) {
        ++suspends;
        if (suspends&1) {errno=ESTRPIPE; return -1;}
        x->result=-ESTRPIPE;
        return 0;
    }
    if (error==ENODEV) { ++unplugs; errno=ENODEV; return -1; }
    assert(!error);
    unsigned accept=n==2 ? 13 : x->frames;
    assert(accept<=x->frames);
    const int16_t *sample=x->buf;
    unsigned base=expected,scale=gain;
    for (unsigned i=0;i<accept;i++) {
        int val=((base+i)%8192+1)*scale;
        assert(sample[i*2]==val && sample[2*i+1]==-val);
    }
    struct timespec tick;
    assert(!clock_gettime(CLOCK_MONOTONIC,&tick));
    uint64_t t=arc_nanos(tick);
    if (!first_usb) first_usb=t;
    if (t>last_usb+20000000) last_usb=t;
    last_usb+=(uint64_t)accept*1000000000/48000;
    tick.tv_sec=last_usb/1000000000;
    tick.tv_nsec=last_usb%1000000000;
    assert(!clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&tick,NULL));
    x->result=accept;
    expected+=accept;
    *played+=accept;
    return 0;
}

static pid_t launch(char *path_to_writer)
{
    int pair[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    control_fd=pair[0];
    media=memfd_create("synthetic-flow",MFD_CLOEXEC);
    assert(media>=0 && !ftruncate(media,YAS_SIZE));
    int fd=fcntl(pair[1],F_DUPFD_CLOEXEC,10);
    int shared=fcntl(media,F_DUPFD_CLOEXEC,10);
    assert(fd>=10 && shared>=10);
    posix_spawn_file_actions_t actions;
    assert(!posix_spawn_file_actions_init(&actions));
    assert(!posix_spawn_file_actions_adddup2(&actions,shared,3));
    assert(!posix_spawn_file_actions_adddup2(&actions,fd,4));
    char *cmd[]={path_to_writer,NULL};
    pid_t pid;
    assert(!posix_spawn(&pid,path_to_writer,&actions,NULL,cmd,environ));
    assert(!posix_spawn_file_actions_destroy(&actions));
    close(shared);close(fd);close(pair[1]);
    return pid;
}

static void command(unsigned op,unsigned blocks,unsigned volume)
{
    unsigned message[]={op,blocks,volume},reply;
    assert(send(control_fd,message,sizeof(message),MSG_NOSIGNAL)==sizeof(message));
    if (op=='Q') return;
    assert(read(control_fd,&reply,sizeof(reply))==sizeof(reply));
    written+=blocks*240;
    assert(reply*240==written);
}

static void follow(unsigned run)
{
    for (int i=0;i<1500 && arc.clock.synced_run!=run;i++) usleep(1000);
    assert(arc.clock.synced_run==run);
}

static void attach_stream(anland_device *device,unsigned run)
{
    start_session(device);
    publication=fcntl(media,F_DUPFD_CLOEXEC,3);
    assert(publication>=0);
    arc_pump(&arc,device,201);
    assert(arc.clock.started);
    follow(run);
}

static void scaled(unsigned count,unsigned volume,unsigned expected_gain)
{
    unsigned start=frames;
    expected=written; gain=expected_gain;
    command('W',count,volume);
    progress(&frames,start+count*240);
    assert(frames==start+count*240 && expected==written);
}

static void stream(unsigned count,unsigned volume)
{
    scaled(count,volume,volume);
}

static void mute_and_wake(void)
{
    unsigned count=frames, refs=drops;
    assert(!raise(SIGUSR1));
    progress(&drops,++refs);
    forbid=true;
    command('W',12,2);
    usleep(25000);
    assert(!raise(SIGUSR2));
    progress(&drops,++refs);
    usleep(25000);
    assert(frames==count);
    forbid=false;
    stream(5,2);
    ++sleep_seconds;
    progress(&drops,++refs);
    usleep(25000);
    stream(4,1);
    assert(frames==count+9*240);
}

static void write_suspend(void)
{
    unsigned count=frames,refs=drops;
    next_error=ESTRPIPE;
    command('W',1,2);
    progress(&drops,refs+1);
    usleep(25000);
    assert(!next_error && frames==count && !arc.clock.exited);
}

static void wait_closed(anland_device *device)
{
    for (int i=0;i<1500 && !arc.clock.exited;i++) usleep(1000);
    assert(arc.clock.exited && !arc.clock.source.attached);
    assert(fcntl(device->fd,F_GETFD)>=0);
    end_session(device);
}

int main(int argc,char **argv)
{
    alarm(12);
    assert(argc==2);
    assert(!setenv("YUDI_REC_ARC","1",1) && !setenv("YUDI_REC_MUTE","0",1));
    anland_device d={.fd=-1};
    pid_t pid=launch(argv[1]);
    command('S',0,0);
    attach_stream(&d,1);
    next_error=EPIPE;
    stream(96,2);
    assert(xruns==1 && prepares==2);
    stream(6,1);
    stream(4,0); // app gain zero still clocks real silent PCM into the sink
    command('G',0,1); // 50% level
    scaled(4,2,1);
    command('M',0,1);
    scaled(4,2,0);
    command('D',0,2); // setting dB must not undo mute
    scaled(4,2,0);
    command('M',0,0);
    stream(4,2);
    mute_and_wake();
    write_suspend();
    stream(3,2);
    command('D',0,1);
    command('T',0,0);
    follow(0);
    command('S',0,0);
    follow(2);
    scaled(4,2,1); // stop/start kept -6.02 dB
    command('G',0,2);
    stream(4,1);
    unsigned count=frames;
    next_error=ENODEV;
    command('W',1,2);
    wait_closed(&d);
    assert(unplugs==1 && frames==count);
    // Producer remains running. No replay of writes that occurred offline.
    command('W',6,1);
    attach_stream(&d,2);
    // The first sound after USB reconnection ends before pre-roll.
    // Enter suspend just as the short tail starts. No replay on recovery.
    unsigned refs=drops;
    short_start_error=ESTRPIPE;
    stream(1,2);
    progress(&drops,refs+1);
    assert(!short_start_error && !arc.clock.exited);
    stream(3,2);
    write_suspend();
    next_error=ESTRPIPE;
    command('W',1,2);
    wait_closed(&d); // repeated suspend without progress must not spin
    assert(suspends==3);
    command('T',0,0);
    command('Q',0,0);
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && !WEXITSTATUS(status));
    close(control_fd);close(media);
    printf("REC: written=%u delivered=%u excluded=%u usb_clock_ms=%llu XRUN=%u suspend=%u unplug=%u\n",
           written,(unsigned)frames,written-frames,(unsigned long long)((last_usb-first_usb)/1000000),
           (unsigned)xruns,(unsigned)suspends,(unsigned)unplugs);
    assert(written-frames==22*240);
    puts("gain=1,0.5,0 host_mute=drop wake=reset restart=ok unplug=reopen short_start_suspend=reset old_samples=0 callbacks=real");
    return 0;
}
