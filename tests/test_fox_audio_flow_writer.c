// SPDX-License-Identifier: GPL-2.0-only
// Reuse the existing mock IOKit handles and the exact patched callbacks.
#include "test_fox_audio_io.h"
#include "test_fox_audio_controls.h"

// 24 MHz Mach timebase for repeated GetZeroTimeStamp calls. Both clocks
// advance independently during steady playback. Control fd 4 is test-only.
static UInt64 mach_now(void)
{
    struct timespec t;
    assert(!clock_gettime(CLOCK_MONOTONIC,&t));
    return (UInt64)t.tv_sec*24000000 + (UInt64)t.tv_nsec*3/125;
}

int main(void)
{
    alarm(14);
    mode=GOOD;
    check_controls();
    unsigned cmd[3], blocks=0, restarts=0, queries=0, epochs=0;
    UInt64 last_stamp=0;
    for (;;) {
        assert(read(4,cmd,sizeof(cmd))==sizeof(cmd));
        if (cmd[0]=='S') {
            assert(!gRunning && !mappings && !handles);
            now=mach_now();
            assert(!startIO(NULL,kDevice,1) && !startIO(NULL,kDevice,2));
            assert(!stopIO(NULL,kDevice,2) && gRunning==1);
            ++restarts;
        } else if (cmd[0]=='T') {
            assert(!stopIO(NULL,kDevice,1) && !gRunning && !mappings && !handles);
        } else if (cmd[0]=='G' || cmd[0]=='M' || cmd[0]=='D') {
            assert(gRunning==1 && !cmd[1]);
            set_output(cmd[0],cmd[2]);
        } else if (cmd[0]=='W') {
            assert(gRunning==1 && cmd[1]<=200 && cmd[2]<=2);
            struct timespec next;
            assert(!clock_gettime(CLOCK_MONOTONIC,&next));
            float pcm[480];
            for (unsigned i=0;i<cmd[1];++i) {
                // One synthetic client changes its own gain before mixing.
                float gain=(float)cmd[2]*0.5f;
                for (unsigned j=0;j<240;++j) {
                    unsigned sample=(blocks*240+j)%8192+1;
                    float v=(float)(sample*2)/32767.0f;
                    pcm[2*j]=v*gain;
                    pcm[2*j+1]=-v*gain;
                }
                next.tv_nsec+=5000000;
                if (next.tv_nsec>=1000000000) { next.tv_sec++; next.tv_nsec-=1000000000; }
                assert(!clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&next,NULL));
                now=mach_now();
                Float64 sample;
                UInt64 host, seed;
                assert(!zeroTimeStamp(NULL,kDevice,1,&sample,&host,&seed));
                assert(seed==restarts && host<=now && host>=last_stamp);
                assert((UInt64)sample%kPeriod==0 && host==gAnchor+(UInt64)sample*500);
                if (last_stamp && last_stamp<host) ++epochs;
                last_stamp=host;
                ++queries;
                assert(!mix(pcm,240));
                ++blocks;
            }
        } else {
            assert(cmd[0]=='Q' && !gRunning && epochs && !mappings && !handles);
            printf("HAL: callbacks=%u frames=%u timestamps=%u epoch_changes=%u starts=%u handles=0 mappings=0\n",
                   blocks,blocks*240,queries,epochs,restarts);
            assert(notices==6);
            printf("HAL: controls=volume,mute output=main changes=%u duplicate=0\n",notices);
            break;
        }
        assert(write(4,&blocks,sizeof(blocks))==sizeof(blocks));
    }
    close(4);close(3);
    return 0;
}
