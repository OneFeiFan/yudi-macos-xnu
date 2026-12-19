// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

typedef struct {
    uint32_t format, surface;
    size_t width, height, planes, stride0, stride1, bytes;
    double pts;
} VideoSample;

typedef struct {
    unsigned frames, x420, visible;
    double max_time;
    VideoSample last;
} Playback;

static void output_receipt(FILE *log, const Playback *p) {
    const VideoSample *v = &p->last;
    char format[5] = {0};
    for (int i = 0; i < 4; i++) {
        unsigned c = (v->format >> (24 - i * 8)) & 255;
        format[i] = c >= 33 && c < 127 ? (char)c : '?';
    }
    fprintf(log, "YUDI_PLAYBACK_OUTPUT frame=%u pts=%.3f fmt=%s size=%zux%zu planes=%zu "
                 "stride0=%zu stride1=%zu iosurface=%u bytes=%zu\n",
            p->frames, v->pts, format, v->width, v->height, v->planes,
            v->stride0, v->stride1, v->surface, v->bytes);
}

// Count one observation per distinct presentation timestamp. Never request
// conversion of mismatched frames just to satisfy the acceptance condition.
static void observe(Playback *p, VideoSample v, FILE *log) {
    if (!isfinite(v.pts) || (p->frames && v.pts <= p->last.pts)) return;
    p->last = v;
    ++p->frames;
    if (v.format == 0x78343230u /* x420 */ && v.planes == 2 &&
        v.width == 3840 && v.height == 2160 && v.surface && v.bytes &&
        v.stride0 >= 7680 && v.stride1 >= 7680) ++p->x420;
    if (p->frames == 1 || !(p->frames % 24)) output_receipt(log, p);
}

static bool completion(FILE *log, const Playback *p, bool ended, const char *reason, double duration) {
    bool ok = ended && isfinite(duration) && fabs(duration - 22.0) < 0.0005 && p->visible &&
              p->max_time + 1.0 >= duration && p->last.pts + 1.0 >= duration &&
              p->frames >= 2 && p->frames == p->x420;
    // The console relay only retains the tail of the log at each checkpoint.
    if (p->frames) output_receipt(log, p);
    fprintf(log, "YUDI_PLAYBACK_DONE ok=%d reason=%s mode=observed max_time=%.3f "
                 "duration=%.3f visible_ready_ticks=%u observed_frames=%u observed_x420_iosurface=%u\n",
            (int)ok, reason, p->max_time, duration, p->visible, p->frames, p->x420);
    return ok;
}
