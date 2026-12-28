// SPDX-License-Identifier: GPL-3.0-or-later
// Parent-selected USB output in a single REC session. No named endpoints,
// permanent device identifiers, microphone or mixer access.
#pragma once
#include "../../boot-native/audio-alsa.h"

// One command at a time. ON means prepared, not that samples were heard.
// An unplug may also generate an unsolicited LOST.
enum { AW_ON='1', AW_OFF='0', AW_REJECT='!', AW_LOST='-' };

struct aw_choice { struct ya_address address; int control; };

static inline bool aw_live(struct aw_choice selection)
{
    struct snd_ctl_card_info card={0};
    struct stat st;
    int fd=selection.control;
    return fd>=0 && selection.address.card<=31 && selection.address.device<=31 &&
           !fstat(fd,&st) && S_ISCHR(st.st_mode) && major(st.st_rdev)==116 &&
           (fcntl(fd,F_GETFL)&(O_ACCMODE|O_NONBLOCK))==(O_RDONLY|O_NONBLOCK) &&
           !ioctl(fd,SNDRV_CTL_IOCTL_CARD_INFO,&card) &&
           card.card==(int)selection.address.card &&
           !memcmp(card.driver,"USB-Audio",sizeof("USB-Audio"));
}

// Pin a read-only control handle while presenting the choice. The parent's
// selection is tied to this card's lifetime even if the kernel recycles Cn.
static inline int aw_offer(const char *pcm,struct aw_choice *out)
{
    struct aw_choice next;
    if (ya_parse_address(pcm,&next.address)) return -1;
    char name[40];
    snprintf(name,sizeof(name),"/dev/snd/controlC%u",next.address.card);
    next.control=ya_snd_open(name,O_RDONLY);
    if (next.control<0) return -1;
    if (!aw_live(next)) {close(next.control); return -1;}
    *out=next;
    return 0;
}

// Borrowed. The sender closes its copy after send or cancellation.
// Pass NULL to revoke. The only routing fields on wire are card and device.
static inline int aw_select(int selector,const struct aw_choice *selection)
{
    unsigned char body[3]={0};
    struct iovec part={body,sizeof body};
    struct msghdr msg={.msg_iov=&part,.msg_iovlen=1};
    union {struct cmsghdr align; unsigned char data[CMSG_SPACE(sizeof(int))];} aux={0};
    if (selection) {
        if (selection->control<0 || selection->address.card>31 || selection->address.device>31)
            return -1;
        body[0]=1;
        body[1]=selection->address.card;
        body[2]=selection->address.device;
        msg.msg_control=aux.data;
        msg.msg_controllen=sizeof aux.data;
        struct cmsghdr *h=CMSG_FIRSTHDR(&msg);
        h->cmsg_len=CMSG_LEN(sizeof(int));
        h->cmsg_level=SOL_SOCKET;
        h->cmsg_type=SCM_RIGHTS;
        memcpy(CMSG_DATA(h),&selection->control,sizeof(int));
    }
    return sendmsg(selector,&msg,MSG_DONTWAIT|MSG_NOSIGNAL)==(ssize_t)sizeof body ? 0 : -1;
}
