// SPDX-License-Identifier: GPL-3.0-or-later
// Include only in the staged B13 bridge. One serialized Anland owner, no
// audio worker or shared mapping before the consumer offers its real format.
#pragma once
#include "../audio-clock.h"
#include <stdlib.h>

struct arc_bridge {
    struct yas_clock clock;
    double retry;
    bool waiting;
};

static inline void arc_detach(void *data)
{
    struct arc_bridge *session=data;
    session->waiting=false;
    yas_clock_stop(&session->clock);
}

static inline void arc_attach(struct arc_bridge *session, anland_device *device)
{
    arc_detach(session);
    const char *enabled=getenv("YUDI_REC_ARC");
    if (!enabled || strcmp(enabled,"1")) return;
    anland_device_set_pre_release_cb(device,arc_detach,session);
    session->retry=0;
    session->waiting=true;
}

static inline void arc_pump(struct arc_bridge *session, anland_device *device, double now)
{
    if (!session->waiting || now<session->retry) return;
    // Re-read the borrowed fd. Anland can change it on every pickup.
    session->retry=now+100;
    int slot=anland_device_audio_fd(device);
    if (slot<0) return;
    struct pollfd p={slot,POLLIN,0};
    if (poll(&p,1,0)<=0) return;
    if (p.revents & (POLLHUP|POLLERR|POLLNVAL)) {
        session->waiting=false;
        return;
    }
    if (!(p.revents & POLLIN)) return;
    // The owner may start later than the display. Leave FORMAT unconsumed
    // on open failure. No samples or failed runs are retained here.
    if (!yas_clock_open(&session->clock,slot)) session->waiting=false;
}
