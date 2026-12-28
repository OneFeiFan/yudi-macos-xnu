// SPDX-License-Identifier: GPL-3.0-or-later
// One actual native handshake, input readers, selector and playback worker.
// Only fake devices, integer stereo ramps and anonymous local channels.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

static atomic_uint suspended, entered, refusals, drains;
static atomic_bool hold;
static atomic_uint allowed_card;
#define YUDI_TEST_AUDIO_SWITCH 1
static int switch_field(const char *name)
{
    (void)name;
    assert(!"unexpected sysfs probe");
    return -1;
}
static ssize_t switch_link(const char *name, char *buf, size_t n)
{
    (void)name; (void)buf; (void)n;
    assert(!"unexpected replug tracking");
    return -1;
}

static int proof(unsigned card)
{
    int pipefd[2];
    unsigned char bytes[4]={card,card,card,card};
    assert(!pipe2(pipefd,O_NONBLOCK|O_CLOEXEC));
    assert(write(pipefd[1],bytes,sizeof bytes)==sizeof bytes);
    close(pipefd[1]);
    return pipefd[0];
}
static ssize_t observe(int fd, void *buf, size_t len, int flags)
{
    ssize_t n=recv(fd,buf,len,flags);
    if (len==1 && flags==(MSG_DONTWAIT|MSG_TRUNC) && n<0 && errno==EAGAIN) ++drains;
    return n;
}
#define recv observe
#include "test_fox_audio_sink.h"
#undef recv

static void quiet(int fd)
{
    struct pollfd p={fd,POLLIN,0};
    assert(!poll(&p,1,0));
}

static void connect_slots(void)
{
    int channel[CHANNELS], control[2], count, fds[SLOTS];
    struct client cl={.index=MAP_FAILED};
    struct panel panel={.hz=60};
    for (int i=0;i<CHANNELS;i++) cl.fd[i]=cl.peer[i]=-1;
    for (int i=0;i<SLOTS;i++) assert((panel.dma[i]=eventfd(0,EFD_CLOEXEC))>=0);
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,control));
    struct ctrl_msg hello[]={{CTRL_MSG_PRODUCER_HELLO,0},{CTRL_MSG_PICKUP_FDS,0}};
    assert(!send_all(control[0],hello,sizeof hello));
    assert(!accept_producer(&cl,&panel,control[1]));
    struct screen_info screen;
    assert(!recv_all(control[0],hello,sizeof hello[0]) && hello[0].type==CTRL_MSG_SCREEN_INFO);
    assert(!recv_all(control[0],&screen,sizeof screen));
    assert(recv_fds(control[0],hello,sizeof hello[0],channel,CHANNELS,&count)==sizeof hello[0]);
    assert(count==5 && DATA==2 && AUDIO==4 && hello[0].type==CTRL_MSG_FDS_READY);
    struct data_msg msg;
    struct buf_info buffers[SLOTS];
    assert(recv_fds(channel[DATA],&msg,sizeof msg,fds,SLOTS,&count)==sizeof msg);
    assert(count==SLOTS && msg.type==DATA_MSG_BUFS_READY && msg.size==sizeof buffers);
    assert(!recv_all(channel[DATA],buffers,sizeof buffers));
    for (int i=0;i<SLOTS;i++) {close(panel.dma[i]); close(fds[i]);}
    data[0]=cl.fd[DATA]; cl.fd[DATA]=-1;
    data[1]=channel[DATA]; sender=channel[AUDIO];
    for (int i=0;i<CHANNELS;i++) if (i!=AUDIO && i!=DATA) close(channel[i]);
    close(control[0]); close(control[1]);
    assert(!aw_launch(&out,&cl.fd[AUDIO]) && cl.fd[AUDIO]<0);
    release(&cl);
}

static void expect_choice(int fd, unsigned code)
{
    unsigned char ack;
    assert(recv(fd,&ack,1,MSG_TRUNC)==1 && ack==code);
}

static void samples(int base)
{
    struct {struct audio_msg msg;short pcm[128];} m={{AUDIO_MSG_PCM,sizeof m.pcm},{0}};
    for (int i=0;i<64;i++) {
        m.pcm[2*i]=base+i+1;
        m.pcm[2*i+1]=-m.pcm[2*i];
    }
    assert(send(sender,&m,sizeof m,MSG_NOSIGNAL)==sizeof m);
}

#define DOWN(k) EVT(EV_KEY,k,1)
#define UP(k) EVT(EV_KEY,k,0)
static void chord(int mod,int usage)
{
    WRITE(0,DOWN(usage),DOWN(mod),SYNC,UP(mod),UP(usage),SYNC);
    accessory();
    key(mod,INPUT_ACTION_DOWN); key(usage,INPUT_ACTION_DOWN);
    key(usage,INPUT_ACTION_UP); key(mod,INPUT_ACTION_UP);
    empty();
}

static void replay(int ctl)
{
    assert(!mkdir("events",0700));
    for (int i=0;i<BASE;++i) {
        int f[2];
        assert(!pipe2(f,O_NONBLOCK|O_CLOEXEC));
        ev[i]=(struct pollfd){f[0],POLLIN,0}; chassis[i]=f[1];
    }
    add(0); add(1);
    assert(!yk_start(&hub,keys,data[0],"events"));
    assert(!yp_start(&tools,pen,data[0],"events",true));
    assert(!boundary(0));
    // A real input report on the control channel is not a choice.
    struct input_event not_a_choice=DOWN(KEY_SPACE);
    assert(send(ctl,&not_a_choice,sizeof not_a_choice,0)==sizeof not_a_choice);
    expect_choice(ctl,AW_REJECT);
    chord(KEY_LEFTMETA,KEY_S);
    WRITE(0,DOWN(KEY_TAB),DOWN(KEY_LEFTMETA),SYNC,DOWN(KEY_W));
    WRITE(1,PRESS,SYNC);
    accessory(); frame(TIP);
    key(KEY_LEFTMETA,INPUT_ACTION_DOWN); key(KEY_TAB,INPUT_ACTION_DOWN);
    empty(); quiet(sender);
    assert(!opens && !frames && !in.request && hub.keys.held==2 && hub.keys.count==1);
    // Explicit, pinned USB playback only. Valid choice is issued by this
    // fixture, not by any evdev or keyboard shortcut.
    struct aw_choice choice;
    assert(aw_offer("/dev/snd/pcmC1D2c",&choice)<0);
    allowed_card=1;
    assert(!aw_offer(path,&choice));
    assert(!aw_select(ctl,&choice));
    close(choice.control);
    expect_choice(ctl,AW_ON);
    struct {struct audio_msg msg; struct audio_format fmt;} fmt;
    assert(recv(sender,&fmt,sizeof fmt,MSG_TRUNC)==sizeof fmt);
    assert(fmt.msg.type==AUDIO_MSG_FORMAT && fmt.fmt.rate==48000 && opens==1);

    hold=true;
    samples(900);
    progress(&entered,1);
    samples(700);
    // A held USB PREPARE must not block keyboard and pen readers. The
    // hardware retains the nib across the resume and loses key releases.
    tip=true;
    WRITE(0,SYNC);
    asleep+=8*3600;
    WRITE(0,EVT(EV_KEY,KEY_TAB,2),DOWN(KEY_SPACE),DOWN(KEY_LEFTCTRL),SYNC,
            UP(KEY_LEFTCTRL),UP(KEY_SPACE),SYNC);
    accessory();
    key(KEY_TAB,INPUT_ACTION_UP); key(KEY_LEFTMETA,INPUT_ACTION_UP);
    frame(TABLET_FLAG_CANCELED);
    key(KEY_LEFTCTRL,INPUT_ACTION_DOWN); key(KEY_SPACE,INPUT_ACTION_DOWN);
    key(KEY_SPACE,INPUT_ACTION_UP); key(KEY_LEFTCTRL,INPUT_ACTION_UP);
    empty();
    WRITE(1,EVT(EV_ABS,ABS_PRESSURE,200),SYNC);
    accessory(); empty();
    tip=false;
    WRITE(1,LEAVE,SYNC,PRESS,SYNC);
    accessory(); frame(0); frame(TIP); empty();
    assert(!hub.keys.held && !hub.keys.count && !frames && !in.request);
    quiet(ctl);
    hold=false;
    progress(&drains,1);
    samples(800);
    progress(&drains,2);
    samples(0);
    progress(&frames,64);
    assert(refusals==2 && suspended==2 && opens==1 && writes==1 && frames==64);
    chord(KEY_RIGHTMETA,KEY_TAB);

    // Revoke on the same control socket. Only the audio channel carries PARK.
    assert(!aw_select(ctl,NULL));
    struct audio_msg park;
    assert(recv(sender,&park,sizeof park,MSG_TRUNC)==sizeof park && park.type==ARC_PARK && !park.size);
    assert(send(sender,&park,sizeof park,MSG_NOSIGNAL)==sizeof park);
    expect_choice(ctl,AW_OFF);
    WRITE(1,LEAVE,SYNC);
    accessory(); frame(0); empty();
    asleep+=2;
    chord(KEY_LEFTCTRL,KEY_SPACE);
    assert(opens==1 && writes==1 && frames==64 && !in.request);
    quiet(ctl); quiet(sender);
    // Mislabel an old pin as a new card. The old USB authorization and
    // fresh keyboard activity must not route PCM to the new endpoint.
    allowed_card=0;
    assert(!aw_offer(path,&choice));
    choice.address.card=4;
    assert(!aw_select(ctl,&choice));
    close(choice.control);
    expect_choice(ctl,AW_REJECT);
    chord(KEY_LEFTMETA,KEY_S);
    quiet(sender);
    assert(opens==1 && frames==64);

    allowed_card=4;
    assert(!aw_offer("/dev/snd/pcmC4D2p",&choice));
    assert(!aw_select(ctl,&choice));
    close(choice.control);
    struct audio_msg resume;
    assert(recv(sender,&resume,sizeof resume,MSG_TRUNC)==sizeof resume);
    assert(resume.type==ARC_RESUME && !resume.size);
    // Delay the producer's ACK until one whole new input chord arrives.
    chord(KEY_LEFTMETA,KEY_S);
    assert(frames==64 && opens==2);
    assert(send(sender,&resume,sizeof resume,MSG_NOSIGNAL)==sizeof resume);
    expect_choice(ctl,AW_ON);
    samples(64);
    progress(&frames,128);
    assert(writes==2 && frames==128 && opens==2);
    quiet(ctl); quiet(sender);
    ya_stop(&out);
    assert(out.stop<0);
    chord(KEY_LEFTMETA,KEY_S);
    assert(!yp_stop(&tools,pen,data[0]) && !yk_release(&hub.keys,data[0]));
    empty();
    for (int i=0;i<TOTAL;i++) close_fd(&ev[i].fd);
    for (int i=0;i<BASE;i++) close(chassis[i]);
    for (int i=0;i<2;i++) {close(writer[i]); close(data[i]);}
    close(sender);
    close(ctl);
}

int main(void)
{
    alarm(12);
    assert(aw_inherit()==-1);
    int ctl[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,ctl));
    char fd[32];
    snprintf(fd,sizeof fd,"%d",ctl[1]);
    assert(!setenv("YUDI_REC_ROUTE_FD",fd,1) && !setenv("YUDI_REC_ARC","1",1));
    assert(aw_inherit()==-2);
    // The anonymous route endpoint must actually originate from the parent.
    pid_t child=fork();
    assert(child>=0);
    if (child==0) {
        alarm(10);
        aw_selector=aw_inherit();
        assert(aw_selector==ctl[1]);
        connect_slots();
        replay(ctl[0]);
        return 0;
    }
    close(ctl[0]); close(ctl[1]);
    int status;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==0);
    puts("DATA=2 AUDIO=4, inherited selector, rejected evdev as choice, no implicit USB");
    puts("8h input clock jump during stalled PREPARE, ordered Ctrl+Space, pen cancel/lift");
    puts("ESTRPIPE x2, EAGAIN x2, one C1 open, fresh stereo 64 frames, PARK/OFF");
    puts("old C1 handle denied as C4, keyboard during RESUME, explicit C4 gets 64 more, input survives");
    return 0;
}
