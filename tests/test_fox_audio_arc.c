// SPDX-License-Identifier: GPL-3.0-or-later
#include "test_fox_audio_session.h"

static uint8_t *area;
static void mix(unsigned first)
{
    uint64_t *w=(void *)(area+YAS_WRITTEN);
    uint64_t at=__atomic_load_n(w,__ATOMIC_RELAXED);
    int16_t *ring=(void *)(area+YAS_RING);
    for (unsigned i=0;i<64;i++) {
        unsigned j=2*((at+i)%YAS_CAPACITY);
        ring[j]=(int16_t)(first+i);
        ring[j+1]=-ring[j];
    }
    __atomic_store_n(w,at+64,__ATOMIC_RELEASE);
}
static void open_stream(anland_device *d)
{
    start_session(d);
    publication=memfd_create("SND1-synthetic",MFD_CLOEXEC);
    assert(publication>=0 && !ftruncate(publication,YAS_SIZE));
    area=mmap(NULL,YAS_SIZE,PROT_READ|PROT_WRITE,MAP_SHARED,publication,0);
    assert(area!=MAP_FAILED);
    *(uint64_t *)(area+YAS_RUNS)=1;
    *(uint32_t *)area=YAS_MAGIC;
    arc_pump(&arc,d,201);
    assert(!arc.waiting && arc.clock.started);
    for (int i=0;i<1000 && !arc.clock.synced_run;i++) usleep(1000);
    assert(arc.clock.synced_run==1);
}
static void control(void)
{
    struct arc_time t={0};
    assert(!arc_observe(&t,0,0,0));
    assert(!arc_observe(&t,0,100000000,100000000)); // descheduled, no suspend
    assert(arc_observe(&t,100000000,300000000,100000000));
    assert(!arc_observe(&t,110000000,310000000,110000000));
    unsetenv("YUDI_REC_ARC");
    unsetenv("YUDI_REC_MUTE");
    anland_device d={.fd=-1};
    arc_attach(&arc,&d);
    assert(!arc.waiting && !d.release && arc_enable(path)<0);
    assert(!setenv("YUDI_REC_ARC","1",1));
    assert(arc_enable(NULL)<0 && arc_enable("/dev/snd/pcmC1D2c")<0);
    assert(!setenv("YUDI_REC_MUTE","bad",1) && arc_enable(path)<0 && !opens);
    assert(!setenv("YUDI_REC_MUTE","0",1));
    open_stream(&d);
    mix(1);
    progress(&frames,64);
    assert(!raise(SIGUSR1));
    progress(&drops,1);
    mix(700);
    usleep(30000);
    assert(frames==64);
    assert(!raise(SIGUSR2));
    progress(&drops,2);
    usleep(10000);
    mix(65);
    progress(&frames,128);
    ++sleep_seconds;
    progress(&drops,3);
    usleep(10000);
    mix(129);
    progress(&frames,192);
    end_session(&d);
    assert(!munmap(area,YAS_SIZE));
    assert(drops==4 && frames==192);
    assert(!setenv("YUDI_REC_MUTE","1",1));
    open_stream(&d);
    mix(700);
    usleep(30000);
    assert(frames==192);
    assert(!raise(SIGUSR2));
    progress(&drops,5);
    usleep(10000);
    mix(193);
    progress(&frames,256);
    end_session(&d);
    assert(!munmap(area,YAS_SIZE));
    assert(frames==256 && drops==6);
    puts("ARC: disabled=ok late_publication=ok slot=4 mute=ok boot_gap=ok reconnect=ok samples=256");
}
static void withdraw(void)
{
    anland_device d={.fd=-1};
    unsigned before=drops;
    start_session(&d);
    // A pipe only simulates the publication's poll response, not a kernel mapping.
    int p[2];
    assert(!pipe2(p,O_CLOEXEC));
    publication=p[0];
    arc_pump(&arc,&d,201);
    assert(arc.clock.started);
    close(p[1]);
    progress(&drops,before+1); // ALSA returned even though the display fd is still borrowed
    assert(fcntl(sender,F_GETFD)>=0);
    end_session(&d);
    int pair[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    fault=FALLBACK;
    unsigned tries=opens;
    assert(!ya_launch(&out,&pair[1],path));
    struct pollfd watch={pair[0],POLLIN,0};
    assert(poll(&watch,1,1500)==1 && (watch.revents&POLLHUP));
    char sample;
    assert(recv(pair[0],&sample,1,MSG_DONTWAIT)==0);
    ya_stop(&out);
    assert(opens==tries+1);
    close(pair[0]);
    puts("ARC: publication HUP -> worker/PCM returned before Anland close, 44.1-only refused");
}
int main(void)
{
    alarm(10);
    control();
    withdraw();
    return 0;
}
