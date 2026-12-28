// SPDX-License-Identifier: GPL-3.0-or-later
// Separate upstream mix process, shared memfd publication, true REC slot
// transfer and playback worker. No user media, device nodes or bridge edits.
#include "test_fox_audio_sink.h"
#include "../tools/boot-native/audio-source.h"
#include <spawn.h>
#include <sys/wait.h>

static int publication;
static char *writer;
static struct yas_source source;

static void mix(unsigned start, unsigned n, int new_run)
{
    char offset[16], count[16];
    snprintf(offset, sizeof(offset), "%u", start);
    snprintf(count, sizeof(count), "%u", n);
    char *cmd[] = {writer, offset, count, new_run ? "1" : "0", NULL};
    posix_spawn_file_actions_t files;
    assert(!posix_spawn_file_actions_init(&files));
    assert(!posix_spawn_file_actions_adddup2(&files, publication, 3));
    pid_t pid;
    assert(!posix_spawn(&pid, writer, &files, NULL, cmd, environ));
    assert(!posix_spawn_file_actions_destroy(&files));
    int status;
    assert(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0);
}

static void attach(int slot)
{
    int fd = fcntl(publication, F_DUPFD_CLOEXEC, 4);
    assert(fd >= 0 && !yas_attach(&source, slot, &fd) && fd == -1);
}

// Exercise accept_producer and its existing five SCM_RIGHTS slots.
static void session(void)
{
    int c[2], peer[CHANNELS], count;
    struct panel p = {.hz=60};
    struct client cl = {.index=MAP_FAILED};
    for (int i=0; i<CHANNELS; ++i) cl.fd[i]=cl.peer[i]=-1;
    for (int i=0; i<SLOTS; ++i) assert((p.dma[i]=eventfd(0,EFD_CLOEXEC))>=0);
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,c));
    struct ctrl_msg msg[] = {{CTRL_MSG_PRODUCER_HELLO,0},{CTRL_MSG_PICKUP_FDS,0}};
    assert(!send_all(c[0],msg,sizeof(msg)));
    assert(!accept_producer(&cl, &p, c[1]));
    struct screen_info screen;
    assert(!recv_all(c[0],msg,sizeof(msg[0])) && msg[0].type==CTRL_MSG_SCREEN_INFO);
    assert(!recv_all(c[0],&screen,sizeof(screen)));
    assert(recv_fds(c[0],msg,sizeof(msg[0]),peer,CHANNELS,&count)==sizeof(msg[0]));
    assert(count==5 && AUDIO==4 && msg[0].type==CTRL_MSG_FDS_READY);
    for (int i=0; i<CHANNELS; ++i) assert(fcntl(peer[i],F_SETFD,FD_CLOEXEC)==0);
    sender = peer[AUDIO];
    attach(sender);
    assert(yas_tick(&source)==0 && !source.map && !source.quantum);
    fault = PARTIAL;
    assert(ya_launch(&out,&cl.fd[AUDIO],path)==0);
    for (int i=0; !source.synced && i<1000; ++i) {
        assert(yas_tick(&source)==0);
        if (!source.synced) usleep(1000);
    }
    assert(source.quantum==256 && source.synced && !source.sent && !frames);
    assert(source.cursor==YAS_CAPACITY-30);

    mix(1,719,0);
    assert(yas_tick(&source)==256 && yas_tick(&source)==256 && yas_tick(&source)==207);
    progress(&frames,719);
    assert(frames==719 && source.sent==719 && writes==4);
    mix(900,53,1); // never play data from before the observed new run
    assert(yas_tick(&source)==0 && source.runs==2 && source.skipped==53);
    mix(720,81,0);
    assert(yas_tick(&source)==81);
    progress(&frames,800);
    mix(1,YAS_CAPACITY+1,0);
    assert(yas_tick(&source)==0 && source.skipped==53+YAS_CAPACITY+1);
    mix(801,222,0);
    assert(yas_tick(&source)==222);
    progress(&frames,1022);
    assert(source.sent==1022 && frames==1022);
    yas_release(&source);
    yas_release(&source);
    assert(fcntl(sender,F_GETFD)>=0); // the bridge still owns its fd
    for (int i=0; i<CHANNELS; ++i) close(peer[i]);
    ya_stop(&out);
    release(&cl);
    close(c[0]); close(c[1]);
    for (int i=0; i<SLOTS; ++i) close(p.dma[i]);
    assert(drops==1);
    puts("source: real_doIO=ok five_slots=ok frames=1022 quantum=256 wrap=ok new_run=ok lapped=ok short_write=ok");
}

static void send_format(int fd, unsigned rate, unsigned role, unsigned quantum)
{
    struct {struct audio_msg h; struct audio_format f;} pkt = {
        {AUDIO_MSG_FORMAT,sizeof(struct audio_format)}, {rate,2,AUDIO_FORMAT_S16LE,role,quantum}
    };
    assert(send(fd,&pkt,sizeof(pkt),MSG_NOSIGNAL)==sizeof(pkt));
}

static void errors(void)
{
    for (int i=0; i<5; ++i) {
        int p[2];
        assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,p));
        if (i==4) {
            int small=memfd_create("bad-size",MFD_CLOEXEC);
            assert(small>=0 && !ftruncate(small,YAS_SIZE-1));
            assert(!yas_attach(&source,p[0],&small));
        } else attach(p[0]);
        if (i==3) {
            send_format(p[1],48000,0,256);
            assert(!yas_tick(&source) && source.synced);
        }
        send_format(p[1], i==0 ? 44100:48000, i==1 ? AUDIO_ROLE_CAPTURE:0, i==2 ? 0:256);
        assert(yas_tick(&source)<0 && !source.attached && !source.map);
        char b;
        assert(recv(p[1],&b,1,MSG_DONTWAIT)<0 && errno==EAGAIN);
        close(p[0]); close(p[1]);
    }
    puts("source: reject=44100,capture,zero_quantum,second_format,bad_size");
}

static void pressure(void)
{
    int p[2], small=2048;
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,p));
    assert(!setsockopt(p[0],SOL_SOCKET,SO_SNDBUF,&small,sizeof(small)));
    attach(p[0]);
    send_format(p[1],48000,0,256);
    assert(!yas_tick(&source) && source.synced && !source.sent);
    mix(1,4096,0);
    while (yas_tick(&source)>0) assert(source.sent < 4096);
    uint64_t before = source.cursor;
    assert(source.sent && source.sent < 4096 && yas_tick(&source)==0 && source.cursor==before);
    char buf[2048];
    while (recv(p[1],buf,sizeof(buf),MSG_DONTWAIT)>0) {}
    assert(yas_tick(&source)==256 && source.cursor==before+256);
    close(p[1]);
    assert(yas_tick(&source)<0 && !source.attached);
    close(p[0]);
    puts("source: full_socket=ok resumed=ok peer_loss=ok borrowed_fd=ok");
}

int main(int argc,char **argv)
{
    alarm(15);
    assert(argc==2);
    writer=argv[1];
    publication=memfd_create("synthetic-ring",MFD_CLOEXEC);
    assert(publication>=0 && !ftruncate(publication,YAS_SIZE));
    mix(1,YAS_CAPACITY-30,1);
    session();
    errors();
    pressure();
    close(publication);
    return 0;
}
