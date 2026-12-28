// SPDX-License-Identifier: GPL-3.0-or-later
// A real playback worker and AF_UNIX transport, faked ALSA syscalls only.
// All PCM consists of opposite left/right integer counters. No hardware.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <fcntl.h>
#include <sound/asound.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/eventfd.h>
#include <sys/sysmacros.h>
#include <unistd.h>

enum fault {
    OK, NOT_USB, BAD_NODE, CAPTURE, BUSY, BUSY_ONCE, FALLBACK, WRONG_RATE, BAD_PERIOD,
    BAD_MASK, SETUP_FAIL, GONE_BEFORE_FORMAT, BLOCKED, XRUN, PARTIAL, UNPLUGGED, SLOW
};

static enum fault fault;
static unsigned test_card=1;
static atomic_uint opens, prepares, writes, frames, drops, statuses;
#ifdef YUDI_TEST_AUDIO_FLOW
static atomic_uint short_start_error;
#endif
static atomic_bool xrun;
static const char path[] = "/dev/snd/pcmC1D2p";

static int fake_open(const char *name, int flags)
{
    assert(flags & O_NONBLOCK);
    assert(flags & O_CLOEXEC);
    assert(flags & O_NOFOLLOW);
#ifdef YUDI_TEST_AUDIO_SWITCH
    if (!strncmp(name,"/sys/",5)) return switch_field(name);
    if (!strcmp(name,"/dev/snd/controlC4")) { test_card=4; name="/dev/snd/controlC1"; }
    else if (!strcmp(name,"/dev/snd/controlC1")) test_card=1;
    if (!strcmp(name,"/dev/snd/pcmC4D2p")) { assert(test_card==4); name=path; }
#endif
    if (strcmp(name, "/dev/snd/controlC1") == 0) {
        assert((flags & O_ACCMODE) == O_RDONLY);
    } else {
        assert(strcmp(name, path) == 0);
        assert((flags & O_ACCMODE) == O_WRONLY);
        unsigned n = ++opens;
        if (fault == BUSY || (fault == BUSY_ONCE && n == 1)) {
            errno = EBUSY;
            return -1;
        }
    }
    return eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
}

static int fake_fstat(int fd, struct stat *st)
{
    assert(fd >= 0);
    *st = (struct stat){.st_mode=S_IFCHR, .st_rdev=makedev(fault == BAD_NODE ? 1 : 116, 0)};
    return 0;
}

#define RANGE(h, key) ((h)->intervals[SNDRV_PCM_HW_PARAM_##key-SNDRV_PCM_HW_PARAM_FIRST_INTERVAL])
static int fake_ioctl(int fd, unsigned long cmd, void *ptr)
{
    assert(fd >= 0);
    switch (cmd) {
    case SNDRV_CTL_IOCTL_CARD_INFO: {
        struct snd_ctl_card_info *c = ptr;
        c->card = test_card;
        strcpy((char *)c->driver, fault == NOT_USB ? "onboard" : "USB-Audio");
        return 0;
    }
    case SNDRV_PCM_IOCTL_INFO: {
        struct snd_pcm_info *info = ptr;
        info->stream = fault == CAPTURE ? SNDRV_PCM_STREAM_CAPTURE : SNDRV_PCM_STREAM_PLAYBACK;
        info->card = test_card;
        info->device = 2;
        return 0;
    }
    case SNDRV_PCM_IOCTL_HW_PARAMS: {
        struct snd_pcm_hw_params *h = ptr;
        assert(h->masks[SNDRV_PCM_HW_PARAM_ACCESS].bits[0] == 1u << SNDRV_PCM_ACCESS_RW_INTERLEAVED);
        assert(h->masks[SNDRV_PCM_HW_PARAM_FORMAT].bits[0] == 1u << SNDRV_PCM_FORMAT_S16_LE);
        assert(RANGE(h, CHANNELS).min == 2 && RANGE(h, CHANNELS).max == 2);
        unsigned rate = RANGE(h, RATE).min;
        if (fault == FALLBACK && rate == 48000) {errno=EINVAL; return -1;}
        assert(rate == (fault == FALLBACK ? 44100u : 48000u));
        assert(RANGE(h, PERIOD_SIZE).min <= 256 && RANGE(h, PERIOD_SIZE).max >= 256);
        RANGE(h, PERIOD_SIZE).min = RANGE(h, PERIOD_SIZE).max = 256;
        RANGE(h, BUFFER_SIZE).min = RANGE(h, BUFFER_SIZE).max = 1024;
        h->rate_num = rate;
        h->rate_den = 1;
        if (fault == WRONG_RATE) h->rate_num++;
        if (fault == BAD_PERIOD) RANGE(h, PERIOD_SIZE).openmax = 1;
        if (fault == BAD_MASK) h->masks[SNDRV_PCM_HW_PARAM_FORMAT].bits[0] = 0;
        return 0;
    }
    case SNDRV_PCM_IOCTL_SW_PARAMS: {
        struct snd_pcm_sw_params *sw = ptr;
        assert(sw->avail_min == 256 && sw->stop_threshold == 1024);
        return 0;
    }
    case SNDRV_PCM_IOCTL_START:
#ifdef YUDI_TEST_AUDIO_FLOW
        if ((errno=atomic_exchange(&short_start_error,0))) return -1;
#endif
        return 0;
    case SNDRV_PCM_IOCTL_PREPARE:
        ++prepares;
        xrun = false;
        if (fault == SETUP_FAIL) {errno=EIO; return -1;}
        return 0;
    case SNDRV_PCM_IOCTL_STATUS: {
        struct snd_pcm_status *st = ptr;
        unsigned n = ++statuses;
        if (fault == GONE_BEFORE_FORMAT && n > 1) {errno=ENODEV; return -1;}
        st->state = xrun ? SNDRV_PCM_STATE_XRUN : SNDRV_PCM_STATE_PREPARED;
        return 0;
    }
    case SNDRV_PCM_IOCTL_WRITEI_FRAMES: {
        struct snd_xferi *x = ptr;
        assert(x->frames && x->frames <= 256);
        unsigned n = ++writes;
#ifdef YUDI_TEST_AUDIO_FLOW
        return flow_write(x,n,&xrun,&frames);
#endif
        if (fault == BLOCKED) {errno=EAGAIN; return -1;}
        if (fault == SLOW) {
            // Block in the simulated device, not the input loop.
            usleep(350000);
            errno=ENODEV;
            return -1;
        }
        if (fault == UNPLUGGED) {errno=ENODEV; return -1;}
        if (fault == XRUN && n == 1) {xrun=true; errno=EPIPE; return -1;}
        x->result = fault == PARTIAL && n == 1 ? 13 : (snd_pcm_sframes_t)x->frames;
        const short *samples = x->buf;
        unsigned base = frames;
        for (int i = 0; i < x->result; ++i) {
            short expected = (short)(base+i+1);
            assert(samples[i*2] == expected && samples[i*2+1] == (short)-expected);
        }
        frames += x->result;
        return 0;
    }
    case SNDRV_PCM_IOCTL_DROP:
        ++drops;
        return 0;
    default:
        assert(!"unexpected ALSA ioctl");
        return -1;
    }
}

#ifndef YUDI_TEST_AUDIO_SWITCH
// Never let a parent's selection of the replug flag read live sysfs.
static inline ssize_t switch_link(const char *path_arg,char *buf,size_t count)
{
    (void)path_arg;(void)buf;(void)count;
    errno=ENOENT;
    return -1;
}
#endif
#define readlink switch_link
#define open fake_open
#define fstat fake_fstat
#define ioctl fake_ioctl
#include "../tools/boot-native/audio-output.h"
#undef ioctl
#undef fstat
#undef open
#undef readlink

#define YUDI_REC_AUDIO 1
#define main unused_rec_entry
#include "../tools/boot-native/native.c"
#undef main

static struct ya_output out = {.stop=-1};
static int sender;
static void progress(atomic_uint *count, unsigned minimum)
{
    for (int i = 0; i < 1500 && *count < minimum; ++i) usleep(1000);
    assert(*count >= minimum);
}
