// SPDX-License-Identifier: GPL-3.0-or-later
// 48 kHz SND1 and the USB clock are independent. Inspect ALSA's pending
// frames at <=10 Hz of incoming audio. No allocation or second PCM queue.
#pragma once
struct arc_rate {
    unsigned samples, primed, idle;
    int filtered, ppm, phase;
};

// Stretch 64 -> 65 or shorten 66 -> 65 stereo frames at the unplayed
// tail. Interpolate one frame of phase over the overlap. Preserve endpoints
// and use the same weights in both channels, even across a ring wrap.
static inline void arc_blend(struct ya_playback *s, int step, int span)
{
    unsigned base=(s->head+s->queued-(span+1-step))%YA_CAPACITY;
    for (int i=step>0?span:1; i>=1 && i<=span; i-=step) {
        unsigned dst=((base+i)%YA_CAPACITY)*YA_CHANNELS;
        unsigned src=((base+i-step)%YA_CAPACITY)*YA_CHANNELS;
        for (unsigned c=0;c<YA_CHANNELS;++c) {
            int sample=(span-i)*s->pcm[dst+c]+i*s->pcm[src+c];
            s->pcm[dst+c]=(int16_t)((sample+(sample<0?-span/2:span/2))/span);
        }
    }
    s->queued+=step;
}

static inline void arc_adjust(struct arc_rate *r, const struct ya_pcm *pcm,
                              struct ya_playback *s, unsigned received)
{
    if (!received) return; // a short ALSA write/EAGAIN must not correct twice
    r->idle=0;
    unsigned period=pcm->period;
    r->samples+=received;
    if (r->samples>=pcm->rate/10) {
        r->samples%=pcm->rate/10;
        struct snd_pcm_status status={0};
        if (ioctl(pcm->fd,SNDRV_PCM_IOCTL_STATUS,&status) ||
            status.state!=SNDRV_PCM_STATE_RUNNING || status.avail>4*period) {
            r->ppm=r->phase=r->filtered=0;
            return; // transport owner handles unplug, XRUN and suspend
        }
        // Include the data about to be written. Avoid codec-specific delay.
        int fill=(int)(4*period-status.avail+s->queued);
        int error=(int)(2*period)-fill;
        r->filtered+=(error*16-r->filtered)/4;
        int excess=r->filtered/16, band=(int)period/8;
        excess=excess>band ? excess-band : excess<-band ? excess+band : 0;
        int ppm=excess*1000/(int)period;
        r->ppm=ppm>500 ? 500 : ppm<-500 ? -500 : ppm;
    }
    r->phase+=r->ppm*(int)received;
    if (r->phase>=1000000 || r->phase<=-1000000) {
        int step=r->phase>0 ? 1 : -1;
        // Keep one packet's receive reservation. Never accumulate a large
        // catch-up after tiny packets or backpressure.
        if (received>=32 && (step<0 || s->queued<YA_CAPACITY-YA_PACKET)) {
            // Small CoreAudio blocks can be exactly 32 or 64 frames.
            arc_blend(s,step,received>=66 ? 64 : (int)received-2);
            r->phase-=step*1000000;
        } else r->phase=step*1000000;
    }
}

// Start a short sound that never reached the two-period threshold. No
// empty START on idle, no replay after reset, no repeated status probe.
static inline int arc_quiet(struct arc_rate *r, const struct ya_pcm *pcm)
{
    if (r->idle<10) ++r->idle;
    if (!r->primed || r->primed>=2*pcm->period) return 0;
    r->primed=2*pcm->period;
    return ioctl(pcm->fd,SNDRV_PCM_IOCTL_START,0) ? -errno : 0;
}
