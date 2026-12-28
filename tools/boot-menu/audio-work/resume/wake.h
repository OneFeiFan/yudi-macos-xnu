// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

// Playback worker only. Never reopen a node or retain an old buffer here.
struct ywr_resume {
    int stop, selector;
    unsigned attempts;
};

static inline bool ywr_transient(int err)
{
    return err==EAGAIN || err==EINTR || err==EBUSY || err==ESTRPIPE;
}

// USB can lag userspace after resume. Poll just the control channels during
// backoff. A suspended PCM's level-triggered POLLERR would otherwise spin.
static inline int ywr_prepare(struct ywr_resume *r, int fd, int slot)
{
    static const unsigned short waits[]={0,8,16,32,64,128,256};
    while (r->attempts < sizeof waits/sizeof waits[0]) {
        struct pollfd watch[]={{r->stop,POLLIN,0},{slot,0,0},{r->selector,POLLIN,0}};
        int n=poll(watch,3,waits[r->attempts++]);
        if (n<0 && errno==EINTR) continue;
        if (n<0 || watch[0].revents || watch[1].revents) return -ECANCELED;
        if (watch[2].revents)
            return watch[2].revents==POLLIN ? -EINPROGRESS : -ECANCELED;
        struct snd_pcm_status status={0};
        if ((ioctl(fd,SNDRV_PCM_IOCTL_DROP,0) && errno!=ESTRPIPE) ||
            ioctl(fd,SNDRV_PCM_IOCTL_PREPARE,0) ||
            ioctl(fd,SNDRV_PCM_IOCTL_STATUS,&status)) {
            int err=errno;
            if (ywr_transient(err)) continue;
            return err==ENODEV || err==ENXIO ? -ENODEV : -EIO;
        }
        if (status.state==SNDRV_PCM_STATE_PREPARED) return 0;
        if (status.state==SNDRV_PCM_STATE_DISCONNECTED) return -ENODEV;
        if (status.state!=SNDRV_PCM_STATE_SUSPENDED) return -EIO;
    }
    return -ETIMEDOUT;
}
