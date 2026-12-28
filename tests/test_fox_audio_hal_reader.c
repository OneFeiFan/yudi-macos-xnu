// SPDX-License-Identifier: GPL-3.0-or-later
// The simulated USB sink checks every pair of stereo samples. No display
// events are processed while the producer independently services the ring.
#include "test_fox_audio_sink.h"
#include "../tools/boot-native/audio-clock.h"
#include <spawn.h>
#include <sys/wait.h>

static struct yas_clock clocked;
static int publication;

static void wait_exit(void)
{
    for (int i=0; i<1000 && !clocked.exited; ++i) usleep(1000);
    assert(clocked.exited && !clocked.synced_run && !clocked.source.attached);
}

static void check_closed(int fd)
{
    assert(fcntl(fd,F_GETFD)<0 && errno==EBADF);
}

static void retirement(void)
{
    int pair[2], e[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    assert(!pipe2(e,O_CLOEXEC|O_NONBLOCK));
    struct yas_source *src=&clocked.source;
    // A memfd cannot signal driver hangup. Keep the real mapping but use a
    // pipe read end as its poll endpoint, before handing ownership to the worker.
    int mem=fcntl(publication,F_DUPFD_CLOEXEC,5);
    assert(mem>=0 && !yas_attach(src,pair[0],&mem));
    struct {struct audio_msg h; struct audio_format f;} format={
        {AUDIO_MSG_FORMAT,sizeof(struct audio_format)}, {48000,2,AUDIO_FORMAT_S16LE,AUDIO_ROLE_PLAYBACK,256}
    };
    assert(send(pair[1],&format,sizeof(format),MSG_NOSIGNAL)==sizeof(format));
    assert(!yas_tick(src) && src->map);
    void *ptr=(void *)src->map;
    int own=src->slot;
    close(src->shm);
    src->shm=e[0];
    assert(!yas_clock_start(&clocked));
    close(e[1]);
    wait_exit();
    check_closed(e[0]); check_closed(own);
    unsigned char status[16];
    assert(mincore(ptr,YAS_SIZE,status)<0 && errno==ENOMEM);
    assert(fcntl(pair[0],F_GETFD)>=0);
    yas_clock_stop(&clocked);
    // Cancellation must also interrupt a worker waiting for its first format.
    mem=fcntl(publication,F_DUPFD_CLOEXEC,5);
    assert(mem>=0 && !yas_attach(src,pair[0],&mem));
    own=src->slot;
    int pub=src->shm;
    assert(!yas_clock_start(&clocked));
    yas_clock_stop(&clocked);
    check_closed(own); check_closed(pub);
    assert(fcntl(pair[0],F_GETFD)>=0);
    close(pair[0]); close(pair[1]);
    puts("reader: publication-hup=simulated poll-hup=actual mapping=gone cancel-before-format=ok");
}

static void step(int control,char expected,unsigned target)
{
    char phase;
    assert(read(control,&phase,1)==1 && phase==expected);
    if (phase=='D') {
        progress(&frames,target);
        assert(frames==target);
    } else {
        for (int i=0; i<1000 && clocked.synced_run!=target; ++i) usleep(1000);
        assert(clocked.synced_run==target);
    }
    assert(write(control,&phase,1)==1);
}

int main(int argc,char **argv)
{
    alarm(14);
    assert(argc==2);
    int sync[2], pair[2];
    publication=memfd_create("synthetic-HAL", MFD_CLOEXEC);
    assert(publication>=0 && !ftruncate(publication,YAS_SIZE));
    retirement();
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,sync));
    int channels[CHANNELS];
    for (int i=0; i<CHANNELS; ++i) channels[i]=-1;
    assert(CHANNELS==5 && AUDIO==4);
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    channels[AUDIO]=pair[1];
    sender=pair[0];
    pid_t pid;
    posix_spawn_file_actions_t actions;
    assert(!posix_spawn_file_actions_init(&actions));
    assert(!posix_spawn_file_actions_adddup2(&actions,publication,3));
    assert(!posix_spawn_file_actions_adddup2(&actions,sync[1],4));
    char *cmd[]={argv[1],NULL};
    assert(!posix_spawn(&pid,argv[1],&actions,NULL,cmd,environ));
    assert(!posix_spawn_file_actions_destroy(&actions));
    close(sync[1]);
    int mem=fcntl(publication,F_DUPFD_CLOEXEC,5);
    assert(mem>=0 && !yas_attach(&clocked.source,sender,&mem));
    assert(!yas_clock_start(&clocked) && yas_clock_start(&clocked)<0);
    assert(!ya_launch(&out,channels+AUDIO,path));
    for (unsigned i=1;i<=2;i++) {
        step(sync[0],'S',i);
        step(sync[0],'D',48000*i);
        step(sync[0],'C',0);
    }
    close(sync[0]);
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && !WEXITSTATUS(status));
    ya_stop(&out); // peer HUP must release the publication without a display callback
    wait_exit();
    yas_clock_stop(&clocked);
    yas_clock_stop(&clocked);
    assert(fcntl(sender,F_GETFD)>=0 && clocked.sent==96000 && !clocked.skipped && drops==1);
    close(sender);
    close(publication);
    puts("reader: slot=4 frames=96000 rate=48000 passes=2 wraps=11 skipped=0 flips=0 slot-hup=ok");
    return 0;
}
