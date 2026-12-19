// SPDX-License-Identifier: GPL-2.0-or-later
#include "../tools/gpu-b13/helpers/playback-receipt.h"
#include <assert.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    assert(argc == 2);
    int scenario = atoi(argv[1]);
    Playback p = {.max_time=21.99, .visible=scenario == 4 ? 0 : 200};
    VideoSample v = {.format=0x78343230, .surface=701, .width=3840, .height=2160,
                     .planes=2, .stride0=8000, .stride1=8000, .bytes=27656704, .pts=0};
    observe(&p, v, stdout);
    observe(&p, v, stdout);
    assert(p.frames == 1);
    v.pts = scenario == 9 ? .041666666 : 21.958333;
    if (scenario == 1) v.format = 0x42475241;
    if (scenario == 2) v.planes = 1;
    if (scenario == 3) v.surface = 0;
    if (scenario == 6) v.stride1 = 0;
    if (scenario == 7) v.width = 1920;
    observe(&p, v, stdout);
    assert(p.frames == 2);
    if (scenario == 8) p.max_time = 2;
    bool ended = scenario != 5;
    bool ok = completion(stdout, &p, ended, ended ? "ended" : "failed", scenario == 10 ? 12.0 : 22.0);
    assert(ok == (scenario == 0));
}
