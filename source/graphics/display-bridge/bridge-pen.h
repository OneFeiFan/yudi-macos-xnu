// SPDX-License-Identifier: GPL-3.0
#pragma once

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include "anland_tablet.h"
#include "display_viewport.h"
#include "../../xnulinux/kexts/XnuInput/YudiPenWire.h"

_Static_assert(sizeof(struct yudi_pen_record)==8, "input_in record size");

struct bridge_pen {
    anland_tablet decoder;
    struct yudi_pen_sample last;
    uint32_t staged, active;
    unsigned next;
    ssize_t failed_write; // input_in shares record alignment with the keyboard
    uint16_t sequence;
    double started, sent;
    uint32_t wait_for_lift; // only that source can confirm its own lift
};

static inline int bridge_pen_write(struct bridge_pen *pen, int fd, double now) {
    struct yudi_pen_record records[3];
    yudi_pen_encode(&pen->last,pen->sequence++,records);
    ssize_t sent;
    do { sent=write(fd,records,sizeof(records)); } while (sent<0 && errno==EINTR);
    if (sent!=(ssize_t)sizeof(records)) {
        pen->failed_write=sent;
        if (sent>=0) errno=EIO;
        return -1;
    }
    pen->sent=now;
    return 1;
}

static inline int bridge_pen_leave(struct bridge_pen *pen,int fd,double now) {
    if (!pen->active) return 1;
    pen->active=0;
    pen->last=(struct yudi_pen_sample){.x=pen->last.x,.y=pen->last.y};
    return bridge_pen_write(pen,fd,now);
}

// Missing fragments must not reuse axes from a previous stroke.
static inline int bridge_pen_reset(struct bridge_pen *pen,int fd,double now) {
    if (pen->last.flags&YUDI_PEN_TIP) pen->wait_for_lift=pen->active;
    pen->next=0;
    pen->staged=0;
    memset(&pen->decoder,0,sizeof(pen->decoder));
    return bridge_pen_leave(pen,fd,now);
}

// The existing display loop calls this even when the pen is stationary.
// A crashed host cannot leave the guest with a permanently pressed tip.
static inline int bridge_pen_tick(struct bridge_pen *pen,int fd,double now) {
    if (pen->next && now-pen->started>100) return bridge_pen_reset(pen,fd,now);
    if (pen->active && now-pen->sent>=YUDI_PEN_REFRESH_MS) return bridge_pen_write(pen,fd,now);
    return 0;
}

// 0: ordinary input, 1: pen record consumed, -1: sink error. The upstream
// assembler allows sparse updates. PEN-1 instead emits one full quartet, so
// reject reordered, incomplete, cross-tool and regressing samples.
static inline int bridge_pen_feed(struct bridge_pen *pen,int fd,
                                  const anland_device_input_t *event,
                                  struct display_viewport v,double now) {
    if (!anland_tablet_is_event(event->type)) {
        if (pen->next && bridge_pen_reset(pen,fd,now)<0) return -1;
        return 0;
    }
    if (fd<0) return 1;
    uint32_t tool;
    memcpy(&tool,&event->tablet_tool.tool_id,sizeof(tool));
    if (event->type!=ANLAND_DEVICE_IN_TABLET_TOOL+pen->next ||
        (pen->next && (tool!=pen->staged || now-pen->started>100)))
        return bridge_pen_reset(pen,fd,now);
    if (!pen->next) {
        if (event->tablet_tool.tool_type!=TABLET_TOOL_PEN)
            return bridge_pen_reset(pen,fd,now);
        pen->staged=tool;
        pen->started=now;
    }
    anland_tablet_sample old,s;
    int result=anland_tablet_feed(&pen->decoder,event,&old,&s);
    if (result<0) return bridge_pen_reset(pen,fd,now);
    if (!result) { ++pen->next; return 1; }
    pen->next=0;

    // One physical pen surface. Never splice coordinates from the other NVT
    // model into an ongoing stroke. A previously held tip must lift first.
    if (pen->active && pen->active!=s.tool_id) return 1;
    if ((s.flags&TABLET_FLAG_CANCELED) ||
        ((old.flags&TABLET_FLAG_PROXIMITY) && (int32_t)(s.time_msec-old.time_msec)<0))
        return bridge_pen_reset(pen,fd,now);
    bool tip=(s.flags&TABLET_FLAG_TIP_DOWN)!=0;
    if (pen->wait_for_lift==s.tool_id) {
        if (tip) return 1;
        pen->wait_for_lift=0;
    }
    if (!(s.flags&TABLET_FLAG_PROXIMITY)) return bridge_pen_leave(pen,fd,now);
    if (tip && !pen->active && (old.flags&TABLET_FLAG_TIP_DOWN)) return 1;
    // Coordinates are output pixels. Letterbox bars cannot start a stroke
    // against the edge of the guest, including on a resized desktop.
    float x=s.x-(float)v.x, y=s.y-(float)v.y;
    if (v.width<2 || v.height<2 || x<0 || y<0 ||
        x>(float)(v.width-1) || y>(float)(v.height-1)) {
        if (tip) pen->wait_for_lift=s.tool_id;
        return bridge_pen_leave(pen,fd,now);
    }
    pen->active=s.tool_id;
    pen->last=(struct yudi_pen_sample){
        .x=(uint16_t)(x*YUDI_PEN_COORD_MAX/(float)(v.width-1)+0.5f),
        .y=(uint16_t)(y*YUDI_PEN_COORD_MAX/(float)(v.height-1)+0.5f),
        .pressure=tip ? (uint16_t)(s.pressure*YUDI_PEN_PRESSURE_MAX+0.5f) : 0,
        .tilt_x=(int8_t)s.tilt_x,.tilt_y=(int8_t)s.tilt_y,
        .flags=(uint8_t)(YUDI_PEN_IN_RANGE | (tip ? YUDI_PEN_TIP : 0) |
                 ((s.buttons&TABLET_BUTTON_PRIMARY) ? YUDI_PEN_BARREL : 0) |
                 ((s.buttons&TABLET_BUTTON_SECONDARY) ? YUDI_PEN_SECONDARY : 0)),
        .distance=(uint8_t)(s.distance*255+0.5f)
    };
    return bridge_pen_write(pen,fd,now);
}
