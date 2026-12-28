// SPDX-License-Identifier: GPL-3.0-or-later
// Accelerated synthetic USB clock. No opens, no sound card, no wall-clock loop.
#define _GNU_SOURCE
#include <assert.h>
#include <sys/eventfd.h>
#include "../tools/boot-native/audio-alsa.h"
#include "../tools/boot-native/audio-source.h"

static unsigned calls,starts,avail;
static int state;
static int status_ioctl(int fd,unsigned long cmd,void *arg)
{
    assert(fd==19);
    if (cmd==SNDRV_PCM_IOCTL_START) { ++starts; return 0; }
    assert(cmd==SNDRV_PCM_IOCTL_STATUS);
    ++calls;
    struct snd_pcm_status *s=arg;
    s->avail=avail;
    s->state=state;
    return 0;
}
#define ioctl status_ioctl
#include "../tools/boot-native/audio-host/arc-rate.h"
#undef ioctl

static void overlap(int delta,unsigned span)
{
    struct ya_playback s={.head=YA_CAPACITY-12,.queued=span+1-delta};
    for (unsigned i=0;i<s.queued;++i) {
        unsigned index=(s.head+i)%YA_CAPACITY;
        s.pcm[index*2]=(int16_t)(span*i);
        s.pcm[index*2+1]=-(int16_t)(span*i);
    }
    arc_blend(&s,delta,(int)span);
    assert(s.queued==span+1);
    for (int i=0;i<=(int)span;++i) {
        unsigned index=(s.head+i)%YA_CAPACITY;
        assert(s.pcm[2*index]==((int)span-delta)*i);
        assert(s.pcm[2*index+1]==-((int)span-delta)*i);
    }
}

// A block is published once per source block. Consume at a different
// rate using integer fractional frames. Include bounded callback jitter.
static void clocks(unsigned period,unsigned block,int ppm)
{
    const struct ya_pcm pcm={19,48000,period};
    struct ya_playback stream={0};
    struct arc_rate rate={0};
    int phase=0,corrected=0,previous=0;
    unsigned fill=0,minimum=4*period,maximum=0;
    calls=0;
    bool running=false;
    state=SNDRV_PCM_STATE_PREPARED;
    for (unsigned i=0;i<3600*48000/block;++i) {
        if (running) {
            int jitter=(int)((i*7)%25)-12;
            phase+=(int)block*ppm;
            int used=(int)block+phase/1000000+jitter-previous;
            phase%=1000000;
            previous=jitter;
            assert(used>0 && fill>(unsigned)used);
            fill-=(unsigned)used;
        }
        avail=4*period-fill;
        stream.queued=block;
        arc_adjust(&rate,&pcm,&stream,block);
        int delta=(int)stream.queued-(int)block;
        assert(delta>=-1 && delta<=1 && (!delta || delta*ppm>0));
        corrected+=delta;
        fill+=stream.queued;
        stream.head=(stream.head+stream.queued)%YA_CAPACITY;
        if (!running && fill>=2*period) { running=true; state=SNDRV_PCM_STATE_RUNNING; }
        if (running && fill<minimum) minimum=fill;
        if (fill>maximum) maximum=fill;
        assert(fill<4*period);
    }
    assert(minimum>period && maximum<3*period && calls==36000);
    int target=(int)((int64_t)3600*48000*ppm/1000000);
    int error=target-corrected;
    assert(error<(int)period && error>-(int)period);
    printf("clock seconds=3600 period=%u block=%u ppm=%+d without=%+d adjusted=%+d residual=%+d depth=[%u,%u] checks=%u\n",
           period,block,ppm,target,corrected,error,minimum,maximum,calls);
}

static void boundaries(void)
{
    struct ya_pcm pcm={19,48000,240};
    struct ya_playback stream={.queued=240};
    struct arc_rate rate={.samples=4560,.ppm=500,.phase=999990};
    arc_adjust(&rate,&pcm,&stream,0); // EAGAIN or partial write
    assert(rate.phase==999990 && stream.queued==240);
    state=SNDRV_PCM_STATE_XRUN;
    arc_adjust(&rate,&pcm,&stream,240);
    assert(!rate.ppm && !rate.phase && !rate.filtered && stream.queued==240);
    for (int i=0;i<50;++i) assert(!arc_quiet(&rate,&pcm));
    assert(rate.idle==10 && !starts);
    rate.primed=64;
    assert(!arc_quiet(&rate,&pcm) && starts==1);
    assert(!arc_quiet(&rate,&pcm) && starts==1);
    arc_adjust(&rate,&pcm,&stream,240);
    assert(!rate.idle);
}

static void idle(void)
{
    int pair[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK,0,pair));
    uint64_t area[YAS_SIZE/8]={0};
    uint8_t *map=(void *)area;
    struct yas_source s={.slot=pair[0],.shm=eventfd(0,EFD_NONBLOCK),.map=map,.attached=true,.quantum=240};
    assert(s.shm>=0);
    area[YAS_RUNS/8]=1;
    area[YAS_WRITTEN/8]=12;
    assert(!yas_tick(&s) && s.idle);
    area[YAS_RUNS/8]=2;
    uint32_t magic=YAS_MAGIC;
    memcpy(map,&magic,4);
    memset(map+YAS_RING+12*4,0x56,64*4);
    area[YAS_WRITTEN/8]+=64;
    assert(yas_tick(&s)==64 && !s.idle);
    struct { struct audio_msg h; unsigned char data[64*4]; } packet;
    assert(recv(pair[1],&packet,sizeof(packet),0)==sizeof(packet));
    assert(packet.h.type==AUDIO_MSG_PCM && packet.h.size==64*4);
    for (unsigned i=0;i<64*4;i++) assert(packet.data[i]==0x56);
    memset(map,0,4);
    assert(!yas_tick(&s) && s.idle);
    area[YAS_RUNS/8]+=2; // unknown prior run must not enter the stream
    area[YAS_WRITTEN/8]+=64;
    memcpy(map,&magic,4);
    assert(!yas_tick(&s) && !s.idle && s.synced);
    assert(recv(pair[1],&packet,sizeof(packet),0)<0 && errno==EAGAIN);
    close(pair[0]);close(pair[1]);close(s.shm);
}
int main(void)
{
    overlap(1,64);overlap(-1,64);overlap(1,30);overlap(-1,62);
    clocks(240,240,220);clocks(240,240,-220);
    clocks(960,960,220);clocks(960,960,-220);
    clocks(240,240,0);clocks(240,64,-220);clocks(240,32,220);
    boundaries();idle();
    puts("wrap=stereo first_idle_packet=kept missed_run=skipped short_sound=start_once idle=backoff XRUN=reset");
    return 0;
}
