// SPDX-License-Identifier: GPL-3.0-or-later
// An optional worker-local lease on the interface selected for this session.
// Never persist USB identifiers, infer a device from its card number alone,
// or open an alternative playback route.
#pragma once
#include "arc-replug.h"
#include <strings.h>

struct arc_usb {
    char link[256], vendor[5], product[5], serial[128];
};

static inline bool arc_field(unsigned card,const char *name,char *dst,size_t capacity)
{
    char path[96];
    snprintf(path,sizeof(path),"/sys/class/sound/card%u/device/../%s",card,name);
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return false;
    char buf[130];
    ssize_t n=read(fd,buf,sizeof(buf));
    close(fd);
    if (n<2 || (size_t)n>capacity || buf[n-1]!='\n') return false;
    for (ssize_t i=0;i<n-1;++i)
        if (buf[i]<'!' || buf[i]>'~') return false;
    memcpy(dst,buf,n-1);
    dst[n-1]=0;
    return true;
}

static inline bool arc_usb_id(unsigned card,const struct arc_usb *wanted,struct arc_usb *id)
{
    char path[64];
    *id=(struct arc_usb){0};
    snprintf(path,sizeof(path),"/sys/class/sound/card%u/device",card);
    ssize_t n=readlink(path,id->link,sizeof(id->link));
    if (n<=0 || n>=(ssize_t)sizeof(id->link)) return false;
    const char *leaf=strrchr(id->link,'/');
    if (!leaf || !strchr(leaf,':') || (wanted && strcmp(id->link,wanted->link))) return false;
    if (!arc_field(card,"idVendor",id->vendor,sizeof(id->vendor)) ||
        !arc_field(card,"idProduct",id->product,sizeof(id->product)) ||
        !arc_field(card,"serial",id->serial,sizeof(id->serial))) return false;
    const char hex[]="0123456789abcdefABCDEF";
    if (strspn(id->vendor,hex)!=4 || strspn(id->product,hex)!=4 ||
        !strcmp(id->vendor,"0000") || !strcmp(id->product,"0000")) return false;
    // Common unset/placeholder serials are not stable identities.
    const char repeated[]={id->serial[0],0};
    size_t len=strlen(id->serial);
    if (len<6 || strspn(id->serial,repeated)==len ||
        !strcasecmp(id->serial,"unknown") || !strcasecmp(id->serial,"default") ||
        !strcasecmp(id->serial,"serial") || !strcasecmp(id->serial,"no_serial") ||
        !strncasecmp(id->serial,"123456789abcdef",len) ||
        !strncasecmp(id->serial,"0123456789abcdef",len) ||
        !strcasecmp(id->serial,"1234567890")) return false;
    return !wanted || (!strcmp(id->vendor,wanted->vendor) && !strcmp(id->product,wanted->product) &&
                        !strcmp(id->serial,wanted->serial));
}

static inline int arc_barrier(int stop,int slot,uint32_t type)
{
    struct audio_msg op={.type=type};
    if (send(slot,&op,sizeof(op),MSG_NOSIGNAL|MSG_DONTWAIT)!=(ssize_t)sizeof(op)) return -1;
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC,&t)) return -1;
    int64_t deadline=arc_nanos(t)+2000000000LL;
    for (;;) {
        if (clock_gettime(CLOCK_MONOTONIC,&t)) return -1;
        int64_t remaining=deadline-arc_nanos(t);
        if (remaining<=0) return -1;
        struct pollfd p[2]={{stop,POLLIN,0},{slot,POLLIN,0}};
        int n=poll(p,2,(int)((remaining+999999)/1000000));
        if (n<0 && errno==EINTR) continue;
        if (n<=0 || p[0].revents || p[1].revents!=POLLIN) return -1;
        struct audio_msg ack;
        ssize_t bytes=recv(slot,&ack,sizeof(ack),MSG_DONTWAIT|MSG_TRUNC);
        if (bytes<0 && errno==EINTR) continue;
        if (bytes<(ssize_t)sizeof(ack)) return -1;
        if (bytes==(ssize_t)sizeof(ack) && ack.type==type && !ack.size) return 0;
        if (type!=ARC_PARK || ack.type!=AUDIO_MSG_PCM) return -1;
    }
}

// Stay parked without sample traffic. Check the original interface at most
// twice per second. Stop, slot shutdown or publication HUP cancels the wait.
static inline bool arc_wait_usb(struct ya_pcm *pcm,struct ya_address addr,
                                int stop,int slot,const struct arc_usb *want)
{
    if (arc_barrier(stop,slot,ARC_PARK)) return false;
    for (;;) {
        struct pollfd p[2]={{stop,POLLIN,0},{slot,POLLIN,0}};
        int n=poll(p,2,500);
        if (n<0 && errno==EINTR) continue;
        if (n) return false;
        struct arc_usb seen;
        for (unsigned i=0;i<=31;++i) {
            if (poll(p,2,0)) return false;
            if (!arc_usb_id(i,want,&seen)) continue;
            addr.card=i;
            if (ya_open_usb(pcm,addr,48000)) break;
            if (!arc_usb_id(i,want,&seen)) { ya_close_pcm(pcm); break; }
            if (!arc_barrier(stop,slot,ARC_RESUME)) return true;
            ya_close_pcm(pcm);
            return false;
        }
    }
}
