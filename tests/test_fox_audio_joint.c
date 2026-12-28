// SPDX-License-Identifier: GPL-3.0-or-later
// Synthetic ALSA + memfd publication, real selector and Anland channels.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>
static int data_pair[2];
static void ready(void)
{
    int fd=open("ready",O_CREAT|O_EXCL|O_WRONLY,0600);
    assert(fd>=0);
    close(fd);
}
#include "test_fox_audio_session.h"
#define commit menu_commit
#define ioctl fake_ioctl
#include "../tools/boot-menu/audio-work/launch/local.c"
#undef ioctl
#undef commit
// The bridge and REC are separate translation units on ARM64.
#define yp_start power_thread_unused
#include "../source/graphics/display-bridge/host.h"
#undef yp_start

static void recover_touch(void)
{
    int touch[2];
    assert(!pipe2(touch,O_NONBLOCK|O_CLOEXEC));
    struct pollfd pf[1+ACCESSORY_FDS+PEN_FDS]={{touch[0],POLLIN,POLLIN}};
    struct input i={.down=1,.changed=1,.tracking=27,.upkey=1,.shortcut={.ready=true}};
    i.x.maximum=i.y.maximum=100;
    i.x.value=23;
    i.y.value=42;
    assert(!emit(&i,data_pair[0]));
    // A stale queued move is discarded. There is no surviving touch slot.
    struct input_event e={.type=EV_ABS,.code=ABS_MT_POSITION_X,.value=89};
    assert(write(touch[1],&e,sizeof e)==sizeof e);
    struct yk_hotplug hub={.sampled=true,.offset_upper=-3000000000LL};
    struct yp_reader pens={0};
    assert(!yr_resume(&i,&hub,&pens,pf,1,data_pair[0],1));
    assert(!i.sent && !i.discard && !i.shortcut.ready && !i.upkey);
    struct InputEvent in[2];
    for (int n=0;n<2;n++) {
        struct data_msg header;
        assert(!recv_all(data_pair[1],&header,sizeof header));
        assert(header.type==DATA_MSG_INPUT_EVENT && header.size==sizeof in[n]);
        assert(!recv_all(data_pair[1],&in[n],sizeof in[n]));
        assert(in[n].type==INPUT_TYPE_TOUCH);
    }
    assert(in[0].touch.action==INPUT_ACTION_DOWN && in[1].touch.action==INPUT_ACTION_UP);
    assert(in[0].touch.x==in[1].touch.x && in[0].touch.y==in[1].touch.y);
    close(touch[0]); close(touch[1]);
}

static void power_and_keys(void)
{
    (void)power_thread_unused; // do not start a sysfs reader
    struct timespec now;
    assert(!clock_gettime(CLOCK_BOOTTIME,&now));
    int pipefd[2];
    assert(!pipe2(pipefd,O_NONBLOCK|O_CLOEXEC));
    struct bridge_keyboard kb={.pending=true};
    struct yp_sample sample={.flags=YP_UNKNOWN_PERCENT};
    uint64_t last=0, boot=yp_ms(now);
    assert(boot>3000 && yp_stamp(&sample,boot,boot-3000,1700000000,1,&last));
    assert(sample.flags&YP_WAKE);
    yp_latest.sample=sample;
    yp_latest.pending=1;
    yp_drain(&kb,pipefd[1]);
    assert(yp_latest.pending); // respect incomplete keyboard records
    bridge_keyboard_flush(&kb,pipefd[1]);
    yp_drain(&kb,pipefd[1]);
    assert(!yp_latest.pending);
    bridge_keyboard_key(&kb,pipefd[1],KEY_A,true);
    bridge_keyboard_key(&kb,pipefd[1],KEY_A,false);
    struct bridge_key_record prefix,suffix[4];
    struct yp_record actual[4],expect[4];
    assert(read(pipefd[0],&prefix,sizeof prefix)==sizeof prefix && prefix.code==SYN_DROPPED);
    assert(read(pipefd[0],actual,sizeof actual)==sizeof actual);
    yp_encode(expect,yp_latest.sequence,sample);
    assert(!memcmp(expect,actual,sizeof actual));
    assert(read(pipefd[0],suffix,sizeof suffix)==sizeof suffix);
    assert(suffix[0].code==KEY_A && suffix[0].value==1 && suffix[2].code==KEY_A && !suffix[2].value);
    close(pipefd[0]); close(pipefd[1]);
}

static int native_child(void)
{
    assert(!strcmp(getenv("YUDI_REC_ARC"),"1") && !strcmp(getenv("YUDI_REC_ROUTE_FD"),"7"));
    assert(!getenv("YUDI_REC_PLAYBACK") && fcntl(8,F_GETFD)==-1);
    aw_selector=aw_inherit();
    assert(aw_selector==7);
    anland_device d={.fd=-1};
    start_session(&d);
    // Existing DATA first advertises scanout buffers, never audio.
    int descriptors[SLOTS],count=0;
    struct data_msg message;
    struct buf_info buffers[SLOTS];
    assert(recv_fds(data_pair[1],&message,sizeof message,descriptors,SLOTS,&count)==sizeof message);
    assert(message.type==DATA_MSG_BUFS_READY && message.size==sizeof buffers && count==SLOTS);
    assert(!recv_all(data_pair[1],buffers,sizeof buffers));
    for (int i=0;i<SLOTS;++i) close(descriptors[i]);
    publication=memfd_create("joint-playback",MFD_CLOEXEC);
    assert(publication>=0 && !ftruncate(publication,YAS_SIZE));
    unsigned char *area=mmap(NULL,YAS_SIZE,PROT_READ|PROT_WRITE,MAP_SHARED,publication,0);
    assert(area!=MAP_FAILED);
    *(uint64_t *)(area+YAS_RUNS)=1;
    *(uint32_t *)area=YAS_MAGIC;
    arc_pump(&arc,&d,201);
    assert(arc.clock.started);
    for (int i=0;i<1200 && arc.clock.synced_run!=1;++i) usleep(1000);
    assert(arc.clock.synced_run==1);
    int16_t *ring=(void *)(area+YAS_RING);
    for (int i=0;i<64;++i) {ring[i*2]=i+1; ring[i*2+1]=-i-1;}
    __atomic_store_n((uint64_t *)(area+YAS_WRITTEN),64,__ATOMIC_RELEASE);
    progress(&frames,64);
    assert(!arc.clock.exited);
    ++sleep_seconds;
    recover_touch();
    power_and_keys();
    int done=open("played",O_CREAT|O_EXCL|O_WRONLY,0600);
    assert(done>=0); close(done);
    for (int i=0;i<1500 && !arc.clock.exited;++i) usleep(1000);
    assert(arc.clock.exited && frames==64);
    end_session(&d);
    assert(!munmap(area,YAS_SIZE));
    recover_touch();
    power_and_keys();
    close(data_pair[0]); close(data_pair[1]);
    puts("DATA touch up, keyboard repair, wake power x4 before and after slot 4 HUP; 64 stereo frames");
    return 0;
}

int main(int argc,char **argv)
{
    alarm(9);
    if (argc==2 && !strcmp(argv[1],"display")) return native_child();
    assert(argc==1);
    struct al_item item[AL_LIMIT];
    struct al_session *s=al_grant(true);
    assert(s && al_list(s,item)==1 && item[0].card==1 && item[0].device==2);
    assert(!al_choose(s,item[0].ticket));
    pid_t pid=start(s,true,"/bin/sh","owner.sh");
    assert(pid>0);
    for (int i=0;i<2000 && al_step(s)!=AL_PREPARED;++i) {
        assert(s->state!=AL_REVOKED && s->state!=AL_REJECTED);
        usleep(1000);
    }
    assert(s->state==AL_PREPARED);
    for (int i=0;i<1800 && access("played",F_OK);++i) usleep(1000);
    assert(!access("played",F_OK));
    al_close(s);
    int status;
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && WEXITSTATUS(status)==0);
    puts("staged C1D2p -> shell FD 7 -> pinned control -> Anland 5 slots -> ARC -> USB mock -> revoke");
    return 0;
}
