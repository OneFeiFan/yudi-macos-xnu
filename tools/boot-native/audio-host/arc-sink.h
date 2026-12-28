// SPDX-License-Identifier: GPL-3.0-or-later
// Staged REC output only. Keep the selected playback descriptor across mute.
// Never queue a backlog for the next audible interval.
#pragma once
#include "arc-sleep.h"
#include <signal.h>
#include <stdatomic.h>

_Static_assert(ATOMIC_INT_LOCK_FREE==2,"mute request must be signal safe");
static atomic_uint arc_request;
static inline void arc_request_mute(int signal)
{
    // Track edges even when mute and unmute arrive within one poll interval.
    unsigned muted=signal==SIGUSR1;
    unsigned old=atomic_load_explicit(&arc_request,memory_order_relaxed);
    while (!atomic_compare_exchange_weak_explicit(&arc_request,&old,((old+2)&~1u)|muted,
                                                  memory_order_release,memory_order_relaxed)) {}
}

static inline int arc_enable(const char *path)
{
    const char *enabled=getenv("YUDI_REC_ARC"), *mute=getenv("YUDI_REC_MUTE");
    struct ya_address addr;
    if (!enabled || strcmp(enabled,"1") || ya_parse_address(path,&addr) ||
        (mute && strcmp(mute,"0") && strcmp(mute,"1"))) return -1;
    struct sigaction one,two,action={.sa_handler=arc_request_mute};
    if (sigemptyset(&action.sa_mask) || sigaddset(&action.sa_mask,SIGUSR1) ||
        sigaddset(&action.sa_mask,SIGUSR2) || sigaction(SIGUSR1,NULL,&one) ||
        sigaction(SIGUSR2,NULL,&two)) return -1;
    // Do not take over an existing process's controls.
    if ((one.sa_handler!=SIG_DFL && one.sa_handler!=arc_request_mute) ||
        (two.sa_handler!=SIG_DFL && two.sa_handler!=arc_request_mute)) return -1;
    atomic_store(&arc_request,mute && *mute=='1');
    if (sigaction(SIGUSR1,&action,NULL)) return -1;
    if (sigaction(SIGUSR2,&action,NULL)) {
        sigaction(SIGUSR1,&one,NULL);
        return -1;
    }
    return 0;
}

struct arc_sink {
    struct arc_time time;
    unsigned request;
    bool flushing;
};

static inline int arc_resume_pcm(struct ya_pcm *pcm)
{
    if (ioctl(pcm->fd,SNDRV_PCM_IOCTL_DROP,0) && errno!=ESTRPIPE) return -1;
    return ioctl(pcm->fd,SNDRV_PCM_IOCTL_PREPARE,0) || !ya_prepared(pcm->fd) ? -1 : 0;
}

// -1 = lost sink, 0 = normal dispatch, 1 = discard this turn. Drain only
// bounded batches. Closing a socket while muted must still end the worker.
static inline int arc_gate(struct arc_sink *gate, struct ya_playback *stream,
                           struct ya_pcm *pcm, struct pollfd *slot, bool resume)
{
    if (slot->revents & (POLLHUP|POLLERR|POLLNVAL)) return -1;
    unsigned request=atomic_load_explicit(&arc_request,memory_order_acquire);
    if (resume || request!=gate->request) {
        gate->request=request;
        stream->head=stream->queued=0;
        slot->events=POLLIN;
        gate->flushing=true;
        if (arc_resume_pcm(pcm)) return -1;
    }
    if (!gate->flushing && !(request&1)) return 0;
    for (int i=0;i<16;i++) {
        char discard;
        ssize_t n=recv(slot->fd,&discard,1,MSG_DONTWAIT|MSG_TRUNC);
        if (n<0 && errno==EINTR) break;
        if (n<0 && errno==EAGAIN) {gate->flushing=false;break;}
        if (n<=0) return -1;
    }
    return 1;
}
