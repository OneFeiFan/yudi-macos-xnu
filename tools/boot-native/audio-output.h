// SPDX-License-Identifier: GPL-3.0-or-later
// A single optional REC playback worker. No new daemon. USB setup and even
// teardown may sleep inside a driver, so keep them off the KMS/input thread.
#ifndef YUDI_REC_AUDIO_OUTPUT_H
#define YUDI_REC_AUDIO_OUTPUT_H
#include "audio-alsa.h"
#include <pthread.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <time.h>

struct ya_task { struct ya_address addr; int socket, stop; };
struct ya_output { pthread_t thread; int stop; };

static inline bool ya_wait(int stop, int millis)
{
    struct pollfd p = {stop, POLLIN, 0};
    return poll(&p, 1, millis) == 0;
}

static inline int ya_recover(struct ya_pcm *pcm, bool *recovering)
{
    struct snd_pcm_status status = {0};
    if (*recovering || ioctl(pcm->fd, SNDRV_PCM_IOCTL_STATUS, &status) ||
        status.state != SNDRV_PCM_STATE_XRUN ||
        ioctl(pcm->fd, SNDRV_PCM_IOCTL_PREPARE, 0) || !ya_prepared(pcm->fd)) return -1;
    *recovering = true;
    return 0;
}

static inline int ya_write_pcm(struct ya_pcm *pcm, struct ya_playback *stream,
                               struct pollfd *watch, int stop, bool *recovering)
{
    const int16_t *samples;
    unsigned frames = ya_peek(stream, &samples);
    if (!frames) return 0;
    struct snd_xferi x = {
        .buf=(void *)samples, .frames=frames > pcm->period ? pcm->period : frames
    };
    if (ioctl(pcm->fd, SNDRV_PCM_IOCTL_WRITEI_FRAMES, &x)) x.result = -errno;
    if (x.result == -EPIPE) return ya_recover(pcm, recovering);
    // A false-ready driver must not spin. Wait interruptibly on cancellation.
    if (x.result == -EAGAIN || x.result == -EINTR || !x.result)
        return ya_wait(stop, 5) ? 0 : -1;
    if (x.result < 0 || (snd_pcm_uframes_t)x.result > x.frames) return -1;
    *recovering = false;
    return ya_advance(stream, watch, (unsigned)x.result);
}

static inline void ya_play(struct ya_task *task, struct ya_pcm *pcm)
{
    struct pollfd pf[3] = {{task->stop, POLLIN, 0}, {-1, 0, 0}, {pcm->fd, 0, 0}};
    struct ya_playback stream = {0};
    bool recovering = false;
    if (ya_start(&stream, pf+1, &task->socket, pcm->rate, pcm->period)) return;
    for (;;) {
        pf[2].events = stream.queued ? POLLOUT : 0;
        int ret = poll(pf, 3, -1);
        if (ret < 0 && errno == EINTR) continue;
        if (ret < 0 || pf[0].revents || (pf[2].revents & (POLLNVAL | POLLHUP))) break;
        if (pf[2].revents & POLLERR) {
            if (!stream.announced || ya_recover(pcm, &recovering)) break;
            continue;
        }
        // Reconfirm just before the format send, including after socket backpressure.
        if (!stream.announced && (!ya_prepared(pcm->fd) || !ya_wait(task->stop, 0))) break;
        if (ya_dispatch(&stream, pf+1) < 0) break;
        if ((pf[2].revents & POLLOUT) &&
            ya_write_pcm(pcm, &stream, pf+1, task->stop, &recovering)) break;
    }
    ya_cancel(&stream, pf+1);
}

static inline void *ya_worker(void *arg)
{
    struct ya_task *task = arg;
    struct ya_pcm pcm = {.fd=-1};
    // A busy device gets two bounded retries before any format is sent. A
    // negotiated channel is never reused after an unplug or an ALSA failure.
    for (int attempt=0; attempt<3; ++attempt) {
        if (!ya_wait(task->stop, 0)) break;
        int rc = ya_open_usb(&pcm, task->addr, 48000);
        if (rc && errno == EINVAL && ya_wait(task->stop, 0))
            rc = ya_open_usb(&pcm, task->addr, 44100);
        if (!rc) {
            ya_play(task, &pcm);
            ya_close_pcm(&pcm);
            break;
        }
        if (errno != EBUSY || attempt == 2 || !ya_wait(task->stop, 250)) break;
    }
    if (task->socket >= 0) close(task->socket);
    close(task->stop);
    free(task);
    return NULL;
}

// Called after accept_producer. Only success transfers ownership of slot 4.
// No worker references the display stack, even if a driver stalls on teardown.
static inline int ya_launch(struct ya_output *out, int *socket, const char *path)
{
    struct ya_address addr;
    if (out->stop != -1 || *socket < 0 || ya_parse_address(path, &addr)) return -1;
    struct ya_task *task = malloc(sizeof(*task));
    if (!task) return -1;
    int stop = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
    if (stop < 0) {free(task); return -1;}
    *task = (struct ya_task){addr, *socket, fcntl(stop, F_DUPFD_CLOEXEC, 0)};
    if (task->stop < 0 || pthread_create(&out->thread, NULL, ya_worker, task)) {
        if (task->stop >= 0) close(task->stop);
        close(stop);
        free(task);
        return -1;
    }
    *socket = -1;
    out->stop = stop;
    return 0;
}

// Called only on shutdown. Never wait indefinitely for a kernel USB operation.
static inline void ya_stop(struct ya_output *out)
{
    if (out->stop < 0) return;
    while (eventfd_write(out->stop, 1) < 0 && errno == EINTR) {}
    close(out->stop);
    out->stop = -1;
    struct timespec until;
    if (!clock_gettime(CLOCK_MONOTONIC, &until)) {
        until.tv_nsec += 200000000;
        if (until.tv_nsec >= 1000000000) {until.tv_sec++; until.tv_nsec -= 1000000000;}
        if (!pthread_clockjoin_np(out->thread, NULL, CLOCK_MONOTONIC, &until)) return;
    }
    pthread_detach(out->thread);
}
#endif
