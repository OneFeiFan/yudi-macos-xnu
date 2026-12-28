// SPDX-License-Identifier: MIT
// Synchronous replay of the actual worker and single-writer drain. All
// supplies, timing, stalls and partial writes are synthetic.
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/types.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>
#include <errno.h>
#include <string.h>

enum { IDLE, CROSS, OVERWRITE, PARTIAL, EXPIRE, TIMEOUT };
static unsigned mode, round_, before_read, block_once;
static unsigned fast_ms, flag_count, recovered_ms, recovery_at;
static uint64_t previous_sample, boot_ms, mono_ms;
static ssize_t output(int fd, const void *data, size_t n) {
    if (block_once && n==32) {
        block_once=0;
        return write(fd,data,11);
    }
    return write(fd,data,n);
}
static int instant(clockid_t kind,struct timespec *ts) {
    uint64_t ms=0;
    if (kind==CLOCK_BOOTTIME) {
        ms=boot_ms;
        if (before_read && round_==1 && mode==CROSS) ms-=28800000;
        before_read=0;
    } else if (kind==CLOCK_MONOTONIC) ms=mono_ms;
    else if (kind==CLOCK_REALTIME) ms=boot_ms+1700000000000ULL;
    else assert(0);
    ts->tv_sec=ms/1000;
    ts->tv_nsec=(ms%1000)*1000000;
    return 0;
}
static int nap(clockid_t kind,int flags,const struct timespec *ts,struct timespec *rest);
#define write output
#define clock_gettime instant
#define clock_nanosleep nap
#include "host.h"
#undef write
#undef clock_gettime
#undef clock_nanosleep

static struct bridge_keyboard keys;
static int file;
static int nap(clockid_t kind,int flags,const struct timespec *ts,struct timespec *rest) {
    assert(kind==CLOCK_BOOTTIME && flags==TIMER_ABSTIME && !rest);
    uint64_t delay=yp_ms(*ts)-boot_ms;
    assert(delay==1000||delay==15000);
    if (round_==1) fast_ms=delay;
    if (mode==PARTIAL && round_==1) block_once=1;
    if (mode==EXPIRE && round_==1) boot_ms+=YP_SECONDS*1000;
    if (!(round_==1 && mode==OVERWRITE) && !(mode==TIMEOUT && round_>=1 && round_<4)) {
        bridge_keyboard_flush(&keys,file);
        yp_drain(&keys,file);
    }
    if (mode==EXPIRE && round_==1) boot_ms-=YP_SECONDS*1000;
    if (round_==(mode==TIMEOUT ? 4u : 3u)) return EINVAL; // stop the synchronous test worker
    ++round_;
    boot_ms+=delay;
    mono_ms+=delay;
    if (round_==1 && mode!=IDLE) {
        boot_ms+=28800000;
        recovery_at=boot_ms;
    }
    before_read=1;
    return 0;
}

static void replay(unsigned scenario,const char *name) {
    FILE *sink=fopen(name,"wb+");
    assert(sink);
    file=fileno(sink);
    mode=scenario;
    round_=block_once=fast_ms=recovered_ms=flag_count=0;
    before_read=1; boot_ms=mono_ms=60000; previous_sample=0;
    recovery_at=0;
    memset(&keys,0,sizeof(keys));
    (void)yp_start;
    yp_sample_loop(NULL);
    assert(!keys.pending);
    rewind(sink);
    struct yp_record rec;
    unsigned index=0,present=0,flags=0;
    uint32_t sample_at=0;
    while (fread(&rec,1,sizeof rec,sink)==sizeof rec) {
        if (rec.type!=YP_TYPE || (rec.code>>14)!=index) { index=0; continue; }
        if (!index) sample_at=rec.value;
        if (++index<4) continue;
        index=0;
        assert(sample_at>previous_sample);
        previous_sample=sample_at;
        flags=rec.value&65535;
        if (flags&YP_WAKE) ++flag_count;
        if ((flags&127)==40 && (flags>>7&7)==YP_DRAINING) {
            ++present;
            if (!recovered_ms && recovery_at && sample_at*1000>recovery_at)
                recovered_ms=sample_at*1000-recovery_at;
        }
    }
    assert(present>=2);
    printf("%s next_ms=%u wake_markers=%u recovered_ms=%u\n",name,fast_ms,flag_count,recovered_ms);
    fclose(sink);
}
int main(int argc,char **argv) {
    assert(argc==3);
    replay(atoi(argv[1]),argv[2]);
    return 0;
}
