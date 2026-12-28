// SPDX-License-Identifier: GPL-3.0-or-later
// Same bracketing as the REC keyboard: layout or scheduling stalls are not
// suspend. Ignore sub-millisecond noise and reset independently on both ends.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <time.h>

struct arc_time {
    bool sampled;
    int64_t upper;
};
static inline bool arc_observe(struct arc_time *clock, int64_t before, int64_t boot, int64_t after)
{
    int64_t high=boot-before, low=boot-after;
    bool resumed=clock->sampled && low > clock->upper+1000000;
    if (!clock->sampled || resumed || high<clock->upper) clock->upper=high;
    clock->sampled=true;
    return resumed;
}
static inline int64_t arc_nanos(struct timespec t)
{
    return (int64_t)t.tv_sec*1000000000+t.tv_nsec;
}
static inline bool arc_resumed(struct arc_time *clock)
{
    struct timespec before,boot,after;
    if (clock_gettime(CLOCK_MONOTONIC,&before) || clock_gettime(CLOCK_BOOTTIME,&boot) ||
        clock_gettime(CLOCK_MONOTONIC,&after)) return false;
    return arc_observe(clock,arc_nanos(before),arc_nanos(boot),arc_nanos(after));
}
