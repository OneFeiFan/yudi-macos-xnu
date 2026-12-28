// SPDX-License-Identifier: GPL-3.0-or-later
// Private to the matched experimental pair. No change to the FORMAT or PCM
// payloads. Older producers reject the extra direction and close only audio.
#ifndef YUDI_ARC_TAGS
#define YUDI_ARC_TAGS

enum { ARC_PARK=0x5041524b, ARC_RESUME=0x52534d45 };
#endif

#if defined(YUDI_REC_AUDIO_SOURCE_H) && !defined(YUDI_ARC_REBIND)
#define YUDI_ARC_REBIND
// The writer is the sole sender. Put the acknowledgement after any pending
// samples, and never block a cancellation on a full socket.
static inline int arc_rebind(struct yas_source *s)
{
    if (!s->barrier) {
        struct audio_msg op;
        struct iovec part={&op,sizeof(op)};
        struct msghdr msg={.msg_iov=&part,.msg_iovlen=1};
        ssize_t n=recvmsg(s->slot,&msg,MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
        if (n<0 && (errno==EINTR || errno==EAGAIN)) return 0;
        if (n!=(ssize_t)sizeof(op) || (msg.msg_flags&(MSG_TRUNC|MSG_CTRUNC)) ||
            op.size || op.type!=(s->parked ? ARC_RESUME : ARC_PARK)) return -1;
        s->synced=s->idle=false;
        s->parked=op.type==ARC_PARK;
        s->barrier=op.type;
    }
    struct audio_msg reply={.type=s->barrier};
    ssize_t n=send(s->slot,&reply,sizeof(reply),MSG_NOSIGNAL|MSG_DONTWAIT);
    if (n<0 && (errno==EAGAIN || errno==EINTR)) return 0;
    if (n!=(ssize_t)sizeof(reply)) return -1;
    s->barrier=0;
    return 0;
}
#endif
