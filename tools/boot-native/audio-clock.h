// SPDX-License-Identifier: GPL-3.0-or-later
// Opt-in producer. The display bridge owns one clock and the borrowed Anland
// socket. Never call start/stop on different threads without serialization.
#ifndef YUDI_REC_AUDIO_CLOCK_H
#define YUDI_REC_AUDIO_CLOCK_H

#include "audio-source.h"
#include <pthread.h>
#include <stdatomic.h>
#include <sys/eventfd.h>

struct yas_clock {
    struct yas_source source;  // worker-owned while started
    pthread_t worker;
    int stop;
    bool started;
    atomic_bool exited;
    atomic_uint_fast64_t synced_run;
    uint64_t sent, skipped;   // inspect only after stop
};

static inline void *yas_clock_worker(void *opaque)
{
    struct yas_clock *clock = opaque;
    struct yas_source *s = &clock->source;
    for (;;) {
        // The publication stays readable for its whole lifetime. Once mapped
        // monitor only its HUP, and wake at half a period to pull new samples.
        // Before a format arrives there is nothing to do, including on flips.
        struct pollfd watch[] = {
            {clock->stop, POLLIN, 0}, {s->slot, POLLIN, 0},
            {s->shm, s->quantum && !s->map ? POLLIN : 0, 0},
        };
        int timeout = -1;
        if (s->map) {
            timeout = (int)(s->quantum*500u/YAS_RATE);
            if (timeout < 1) timeout = 1;
            if (timeout > 5) timeout = 5;
        }
        int n = poll(watch, 3, timeout);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || watch[0].revents) break;
        // Bounded catch-up after scheduling jitter, no busy retry on EAGAIN.
        for (unsigned i=0; i<4; ++i) {
            int moved = yas_tick(s);
            if (moved < 0) goto done;
            atomic_store_explicit(&clock->synced_run, s->synced ? s->runs : 0, memory_order_release);
            clock->sent = s->sent;
            clock->skipped = s->skipped;
            if (!moved) break;
        }
    }
done:
    yas_release(s);
    atomic_store_explicit(&clock->synced_run, 0, memory_order_release);
    atomic_store_explicit(&clock->exited, true, memory_order_release);
    return NULL;
}

// For an attached publication. A failed start returns all owned descriptors.
// On HUP the worker releases the mapping and both its fds before signaling
// exited, even if the display owner has not returned from a blocked page flip.
static inline int yas_clock_start(struct yas_clock *clock)
{
    if (clock->started || !clock->source.attached) return -1;
    clock->sent = clock->skipped = 0;
    atomic_init(&clock->exited, false);
    atomic_init(&clock->synced_run, 0);
    clock->stop = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    if (clock->stop < 0 || pthread_create(&clock->worker, NULL, yas_clock_worker, clock)) {
        if (clock->stop >= 0) close(clock->stop);
        clock->stop = -1;
        yas_release(&clock->source);
        return -1;
    }
    clock->started = true;
    return 0;
}

// Use as the pre-release callback. Join before the borrowed Anland fd goes
// away or the owner reuses the clock. No queued PCM is flushed on teardown.
static inline void yas_clock_stop(void *opaque)
{
    struct yas_clock *clock = opaque;
    if (!clock->started) return;
    uint64_t one = 1;
    while (write(clock->stop, &one, sizeof(one)) < 0 && errno == EINTR) {}
    pthread_join(clock->worker, NULL);
    close(clock->stop);
    clock->stop = -1;
    clock->started = false;
}

static inline int yas_clock_open(struct yas_clock *clock, int slot)
{
    if (clock->started) {
        if (!atomic_load_explicit(&clock->exited, memory_order_acquire)) return -1;
        yas_clock_stop(clock);
    }
    if (yas_open(&clock->source, slot)) return -1;
    return yas_clock_start(clock);
}
#endif
