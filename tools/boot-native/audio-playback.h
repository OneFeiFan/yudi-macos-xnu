// SPDX-License-Identifier: GPL-3.0-or-later
// REC side of Anland's playback socket. Single poll-loop owner, no capture,
// no device probing or implicit sink. Service input and stop before audio.
#ifndef YUDI_REC_AUDIO_PLAYBACK_H
#define YUDI_REC_AUDIO_PLAYBACK_H

#include "protocol.h"
#include <errno.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum {
    YA_CHANNELS = 2,
    YA_PACKET = 4096,        // maximum accepted stereo frames per datagram
    YA_CAPACITY = 2 * YA_PACKET,
    YA_BURST = 2             // upper bound on recvmsg calls per event-loop turn
};

struct ya_playback {
    int16_t pcm[YA_CAPACITY * YA_CHANNELS];
    struct audio_format format;
    unsigned head, queued;
    uint64_t rejected;
    bool attached, announced;
};

// Call only after the sink has accepted interleaved stereo S16LE at this
// rate. Success transfers the fresh slot-4 fd to the dedicated poll entry.
// Failure leaves both owners untouched. Never register a placeholder sink.
static inline int ya_start(struct ya_playback *s, struct pollfd *watch, int *fd,
                           uint32_t rate, uint32_t quantum)
{
    int type = 0, domain = 0;
    socklen_t size = sizeof(type);
    if (s->attached || watch->fd != -1 || *fd < 0 ||
        (rate != 48000 && rate != 44100) || quantum > YA_PACKET ||
        getsockopt(*fd, SOL_SOCKET, SO_TYPE, &type, &size) || type != SOCK_SEQPACKET ||
        getsockopt(*fd, SOL_SOCKET, SO_DOMAIN, &domain, &size) || domain != AF_UNIX)
        return -1;
    s->format = (struct audio_format){
        .rate = rate, .channels = YA_CHANNELS, .format = AUDIO_FORMAT_S16LE,
        .role = AUDIO_ROLE_PLAYBACK, .quantum = quantum
    };
    s->attached = true;
    *watch = (struct pollfd){*fd, POLLIN | POLLOUT, 0};
    *fd = -1;
    return 0;
}

// On unplug, session teardown or a bad channel, discard the old session. Never
// flush a stale tail into the next sink. Caller owns all non-audio fds.
static inline void ya_cancel(struct ya_playback *s, struct pollfd *watch)
{
    if (!s->attached) return;
    if (watch->fd >= 0) close(watch->fd);
    *watch = (struct pollfd){-1, 0, 0};
    memset(s, 0, sizeof(*s));
}

// Borrow at most the contiguous prefix, measured in stereo frames. Consume
// only what the nonblocking sink accepted. Retry on sink readiness, not on
// every screen flip. A peek is valid until advance, cancellation or hangup.
static inline unsigned ya_peek(const struct ya_playback *s, const int16_t **samples)
{
    *samples = s->queued ? s->pcm + s->head * YA_CHANNELS : NULL;
    unsigned span = YA_CAPACITY - s->head;
    return s->queued < span ? s->queued : span;
}

static inline int ya_advance(struct ya_playback *s, struct pollfd *watch, unsigned frames)
{
    if (!s->announced || frames > s->queued || frames > YA_CAPACITY - s->head)
        return -1;
    s->head = (s->head + frames) % YA_CAPACITY;
    s->queued -= frames;
    if (s->queued <= YA_CAPACITY - YA_PACKET) watch->events = POLLIN;
    return 0;
}

// On -1 only the audio endpoint has been detached. Keep the display alive.
static inline int ya_dispatch(struct ya_playback *s, struct pollfd *watch)
{
    short ready = watch->revents;
    watch->revents = 0;
    if (!s->attached) return 0;
    if (ready & (POLLERR | POLLHUP | POLLNVAL)) goto lost;
    if (!s->announced) {
        // Never interpret bytes already waiting before the format exchange.
        if (ready & POLLIN) goto lost;
        if (!(ready & POLLOUT)) return 0;
        struct audio_msg h = {.type = AUDIO_MSG_FORMAT, .size = sizeof(s->format)};
        struct iovec parts[] = {{&h, sizeof(h)}, {&s->format, sizeof(s->format)}};
        struct msghdr msg = {.msg_iov = parts, .msg_iovlen = 2};
        ssize_t n = sendmsg(watch->fd, &msg, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) return 0;
        if (n != (ssize_t)(sizeof(h) + sizeof(s->format))) goto lost;
        s->announced = true;
        watch->events = POLLIN;
        return 0;
    }
    if (!(ready & POLLIN)) return 0;
    for (unsigned i = 0; i < YA_BURST && s->queued <= YA_CAPACITY - YA_PACKET; ++i) {
        // Receive into uncommitted ring space. Reserve a whole packet so
        // partial sink writes and wrap-around cannot truncate valid frames.
        unsigned tail = (s->head + s->queued) % YA_CAPACITY;
        unsigned first = YA_CAPACITY - tail;
        if (first > YA_PACKET) first = YA_PACKET;
        const size_t frame = YA_CHANNELS * sizeof(s->pcm[0]);
        struct audio_msg h;
        struct iovec parts[] = {
            {&h, sizeof(h)}, {s->pcm + tail * YA_CHANNELS, first * frame},
            {s->pcm, (YA_PACKET - first) * frame}
        };
        // No ancillary buffer: Linux closes any unexpected SCM_RIGHTS.
        struct msghdr msg = {.msg_iov = parts, .msg_iovlen = first == YA_PACKET ? 2 : 3};
        ssize_t n = recvmsg(watch->fd, &msg, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
        if (n < 0 && (errno == EAGAIN || errno == EINTR)) break;
        if (n <= 0) goto lost;
        if ((msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) || (size_t)n < sizeof(h) ||
            h.type != AUDIO_MSG_PCM || !h.size || h.size % frame ||
            h.size != (size_t)n - sizeof(h)) {
            ++s->rejected;
            continue;
        }
        s->queued += h.size / frame;
    }
    // Keep HUP/ERR observable even when the sink applies backpressure.
    if (s->queued > YA_CAPACITY - YA_PACKET) watch->events = 0;
    return 0;
lost:
    ya_cancel(s, watch);
    return -1;
}
#endif
