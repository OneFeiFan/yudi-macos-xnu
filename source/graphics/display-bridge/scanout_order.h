/* SPDX-License-Identifier: GPL-3.0 */
#pragma once

#include "shared_scanout.h"

enum scanout_source {
    SCANOUT_NONE,
    SCANOUT_LIVE,
    SCANOUT_SHARED,
    SCANOUT_DIRECT,
};

static inline enum scanout_source scanout_choose(unsigned int last,
    unsigned int live, unsigned int shared, unsigned int direct)
{
    enum scanout_source source = SCANOUT_NONE;
    if (yudi_scanout_after(live, last)) {
        last = live;
        source = SCANOUT_LIVE;
    }
    if (yudi_scanout_after(shared, last)) {
        last = shared;
        source = SCANOUT_SHARED;
    }
    if (yudi_scanout_after(direct, last))
        source = SCANOUT_DIRECT;
    return source;
}
