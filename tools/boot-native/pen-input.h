// SPDX-License-Identifier: GPL-3.0-or-later
// One zero-initialized converter per evdev node. No I/O or session globals.
#ifndef YUDI_PEN_INPUT_H
#define YUDI_PEN_INPUT_H

#include <linux/input.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "protocol.h"

enum { YUDI_PEN_RECORDS = 4, YUDI_PEN_INVALID = -1, YUDI_PEN_RESYNC = -2 };
enum yudi_pen_phase { YUDI_PEN_OFF, YUDI_PEN_READY, YUDI_PEN_DRAIN, YUDI_PEN_NEED_STATE };

struct yudi_pen_config {
    const char *name;               // EVIOCGNAME, borrowed only by init
    uint16_t bustype;               // EVIOCGID
    uint32_t tool_id, device_id;    // unique stable IDs within the Anland session
    uint32_t width, height;         // actual output pixels, after rotation
    unsigned rotation;              // clockwise, 0/90/180/270
};

// Re-read all six EVIOCGABS values and EVIOCGKEY on attach and after a drop.
// Never infer contact from pressure, or proximity from the distance axis.
struct yudi_pen_snapshot {
    struct input_absinfo x, y, pressure, tilt_x, tilt_y, distance;
    bool proximity, tip;            // BTN_TOOL_PEN, BTN_TOUCH
    uint32_t buttons;               // TABLET_BUTTON_PRIMARY / SECONDARY, if reported
};

struct yudi_pen {
    struct yudi_pen_config config;
    struct yudi_pen_snapshot pending;
    enum yudi_pen_phase phase;
    bool dirty, visible, wait_for_lift;
    float last_x, last_y;           // last committed point, not the in-flight sample
};

static inline int yudi_pen_init(struct yudi_pen *pen, const struct yudi_pen_config *c,
                                const struct yudi_pen_snapshot *s) {
    if (!pen || !c || !s || !c->name || c->bustype != BUS_SPI ||
        (strcmp(c->name,"NVTCapacitivePenM80p") && strcmp(c->name,"NVTCapacitivePenP81c")) ||
        (pen->phase != YUDI_PEN_OFF && pen->phase != YUDI_PEN_NEED_STATE) ||
        !c->tool_id || !c->device_id || c->width < 2 || c->height < 2 ||
        c->width > 65535 || c->height > 65535 || c->rotation > 270 || c->rotation % 90 ||
        s->x.minimum >= s->x.maximum || s->y.minimum >= s->y.maximum ||
        s->pressure.minimum >= s->pressure.maximum || s->distance.minimum >= s->distance.maximum ||
        s->tilt_x.minimum < -90 || s->tilt_x.maximum > 90 ||
        s->tilt_y.minimum < -90 || s->tilt_y.maximum > 90 ||
        s->tilt_x.minimum >= 0 || s->tilt_x.maximum <= 0 ||
        s->tilt_y.minimum >= 0 || s->tilt_y.maximum <= 0 ||
        (s->buttons & ~(TABLET_BUTTON_PRIMARY | TABLET_BUTTON_SECONDARY)))
        return YUDI_PEN_INVALID;
    *pen = (struct yudi_pen){.config=*c, .pending=*s, .phase=YUDI_PEN_READY,
                             .dirty=s->proximity, .wait_for_lift=s->tip};
    pen->config.name=NULL;
    return 0;
}

static inline float yudi_pen_bounded(struct input_absinfo a) {
    return (float)(a.value < a.minimum ? a.minimum : a.value > a.maximum ? a.maximum : a.value);
}

static inline float yudi_pen_unit(struct input_absinfo a) {
    if (a.value <= a.minimum) return 0;
    if (a.value >= a.maximum) return 1;
    return (float)(((double)a.value - a.minimum) / ((double)a.maximum - a.minimum));
}

// Same four packed 20-byte records as Anland's Android consumer. The receiver
// publishes only on FRAME. No evdev fd, pointer or trailing bytes cross the ABI.
static inline int yudi_pen_publish(struct yudi_pen *pen, uint32_t flags, uint32_t ms,
                                   struct InputEvent out[YUDI_PEN_RECORDS]) {
    const struct yudi_pen_config *c=&pen->config;
    const struct yudi_pen_snapshot *s=&pen->pending;
    bool near=(flags & TABLET_FLAG_PROXIMITY) != 0;
    float tx=0,ty=0;
    if (near) {
        float u=yudi_pen_unit(s->x), v=yudi_pen_unit(s->y), x, y;
        float a=yudi_pen_bounded(s->tilt_x), b=yudi_pen_bounded(s->tilt_y);
        // Tilt is a signed vector, without the position's translation.
        switch (c->rotation) {
        case 90:  x=1-v; y=u;   tx=-b; ty=a;  break;
        case 180: x=1-u; y=1-v; tx=-a; ty=-b; break;
        case 270: x=v;   y=1-u; tx=b;  ty=-a; break;
        default:  x=u;   y=v;   tx=a;  ty=b;  break;
        }
        pen->last_x=x*(float)(c->width-1);
        pen->last_y=y*(float)(c->height-1);
    }
    out[0]=(struct InputEvent){.type=INPUT_TYPE_TABLET_TOOL,
        .tablet_tool={c->tool_id, TABLET_TOOL_PEN,
                      TABLET_CAP_PRESSURE | TABLET_CAP_TILT | TABLET_CAP_DISTANCE, c->device_id}};
    out[1]=(struct InputEvent){.type=INPUT_TYPE_TABLET_POSITION,
        .tablet_position={c->tool_id, pen->last_x, pen->last_y,
                          (flags & TABLET_FLAG_TIP_DOWN) ? yudi_pen_unit(s->pressure) : 0}};
    out[2]=(struct InputEvent){.type=INPUT_TYPE_TABLET_TILT,
        .tablet_tilt={c->tool_id, tx, ty, near ? yudi_pen_unit(s->distance) : 0}};
    out[3]=(struct InputEvent){.type=INPUT_TYPE_TABLET_FRAME,
        .tablet_frame={c->tool_id, flags, near ? s->buttons : 0, ms}};
    pen->visible=near;
    return YUDI_PEN_RECORDS;
}

// Call before a mode change, disconnect or tool replacement. One cancellation
// per visible tool. A staged but uncommitted sample must never become ink.
static inline int yudi_pen_disconnect(struct yudi_pen *pen, uint32_t ms,
                                      struct InputEvent out[YUDI_PEN_RECORDS]) {
    if (!pen || !out) return YUDI_PEN_INVALID;
    int n=pen->visible ? yudi_pen_publish(pen,TABLET_FLAG_CANCELED,ms,out) : 0;
    *pen=(struct yudi_pen){0};
    return n;
}

// Returns 0 (nothing), 4 (one complete sample), or a negative status.
// On YUDI_PEN_RESYNC refresh the kernel snapshot and call init again. Ignore
// events through the first SYN_REPORT after SYN_DROPPED, as required by evdev.
static inline int yudi_pen_feed(struct yudi_pen *pen, const struct input_event *e,
                                struct InputEvent out[YUDI_PEN_RECORDS]) {
    if (!pen || !e || !out || pen->phase==YUDI_PEN_OFF) return YUDI_PEN_INVALID;
    bool report=e->type==EV_SYN && e->code==SYN_REPORT;
    if (pen->phase==YUDI_PEN_NEED_STATE) return YUDI_PEN_RESYNC;
    if (pen->phase==YUDI_PEN_DRAIN) {
        if (!report) return 0;
        pen->phase=YUDI_PEN_NEED_STATE;
        return YUDI_PEN_RESYNC;
    }
    struct yudi_pen_snapshot *s=&pen->pending;
    if (e->type==EV_ABS) {
        switch (e->code) {
        case ABS_X: s->x.value=e->value; break;
        case ABS_Y: s->y.value=e->value; break;
        case ABS_PRESSURE: s->pressure.value=e->value; break;
        case ABS_TILT_X: s->tilt_x.value=e->value; break;
        case ABS_TILT_Y: s->tilt_y.value=e->value; break;
        case ABS_DISTANCE: s->distance.value=e->value; break;
        default: return 0;
        }
    } else if (e->type==EV_KEY) {
        if (e->value!=0 && e->value!=1) return 0;
        switch (e->code) {
        case BTN_TOOL_PEN: s->proximity=e->value; break;
        case BTN_TOUCH: s->tip=e->value; break;
        case BTN_STYLUS:
        case BTN_STYLUS2: {
            uint32_t bit=e->code==BTN_STYLUS ? TABLET_BUTTON_PRIMARY : TABLET_BUTTON_SECONDARY;
            s->buttons=e->value ? s->buttons | bit : s->buttons & ~bit;
            break;
        }
        default: return 0;
        }
    } else if (e->type==EV_SYN) {
        uint32_t ms=(uint32_t)e->input_event_sec*1000u + (uint32_t)e->input_event_usec/1000u;
        if (e->code==SYN_DROPPED) {
            pen->phase=YUDI_PEN_DRAIN;
            return pen->visible ? yudi_pen_publish(pen,TABLET_FLAG_CANCELED,ms,out) : 0;
        }
        if (!report || !pen->dirty) return 0;
        pen->dirty=false;
        if (!s->proximity) {
            s->tip=false;
            s->buttons=0;
            s->pressure.value=s->pressure.minimum;
            pen->wait_for_lift=false;
            return pen->visible ? yudi_pen_publish(pen,0,ms,out) : 0;
        }
        if (pen->wait_for_lift && s->tip) return 0;
        pen->wait_for_lift=false;
        uint32_t flags=TABLET_FLAG_PROXIMITY | (s->tip ? TABLET_FLAG_TIP_DOWN : 0);
        return yudi_pen_publish(pen,flags,ms,out);
    } else return 0;
    pen->dirty=true;
    return 0;
}
#endif
