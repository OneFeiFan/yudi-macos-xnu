// SPDX-License-Identifier: GPL-3.0-or-later
// Host-only. Only ALSA discovery and the target shell are simulated.
// Real AUDIO-14 list, ticket, fd, owner and acknowledgement code.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <sound/asound.h>

static atomic_int hold,started,expired;
static int simulate_open(const char *path,int flags)
{
    assert((flags&O_ACCMODE)==O_RDONLY && (flags&O_NONBLOCK) && (flags&O_NOFOLLOW));
    int card;
    assert(sscanf(path,"/dev/snd/controlC%d",&card)==1);
    started=1;
    while (hold) usleep(500);
    if (card!=1 && card!=4) {errno=ENOENT;return -1;}
    unsigned char id[20];
    int pair[2];
    assert(!pipe2(pair,O_CLOEXEC|O_NONBLOCK));
    memset(id,card,sizeof id);
    assert(write(pair[1],id,sizeof id)==sizeof id);
    close(pair[1]);
    return pair[0];
}
static int simulate_stat(int fd,struct stat *st)
{
    assert(fd>=0);
    *st=(struct stat){.st_mode=S_IFCHR,.st_rdev=makedev(116,0)};
    return 0;
}
static int simulate_ioctl(int fd,unsigned long type,void *out)
{
    unsigned char card;
    assert(read(fd,&card,1)==1);
    if (expired) {errno=ENODEV;return -1;}
    if (type==SNDRV_CTL_IOCTL_CARD_INFO) {
        struct snd_ctl_card_info *i=out;
        i->card=card;
        strcpy((char *)i->driver,"USB-Audio");
    } else if (type==SNDRV_CTL_IOCTL_PCM_NEXT_DEVICE) {
        int *device=out;
        *device=*device<0 ? 2 : -1;
    } else {
        assert(type==SNDRV_CTL_IOCTL_PCM_INFO);
        struct snd_pcm_info *i=out;
        assert(i->stream==SNDRV_PCM_STREAM_PLAYBACK && i->device==2);
        i->card=card;
        strcpy((char *)i->name,card==1?"First":"Second<%>");
    }
    return 0;
}

#define open simulate_open
#define fstat simulate_stat
#define ioctl simulate_ioctl
#define al_start unused_al_start
#include "tools/boot-menu/audio-work/launch/local.c"
#undef al_start
#undef ioctl
#undef fstat
#undef open

void usb_hold(int flag) {started=0;hold=flag;}
int usb_seen(void) {return started;}
void usb_expire(int flag) {expired=flag;}
int usb_calls;
pid_t al_start(struct al_session *s,bool allowed)
{
    ++usb_calls;
    return start(s,allowed,"/bin/sh","owner.sh");
}
int usb_peer(void)
{
    alarm(5);
    const char *mode=getenv("USB_TEST");
    if (!strcmp(mode,"failure")) return 72;
    assert(write(7,"R",1)==1);
    unsigned char body[3];
    int fd=-1,count=0;
    int size=recv_fds(7,body,3,&fd,1,&count);
    if (!strcmp(mode,"stale")) {
        assert(size<0 && fd==-1);
        return 0;
    }
    assert(size==3 && count==1 && fd>=0);
    unsigned char pin;
    assert(read(fd,&pin,1)==1 && pin==4);
    assert(body[0]==1 && body[1]==4 && body[2]==2);
    close(fd);
    int check=open("selected",O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
    assert(check>=0);
    close(check);
    if (!strcmp(mode,"ok")) {
        assert(write(7,"1",1)==1);
        usleep(30000);
    } else {
        if (!strcmp(mode,"lost")) assert(write(7,"1",1)==1 && write(7,"-",1)==1);
        else assert(!strcmp(mode,"reject") && write(7,"!",1)==1);
        // Owner still running. The UI must revoke without waiting for exit.
        assert(!read(7,body,1));
    }
    return 0;
}
