// SPDX-License-Identifier: GPL-3.0-or-later
// Included following ya_play in the disposable ARC overlay.
#pragma once
#include "route.h"
#include <sys/un.h>
#include <stddef.h>

// The only control channel is a pre-existing anonymous socketpair, inherited
// from our same-uid parent before main opens any input or display descriptors.
// -1 absent, -2 invalid (no fallback), or an fd passed to the playback worker.
static int aw_selector=-1;
static inline int aw_inherit(void)
{
    const char *value=getenv("YUDI_REC_ROUTE_FD");
    if (!value) return -1;
    unsigned fd;
    char canonical[24],extra;
    if (sscanf(value,"%9u%c",&fd,&extra)!=1 || fd<3) return -2;
    snprintf(canonical,sizeof canonical,"%u",fd);
    if (strcmp(value,canonical)) return -2;
    struct sockaddr_un addr;
    socklen_t size=sizeof addr;
    if (getsockname(fd,(void *)&addr,&size) || size!=offsetof(struct sockaddr_un,sun_path) ||
        addr.sun_family!=AF_UNIX) return -2;
    size=sizeof addr;
    if (getpeername(fd,(void *)&addr,&size) || size!=offsetof(struct sockaddr_un,sun_path) ||
        addr.sun_family!=AF_UNIX) return -2;
    int kind=0;
    size=sizeof kind;
    if (getsockopt(fd,SOL_SOCKET,SO_TYPE,&kind,&size) || kind!=SOCK_SEQPACKET) return -2;
    struct ucred peer;
    size=sizeof peer;
    if (getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&size) || size!=sizeof peer ||
        peer.uid!=geteuid() || peer.pid!=getppid() || fcntl(fd,F_SETFD,FD_CLOEXEC)) return -2;
    return (int)fd;
}

static inline int aw_receive(int control,struct ya_pcm *pcm)
{
    unsigned char body[3]={0};
    struct iovec part={body,sizeof body};
    // CMSG_SPACE for one fd can also fit two on LP64. Close every received
    // file even on malformed input. Linux closes anything past the buffer.
    union {struct cmsghdr align; unsigned char data[CMSG_SPACE(2*sizeof(int))];} aux;
    struct msghdr msg={.msg_iov=&part,.msg_iovlen=1,.msg_control=aux.data,
                       .msg_controllen=sizeof aux.data};
    ssize_t n=recvmsg(control,&msg,MSG_CMSG_CLOEXEC|MSG_DONTWAIT);
    if (n<0) return -1;
    int status=AW_REJECT;
    struct aw_choice command={{body[1],body[2]},-1};
    bool valid=n==(ssize_t)sizeof body && !(msg.msg_flags&(MSG_TRUNC|MSG_CTRUNC));
    for (struct cmsghdr *h=CMSG_FIRSTHDR(&msg); h; h=CMSG_NXTHDR(&msg,h)) {
        if (h->cmsg_level!=SOL_SOCKET || h->cmsg_type!=SCM_RIGHTS) {valid=false; continue;}
        for (size_t i=0; CMSG_LEN(i+sizeof(int))<=h->cmsg_len; i+=sizeof(int)) {
            int fd;
            memcpy(&fd,(unsigned char *)CMSG_DATA(h)+i,sizeof fd);
            if (command.control<0) command.control=fd;
            else {valid=false;close(fd);}
        }
    }
    if (valid && !body[0] && !body[1] && !body[2] && command.control<0) status=AW_OFF;
    if (valid && body[0]==1 && aw_live(command) &&
        !ya_open_usb(pcm,command.address,48000)) {
        if (aw_live(command)) status=AW_ON;
        else ya_close_pcm(pcm);
    }
    if (command.control>=0) close(command.control);
    return n ? status : -1;
}

static inline bool aw_notify(int control,unsigned char status)
{
    return send(control,&status,1,MSG_NOSIGNAL|MSG_DONTWAIT)==1;
}

// Sleep until a selection, cancellation or hangup. No card enumeration and
// no FORMAT when the user has not selected a working USB playback endpoint.
static inline void aw_run(struct ya_task *task)
{
    const int control=task->selector;
    bool parked=false;
    for (;;) {
        struct pollfd watch[]={{task->stop,POLLIN,0},{task->socket,POLLIN,0},{control,POLLIN,0}};
        int n=poll(watch,3,-1);
        if (n<0 && errno==EINTR) continue;
        if (n<=0 || watch[0].revents || watch[1].revents || watch[2].revents!=POLLIN) break;
        struct ya_pcm pcm={.fd=-1};
        int state=aw_receive(control,&pcm);
        if (state<0) break;
        if (state!=AW_ON) {
            if (!aw_notify(control,state)) break;
            continue;
        }
        if ((parked && arc_barrier(task->stop,task->socket,ARC_RESUME)) ||
            !aw_notify(control,AW_ON)) {ya_close_pcm(&pcm); break;}
        bool lost=ya_play(task,&pcm,parked);
        ya_close_pcm(&pcm);
        if (!lost) break;
        parked=task->negotiated;
        if (parked && arc_barrier(task->stop,task->socket,ARC_PARK)) break;
        if (!task->reselect && !aw_notify(control,AW_LOST)) break;
        task->reselect=false;
    }
    close(control);
}
