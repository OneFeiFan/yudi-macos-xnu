// SPDX-License-Identifier: GPL-2.0-only
#include "test_fox_audio_io.h"

static void sync_host(char phase)
{
    assert(write(4,&phase,1)==1);
    char ok;
    assert(read(4,&ok,1)==1 && ok==phase);
}

int main(void)
{
    alarm(12);
    Float64 sample;
    UInt64 host,seed;
    float block[480*2];
    for (mode=NO_DEVICE; mode<GOOD; mode++) {
        assert(startIO(NULL,kDevice,12)==kAudioHardwareNotReadyError);
        assert(!handles && !mappings && !gRunning && !gShared);
    }
    assert(mix(block,480)==kAudioHardwareNotReadyError);
    for (unsigned pass=0; pass<2; pass++) {
        now=100;
        assert(!startIO(NULL,kDevice,12) && !startIO(NULL,kDevice,13));
        assert(handles==1 && mappings==1 && gRunning==2 && gShared->runs==pass+1);
        assert(!stopIO(NULL,kDevice,13) && handles==1 && mappings==1 && gRunning==1);
        now+=24000000; // one second in 125/3 ns ticks
        assert(!zeroTimeStamp(NULL,kDevice,12,&sample,&host,&seed));
        assert(seed==pass+1 && sample==32768 && host==100+32768*500);
        assert(mix(block,XNU_SOUND_FRAMES+1)==kAudioHardwareIllegalOperationError);
        assert(!pthread_mutex_lock(&gMixLock));
        assert(mix(block,1)==kAudioHardwareNotReadyError);
        assert(!pthread_mutex_unlock(&gMixLock));
        sync_host('S');
        struct timespec t;
        assert(!clock_gettime(CLOCK_MONOTONIC,&t));
        for (int i=0;i<100;i++) {
            t.tv_nsec+=10000000;
            if (t.tv_nsec>=1000000000) { t.tv_sec++; t.tv_nsec-=1000000000; }
            assert(!clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&t,NULL));
            for (int j=0;j<480;j++) {
                int16_t v=(int16_t)(pass*48000+i*480+j+1);
                block[2*j]=(float)v/32767.0f;
                block[2*j+1]=(float)(int16_t)-v/32767.0f;
            }
            assert(!mix(block,480));
        }
        sync_host('D');
        assert(!stopIO(NULL,kDevice,12));
        assert(!gRunning && !gShared && !handles && !mappings);
        assert(!stopIO(NULL,kDevice,12) && mix(block,480)==kAudioHardwareNotReadyError);
        assert(zeroTimeStamp(NULL,kDevice,12,&sample,&host,&seed)==kAudioHardwareNotReadyError);
        sync_host('C');
    }
    close(3); close(4);
    puts("HAL callbacks: unavailable=4 clients=2 timestamps=ok reopen=ok handles=0 mappings=0");
    return 0;
}
