// SPDX-License-Identifier: GPL-3.0-or-later
// Only a caller-selected USB playback PCM. No discovery, mixer writes, capture
// device or card-index fallback. Direct ALSA UAPI keeps the static REC build.
#ifndef YUDI_REC_AUDIO_ALSA_H
#define YUDI_REC_AUDIO_ALSA_H

#include "audio-playback.h"
#include <fcntl.h>
#include <limits.h>
#include <sound/asound.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>

struct ya_address { unsigned card, device; };
struct ya_pcm { int fd; unsigned rate, period; };

static inline int ya_parse_address(const char *path, struct ya_address *addr)
{
    unsigned c, d;
    char extra, canonical[40];
    if (!path || sscanf(path, "/dev/snd/pcmC%2uD%2up%c", &c, &d, &extra) != 2 ||
        c > 31 || d > 31) return -1;
    snprintf(canonical, sizeof(canonical), "/dev/snd/pcmC%uD%up", c, d);
    if (strcmp(path, canonical)) return -1;
    *addr = (struct ya_address){c, d};
    return 0;
}

static inline int ya_snd_open(const char *path, int access)
{
    int fd = open(path, access | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISCHR(st.st_mode) || major(st.st_rdev) != 116) {
        close(fd);
        errno = ENODEV;
        return -1;
    }
    return fd;
}

static inline struct snd_interval *ya_range(struct snd_pcm_hw_params *hw, int which)
{
    return &hw->intervals[which - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL];
}

static inline void ya_exact(struct snd_pcm_hw_params *hw, int which, unsigned value)
{
    *ya_range(hw, which) = (struct snd_interval){.min=value, .max=value, .integer=1};
}

static inline int ya_fixed(struct snd_pcm_hw_params *hw, int which, unsigned value)
{
    const struct snd_interval *r = ya_range(hw, which);
    return !r->openmin && !r->openmax && !r->empty && r->min == value && r->max == value;
}

static inline int ya_prepared(int fd)
{
    struct snd_pcm_status status = {0};
    return !ioctl(fd, SNDRV_PCM_IOCTL_STATUS, &status) && status.state == SNDRV_PCM_STATE_PREPARED;
}

static inline int ya_configure(struct ya_pcm *pcm, unsigned rate)
{
    // Offer exactly one transport format. Let the device pick a 5–20 ms
    // period, then advertise only the actual period returned by HW_PARAMS.
    struct snd_pcm_hw_params hw = {.flags=SNDRV_PCM_HW_PARAMS_NORESAMPLE, .rmask=UINT_MAX};
    hw.masks[SNDRV_PCM_HW_PARAM_ACCESS].bits[0] = 1u << SNDRV_PCM_ACCESS_RW_INTERLEAVED;
    hw.masks[SNDRV_PCM_HW_PARAM_FORMAT].bits[0] = 1u << SNDRV_PCM_FORMAT_S16_LE;
    hw.masks[SNDRV_PCM_HW_PARAM_SUBFORMAT].bits[0] = 1u << SNDRV_PCM_SUBFORMAT_STD;
    struct snd_mask requested[3];
    memcpy(requested, hw.masks, sizeof(requested));
    for (int i = SNDRV_PCM_HW_PARAM_FIRST_INTERVAL; i <= SNDRV_PCM_HW_PARAM_LAST_INTERVAL; ++i)
        ya_range(&hw, i)->max = UINT_MAX;
    ya_exact(&hw, SNDRV_PCM_HW_PARAM_SAMPLE_BITS, 16);
    ya_exact(&hw, SNDRV_PCM_HW_PARAM_FRAME_BITS, 32);
    ya_exact(&hw, SNDRV_PCM_HW_PARAM_CHANNELS, YA_CHANNELS);
    ya_exact(&hw, SNDRV_PCM_HW_PARAM_RATE, rate);
    ya_exact(&hw, SNDRV_PCM_HW_PARAM_PERIODS, 4);
    *ya_range(&hw, SNDRV_PCM_HW_PARAM_PERIOD_SIZE) = (struct snd_interval){
        .min=(rate+199)/200, .max=rate/50, .integer=1
    };
    if (ioctl(pcm->fd, SNDRV_PCM_IOCTL_HW_PARAMS, &hw)) return -1;
    unsigned period = ya_range(&hw, SNDRV_PCM_HW_PARAM_PERIOD_SIZE)->min;
    if (memcmp(requested, hw.masks, sizeof(requested)) ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_CHANNELS, YA_CHANNELS) ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_SAMPLE_BITS, 16) ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_FRAME_BITS, 32) ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_RATE, rate) ||
        (hw.rate_den && (uint64_t)hw.rate_den * rate != hw.rate_num) ||
        period < (rate+199)/200 || period > rate/50 ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_PERIOD_SIZE, period) ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_PERIODS, 4) ||
        !ya_fixed(&hw, SNDRV_PCM_HW_PARAM_BUFFER_SIZE, 4 * period)) {
        errno = EPROTO;
        return -1;
    }
    struct snd_pcm_sw_params sw = {
        .period_step=1, .avail_min=period, .xfer_align=1,
        .start_threshold=1, .stop_threshold=4*period, .boundary=4*period
    };
    while (sw.boundary <= (LONG_MAX - 4UL*period)/2) sw.boundary *= 2;
    if (ioctl(pcm->fd, SNDRV_PCM_IOCTL_SW_PARAMS, &sw) ||
        ioctl(pcm->fd, SNDRV_PCM_IOCTL_PREPARE, 0)) return -1;
    if (!ya_prepared(pcm->fd)) {errno=EIO; return -1;}
    pcm->rate = rate;
    pcm->period = period;
    return 0;
}

static inline int ya_open_usb(struct ya_pcm *pcm, struct ya_address addr, unsigned rate)
{
    char path[40];
    snprintf(path, sizeof(path), "/dev/snd/controlC%u", addr.card);
    int control = ya_snd_open(path, O_RDONLY);
    if (control < 0) return -1;
    int err = ENODEV;
    struct snd_ctl_card_info card = {0};
    // Verify the card before opening a PCM. Recheck it after opening the
    // requested playback stream in case USB was unplugged between the two.
    if (ioctl(control, SNDRV_CTL_IOCTL_CARD_INFO, &card) || card.card != (int)addr.card ||
        memcmp(card.driver, "USB-Audio", sizeof("USB-Audio"))) goto out;
    snprintf(path, sizeof(path), "/dev/snd/pcmC%uD%up", addr.card, addr.device);
    pcm->fd = ya_snd_open(path, O_WRONLY);
    if (pcm->fd < 0) {err=errno; goto out;}
    struct snd_pcm_info info = {0};
    if (ioctl(pcm->fd, SNDRV_PCM_IOCTL_INFO, &info) ||
        info.card != (int)addr.card || info.device != addr.device ||
        info.stream != SNDRV_PCM_STREAM_PLAYBACK ||
        ioctl(control, SNDRV_CTL_IOCTL_CARD_INFO, &card) || card.card != info.card ||
        memcmp(card.driver, "USB-Audio", sizeof("USB-Audio"))) goto fail;
    if (ya_configure(pcm, rate)) {err=errno; goto fail;}
    close(control);
    return 0;
fail:
    close(pcm->fd);
    pcm->fd = -1;
out:
    close(control);
    errno = err;
    return -1;
}

static inline void ya_close_pcm(struct ya_pcm *pcm)
{
    if (pcm->fd >= 0) {
        // Drop instead of drain so a stopped session never plays into the next.
        ioctl(pcm->fd, SNDRV_PCM_IOCTL_DROP, 0);
        close(pcm->fd);
        pcm->fd = -1;
    }
}
#endif
