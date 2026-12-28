// SPDX-License-Identifier: GPL-3.0-or-later
// The test runs only in the disposable projection. All ioctl and sound-node
// calls below are backed by synthetic pipes or eventfds.
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <unistd.h>
#include <fcntl.h>
#include <string.h>
#include <signal.h>
#include <sys/wait.h>
#include <stdatomic.h>
#include <sound/asound.h>
static int ttl=30;
static int proof(unsigned card)
{
    if (card!=1 && card!=3 && card!=4) {errno=ENOENT;return -1;}
    int p[2];
    assert(!pipe2(p,O_NONBLOCK|O_CLOEXEC));
    unsigned char msg[32];
    memset(msg,card,sizeof msg);
    assert(write(p[1],msg,ttl)==ttl);
    close(p[1]);
    return p[0];
}
static int switch_field(const char *path)
{
    (void)path;assert(!"sysfs");return -1;
}
static ssize_t switch_link(const char *path,char *buf,size_t n)
{
    (void)path;(void)buf;(void)n;assert(!"sysfs");return -1;
}
static int flow_write(struct snd_xferi *,unsigned,atomic_bool *,atomic_uint *);
#define YUDI_TEST_AUDIO_FLOW 1
#define YUDI_TEST_AUDIO_SWITCH 1
#include "test_fox_audio_sink.h"

#define ioctl fake_ioctl
#define commit launch_commit
#include "../tools/boot-menu/audio-work/launch/local.c"
#undef ioctl
#undef commit

static int flow_write(struct snd_xferi *x,unsigned seq,atomic_bool *xr,atomic_uint *accepted)
{
    (void)seq;(void)xr;
    if (test_card==4) {errno=ENODEV;return -1;}
    assert(test_card==1 && x->frames==32);
    for (int i=0;i<64;++i) assert(((int16_t *)x->buf)[i]==i);
    x->result=32;
    *accepted+=32;
    return 0;
}
static void mark(const char *name)
{
    int fd=open(name,O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC,0600);
    assert(fd>=0);
    close(fd);
}
static void checkfile(const char *name)
{
    for (int i=0;i<1800 && access(name,F_OK);i++) usleep(1000);
    assert(!access(name,F_OK));
}
static int display_child(void)
{
    assert(!strcmp(getenv("YUDI_REC_ARC"),"1") && !strcmp(getenv("YUDI_REC_ROUTE_FD"),"7"));
    assert(!getenv("YUDI_REC_MUTE") && !getenv("YUDI_REC_REPLUG") && !getenv("YUDI_REC_PLAYBACK"));
    assert(fcntl(8,F_GETFD)==-1);
    aw_selector=aw_inherit();
    assert(aw_selector==7);
    int slot[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,slot));
    sender=slot[0];
    assert(!aw_launch(&out,&slot[1]) && slot[1]==-1);
    mark("native-ready");
    // The synthetic producer acknowledges park/resume. No device file is
    // ever opened. In one switch scenario one buffer is sent after resume.
    bool format=false;
    for (;;) {
        struct pollfd p={sender,POLLIN,0};
        assert(poll(&p,1,6000)==1);
        if (p.revents&POLLHUP) break;
        struct {struct audio_msg header; struct audio_format format;} m;
        ssize_t n=recv(sender,&m,sizeof m,MSG_TRUNC);
        if (n==0) break;
        if (n==sizeof m && m.header.type==AUDIO_MSG_FORMAT) {
            assert(!format && m.format.rate==48000);
            format=true;
            mark("format");
        } else {
            assert(format && n==sizeof(m.header) && !m.header.size);
            assert(m.header.type==ARC_PARK || m.header.type==ARC_RESUME);
            assert(send(sender,&m.header,sizeof(m.header),MSG_NOSIGNAL)==sizeof(m.header));
            if (m.header.type==ARC_RESUME) {
                struct {struct audio_msg msg;int16_t samples[64];} samples={{AUDIO_MSG_PCM,128},{0}};
                for (int i=0;i<64;i++) samples.samples[i]=i;
                assert(send(sender,&samples,sizeof samples,MSG_NOSIGNAL)==sizeof samples);
            }
        }
    }
    ya_stop(&out);
    close(sender);
    if (frames) {progress(&frames,32); mark("resumed");}
    if (!format) assert(!opens);
    mark("released");
    return 0;
}

static int role(const char *name)
{
    if (!strcmp(name,"display")) return display_child();
    // No inherited audio socket in preflight, bridge or monitor helpers.
    int sockets=0;
    for (int i=3;i<128;i++) {
        struct stat st;
        if (!fstat(i,&st) && S_ISSOCK(st.st_mode)) ++sockets;
    }
    assert(!sockets && !getenv("YUDI_REC_ROUTE_FD"));
    if (!strcmp(name,"bridge")) {
        assert(!strcmp(getenv("YUDI_REC_ARC"),"1") && fcntl(8,F_GETFD)==-1);
    } else {
        assert(!getenv("YUDI_REC_ARC"));
        if (!strcmp(name,"after")) assert(fcntl(8,F_GETFD)==-1);
        else assert(fcntl(8,F_GETFD)>=0);
        if (!strcmp(name,"pidcheck")) {
            checkfile("native-ready");
            FILE *f=fopen("native.pid","r");
            int id;
            assert(f && fscanf(f,"%d",&id)==1 && id>1 && !kill(id,0));
            fclose(f);
        }
    }
    return 0;
}

static void wait_state(struct al_session *s,enum al_state expected)
{
    for (unsigned i=0;i<100 && al_step(s)!=expected;i++) {
        if (s->state==AL_REVOKED) break;
        struct pollfd watch={al_fd(s),POLLIN,0};
        assert(poll(&watch,1,50)>=0);
    }
    if (s->state!=expected) {
        fprintf(stderr,"expected %d, got %d\n",expected,s->state);
        assert(0);
    }
}
static void collect(pid_t pid)
{
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && !WEXITSTATUS(status));
    checkfile("released");checkfile("returned");
}
static void reset(void)
{
    const char *files[]={"released","returned","format","native-ready","resumed"};
    for (size_t i=0;i<sizeof files/sizeof *files;i++) {
        int n=unlink(files[i]);
        assert(!n || errno==ENOENT);
    }
}

int main(int argc,char **argv)
{
    alarm(18);
    if (argc==2) return role(argv[1]);
    assert(!setenv("YUDI_REC_REPLUG","1",1) && !setenv("YUDI_REC_MUTE","1",1) &&
           !setenv("YUDI_REC_PLAYBACK","/dev/snd/pcmC1D2p",1));
    assert(!al_grant(false));
    struct al_item item[AL_LIMIT];
    struct al_session *s=al_grant(true);
    assert(s && al_start(s,false)<0 && al_fd(s)<0);
    assert(al_list(s,item)==2);
    uint64_t stale=item[0].ticket;
    assert(al_list(s,item)==2 && al_choose(s,stale)<0);
    assert(item[0].card==1 && item[1].card==4 && item[0].device==2);
    assert(!strcmp(item[0].label,"Test USB__1_"));
    pid_t pid=start(s,true,"/bin/sh","owner.sh");
    assert(pid>0);
    wait_state(s,AL_OFF);
    assert(access("format",F_OK) && al_timeout(s)==-1);
    assert(!al_choose(s,item[0].ticket));
    assert(al_choose(s,item[1].ticket)<0);
    wait_state(s,AL_PREPARED);
    checkfile("format");
    assert(al_list(s,item)==2 && !al_choose(s,item[1].ticket));
    wait_state(s,AL_PREPARED);
    wait_state(s,AL_UNPLUGGED);
    assert(al_list(s,item)==2 && !al_choose(s,item[0].ticket));
    wait_state(s,AL_PREPARED);
    usleep(80000);
    assert(!al_off(s));
    wait_state(s,AL_OFF);
    al_close(s);
    collect(pid);
    checkfile("resumed");
    reset();
    // Expire the read-only proof before the launch completes.
    s=al_grant(true);
    ttl=3;
    assert(al_list(s,item)==2 && !al_choose(s,item[0].ticket));
    ttl=30;
    pid=start(s,true,"/bin/sh","owner.sh");
    assert(pid>0);
    wait_state(s,AL_REVOKED);
    al_close(s);
    collect(pid);
    assert(access("format",F_OK));
    reset();
    // Parent dies without invoking any destructor after audible preparation.
    pid_t parent=fork();
    assert(parent>=0);
    if (!parent) {
        s=al_grant(true);
        assert(al_list(s,item)==2 && !al_choose(s,item[0].ticket));
        assert(start(s,true,"/bin/sh","owner.sh")>0);
        wait_state(s,AL_PREPARED);
        checkfile("format");
        _exit(43);
    }
    int status;
    assert(waitpid(parent,&status,0)==parent && WIFEXITED(status) && WEXITSTATUS(status)==43);
    checkfile("released");checkfile("returned");
    puts("offline launcher: denied, unselected, stale ticket and stale pin rejected, 2 USB playback "
         "choices, no inherited route outside native, lock preserved, 1->4->lost->1->off, parent death released");
    return 0;
}
