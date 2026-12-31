// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "bridge-pen.h"
#include "bridge-keyboard.h"

// Evdev and the guest sink run on one thread. Retain the existing pen
// assembler and key-release repair semantics, without the DATA socket.
static struct bridge_keyboard keys;
static struct bridge_pen pen;
static double wheel;

static double input_time(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec*1000.0 + t.tv_nsec/1000000.0;
}

static void input_tick(int fd)
{
    bridge_keyboard_flush(&keys,fd);
    if (!keys.pending && bridge_pen_tick(&pen,fd,input_time())<0)
        bridge_keyboard_fault(&keys,pen.failed_write);
}

static int absolute_pos(float pos,int length,float round)
{
    if (!(pos>0)) return 0;
    if (pos>=length-1) return 32767;
    return (int)(pos*32767.0f/(length-1)+round);
}

static void local_input(int fd,const struct InputEvent *event)
{
    if (fd<0 || keys.pending) return;
    if (event->type>=INPUT_TYPE_TABLET_TOOL && event->type<=INPUT_TYPE_TABLET_FRAME) {
        anland_device_input_t sample;
        _Static_assert(sizeof(sample)==sizeof(*event) &&
            offsetof(struct InputEvent,tablet_frame)==offsetof(anland_device_input_t,tablet_frame),"pen ABI");
        memcpy(&sample,event,sizeof sample);
        if (bridge_pen_feed(&pen,fd,&sample,(struct display_viewport){0,0,WIDTH,HEIGHT},input_time())<0)
            bridge_keyboard_fault(&keys,pen.failed_write);
        return;
    }
    struct bridge_key_record rec[5];
    unsigned n=0;
    switch (event->type) {
    case INPUT_TYPE_KEY:
        bridge_keyboard_key(&keys,fd,event->key.keycode,event->key.action==INPUT_ACTION_DOWN);
        return;
    case INPUT_TYPE_TOUCH: {
        rec[n++]=(struct bridge_key_record){EV_ABS,ABS_X,absolute_pos(event->touch.x,WIDTH,0)};
        rec[n++]=(struct bridge_key_record){EV_ABS,ABS_Y,absolute_pos(event->touch.y,HEIGHT,0)};
        int action=event->touch.action;
        if (action==INPUT_ACTION_UP || action==INPUT_ACTION_DOWN) {
            rec[n++]=(struct bridge_key_record){EV_KEY,BTN_TOUCH,action==INPUT_ACTION_DOWN};
            rec[n++]=(struct bridge_key_record){EV_KEY,BTN_LEFT,action==INPUT_ACTION_DOWN};
        }
        break;
    }
    case INPUT_TYPE_POINTER_MOTION:
        rec[n++]=(struct bridge_key_record){EV_ABS,ABS_X,absolute_pos(event->pointer_motion.x,WIDTH,.5f)};
        rec[n++]=(struct bridge_key_record){EV_ABS,ABS_Y,absolute_pos(event->pointer_motion.y,HEIGHT,.5f)};
        break;
    case INPUT_TYPE_POINTER_BUTTON: {
        unsigned b=event->pointer_button.button;
        if (b==1) b=BTN_LEFT;
        else if (b==2) b=BTN_MIDDLE;
        else if (b==3) b=BTN_RIGHT;
        rec[n++]=(struct bridge_key_record){EV_KEY,b,!!event->pointer_button.pressed};
        break;
    }
    case INPUT_TYPE_POINTER_AXIS: {
        if (event->pointer_axis.axis) return;
        wheel+=event->pointer_axis.value/10.0;
        int delta=(int)wheel;
        if (!delta) return;
        wheel-=delta;
        rec[n++]=(struct bridge_key_record){EV_REL,REL_WHEEL,delta};
        break;
    }
    default: return;
    }
    rec[n++]=(struct bridge_key_record){EV_SYN,SYN_REPORT,0};
    bridge_keyboard_append(&keys,fd,rec,n*sizeof(*rec));
}
