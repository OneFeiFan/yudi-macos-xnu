// SPDX-License-Identifier: GPL-3.0-or-later
#define _GNU_SOURCE
#include "local.h"
#include "../route.h"
#include "socket_utils.h"
#include <stdlib.h>
#include <time.h>

struct al_session {
    struct aw_choice choices[AL_LIMIT], queued;
    uint64_t first, next;
    int count, socket;
    int64_t due;
    enum al_state state;
    bool muting;
};

static int64_t millis(void)
{
    struct timespec t;
    return clock_gettime(CLOCK_BOOTTIME,&t) ? -1 : (int64_t)t.tv_sec*1000+t.tv_nsec/1000000;
}
static void clear(struct al_session *s)
{
    while (s->count) close(s->choices[--s->count].control);
    if (s->queued.control>=0) {close(s->queued.control);s->queued.control=-1;}
}
static int al_revoke(struct al_session *s)
{
    clear(s);
    if (s->socket>=0) {
        shutdown(s->socket,SHUT_RDWR);
        close(s->socket);
        s->socket=-1;
    }
    s->state=AL_REVOKED;
    s->due=0;
    return -1;
}
void al_close(struct al_session *s)
{
    if (s) {al_revoke(s);free(s);}
}
struct al_session *al_grant(bool allowed)
{
    if (!allowed) return NULL;
    struct al_session *s=calloc(1,sizeof(*s));
    if (s) {
        s->next=1;
        s->socket=s->queued.control=-1;
        s->state=AL_STAGED;
    }
    return s;
}

static bool interactive(struct al_session *s)
{
    return s && s->state!=AL_PENDING && s->state!=AL_STARTING && s->state!=AL_WAIT_DISPLAY && s->state!=AL_REVOKED;
}

// Only control-node queries. No PCM open until Native receives confirmation.
// Do not expose a serial number or a driver-provided command/markup string.
static bool endpoint(struct aw_choice c,char *label)
{
    if (!aw_live(c)) return false;
    struct snd_pcm_info p={.device=c.address.device,.stream=SNDRV_PCM_STREAM_PLAYBACK};
    if (ioctl(c.control,SNDRV_CTL_IOCTL_PCM_INFO,&p) || p.card!=(int)c.address.card ||
        p.device!=c.address.device || p.stream!=SNDRV_PCM_STREAM_PLAYBACK || p.subdevice)
        return false;
    if (label) {
        unsigned n=0;
        for (;n<32 && p.name[n];n++) {
            unsigned ch=p.name[n];
            label[n]=(ch>='a' && ch<='z') || (ch>='A' && ch<='Z') ||
                     (ch>='0' && ch<='9') || ch==' ' || ch=='-' ? ch : '_';
        }
        label[n]=0;
    }
    return true;
}

int al_list(struct al_session *s,struct al_item items[AL_LIMIT])
{
    if (!interactive(s) || !items || s->next>UINT64_MAX-AL_LIMIT) return -1;
    clear(s);
    s->first=s->next;
    for (unsigned card=0;card<32 && s->count<AL_LIMIT;card++) {
        char name[48];
        snprintf(name,sizeof name,"/dev/snd/controlC%u",card);
        struct aw_choice c={{card,0},ya_snd_open(name,O_RDONLY)};
        if (c.control<0) continue;
        int device=-1;
        while (s->count<AL_LIMIT && aw_live(c)) {
            int last=device;
            if (ioctl(c.control,SNDRV_CTL_IOCTL_PCM_NEXT_DEVICE,&device) ||
                device<=last || device>31) break;
            c.address.device=(unsigned)device;
            struct al_item item={.ticket=s->next,.card=card,.device=(unsigned)device};
            if (!endpoint(c,item.label)) continue;
            int fd=fcntl(c.control,F_DUPFD_CLOEXEC,3);
            if (fd<0) break;
            s->choices[s->count]=(struct aw_choice){c.address,fd};
            items[s->count++]=item;
            ++s->next;
        }
        close(c.control);
    }
    return s->count;
}

static int commit(struct al_session *s,bool off)
{
    int64_t now=millis();
    if (now<0 || (!off && !endpoint(s->queued,NULL)) ||
        aw_select(s->socket,off ? NULL : &s->queued)) return al_revoke(s);
    clear(s);
    s->muting=off;
    s->due=now+3500;
    s->state=AL_PENDING;
    return 0;
}
int al_choose(struct al_session *s,uint64_t ticket)
{
    if (!interactive(s) || ticket<s->first || ticket-s->first>=(uint64_t)s->count) return -1;
    struct aw_choice picked=s->choices[ticket-s->first];
    int fd=fcntl(picked.control,F_DUPFD_CLOEXEC,3);
    clear(s);
    if (fd<0) return -1;
    s->queued=(struct aw_choice){picked.address,fd};
    if (s->state==AL_STAGED) return 0;
    return commit(s,false);
}
int al_off(struct al_session *s)
{
    if (!s || s->state==AL_REVOKED) return -1;
    clear(s);
    if (s->state==AL_STAGED || s->state==AL_STARTING || s->state==AL_WAIT_DISPLAY) return 0;
    if (s->state==AL_PENDING) {al_revoke(s);return 0;}
    return commit(s,true);
}

// Forked shell owner creates the pair so the exact peer PID validated by
// AUDIO-13 survives exec. Return only the controller end to the foreground.
static void owner(int pass,const char *shell,const char *script)
{
    int pair[2];
    if (socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair) ||
        send_fds(pass,"A",1,pair,1)) _exit(125);
    close(pass);
    close(pair[0]);
    if (pair[1]!=7) {
        if (dup2(pair[1],7)<0) _exit(125);
        close(pair[1]);
    } else if (fcntl(7,F_SETFD,0)) _exit(125);
    execl(shell,"sh",script,"run",(char *)NULL);
    _exit(127);
}

static pid_t start(struct al_session *s,bool allowed,const char *shell,const char *script)
{
    if (!s || !allowed || s->state!=AL_STAGED) return -1;
    int pass[2];
    if (socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pass)) return -1;
    pid_t child=fork();
    if (!child) {
        close(pass[0]);
        owner(pass[1],shell,script);
    }
    close(pass[1]);
    if (child<0) {close(pass[0]);return -1;}
    s->socket=pass[0];
    int64_t now=millis();
    if (now<0) al_revoke(s);
    else {s->state=AL_STARTING; s->due=now+180000;}
    return child;
}
pid_t al_start(struct al_session *s,bool permitted)
{
    const char *script="/system/bin/yudi-recovery-audio.sh";
    struct stat st;
    if (!permitted || geteuid()!=0 || lstat(script,&st) || !S_ISREG(st.st_mode) ||
        st.st_uid!=0 || (st.st_mode&0022)) return -1;
    return start(s,true,"/system/bin/sh",script);
}
int al_fd(const struct al_session *s)
{
    return s ? s->socket : -1;
}
int al_timeout(const struct al_session *s)
{
    if (!s || !s->due) return -1;
    int64_t now=millis();
    return now<0 || now>=s->due ? 0 : (int)(s->due-now);
}

enum al_state al_step(struct al_session *s)
{
    if (!s) return AL_UNAVAILABLE;
    if (s->socket<0) return s->state;
    struct pollfd p={s->socket,POLLIN,0};
    int n=poll(&p,1,0);
    if (!al_timeout(s) || (n<0 && errno!=EINTR)) goto fail;
    if (n<=0) return s->state;
    unsigned char status;
    if (s->state==AL_STARTING) {
        // Only our fork child can write this one message, then it immediately
        // closes the pass socket. POLLIN and POLLHUP can arrive together.
        int fd=-1,count=0;
        if (!(p.revents&POLLIN) || recv_fds(s->socket,&status,1,&fd,1,&count)!=1 ||
            count!=1 || status!='A') {if (fd>=0) close(fd); goto fail;}
        close(s->socket);
        s->socket=fd;
        s->state=AL_WAIT_DISPLAY;
        return s->state;
    }
    if (p.revents!=POLLIN || recv(p.fd,&status,1,MSG_TRUNC|MSG_DONTWAIT)!=1) goto fail;
    if (s->state==AL_WAIT_DISPLAY) {
        if (status!='R') goto fail;
        s->state=AL_OFF;
        s->due=0;
        if (s->queued.control>=0) commit(s,false);
        return s->state;
    }
    if (status==AW_LOST) {
        clear(s);
        if (s->state!=AL_PENDING) s->state=AL_UNPLUGGED;
        return s->state;
    }
    if (s->state!=AL_PENDING) goto fail;
    if (status==AW_REJECT) s->state=AL_REJECTED;
    else if (s->muting && status==AW_OFF) s->state=AL_OFF;
    else if (!s->muting && status==AW_ON) s->state=AL_PREPARED;
    else goto fail;
    s->due=0;
    return s->state;
fail:
    al_revoke(s);
    return AL_REVOKED;
}
