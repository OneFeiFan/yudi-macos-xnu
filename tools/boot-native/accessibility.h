// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "keyboard-hotplug.h"

// The only action is macOS Accessibility Shortcuts. No text, focus detection,
// saved keys, timers, extra input devices or keyboard overlays.
struct ya11y {
    int64_t earliest, last;
    unsigned taps;
    bool clocked, pressed, ready, report;
    struct yk_hotplug sleep;
};

static inline void ya11y_cancel(struct ya11y *a)
{
    a->taps=0;
    a->pressed=a->ready=a->report=false;
    a->sleep.sampled=false;
}

// Only the chassis GPIO volume-up fd is switched to BOOTTIME. The normal
// two-button exit remains independent of timing, even if this ioctl fails.
static inline void ya11y_open(struct ya11y *a, int fd)
{
    int clock=CLOCK_BOOTTIME;
    a->clocked=!ioctl(fd,EVIOCSCLOCKID,&clock);
    puts(a->clocked ? "YUDI_REC_ACCESSIBILITY=1" : "YUDI_REC_ACCESSIBILITY=0");
}

static inline int64_t ya11y_now(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_BOOTTIME,&ts)) return -1;
    return (int64_t)ts.tv_sec*1000000 + ts.tv_nsec/1000;
}

// Three unambiguous taps. Wait for SYN_REPORT and all other descriptors
// before committing. Do not infer an edge from a repeat or a dropped frame.
static inline void ya11y_note(struct ya11y *a, const struct input_event *e,
                              int volume, bool blocked)
{
    if (!a->clocked || !a->earliest || blocked ||
        (e->type==EV_SYN && e->code==SYN_DROPPED)) {
        ya11y_cancel(a);
        return;
    }
    if (volume!=KEY_VOLUMEUP) {
        if (e->type==EV_KEY && e->code==KEY_VOLUMEDOWN) ya11y_cancel(a);
        return;
    }
    if (e->type==EV_SYN && e->code==SYN_REPORT) {
        if (a->report) a->ready=true;
        a->report=false;
        return;
    }
    if (e->type!=EV_KEY || e->code!=KEY_VOLUMEUP) return;
    const int64_t at=(int64_t)e->input_event_sec*1000000 + e->input_event_usec;
    int64_t now=ya11y_now();
    if (at<a->earliest || now<at || now-at>250000 || a->ready || a->report ||
        (e->value!=0 && e->value!=1) || (bool)e->value==a->pressed ||
        yk_sleep_gap(&a->sleep) || !a->sleep.sampled) {
        ya11y_cancel(a);
        return;
    }
    int64_t dt=at-a->last;
    if (e->value) {
        if (a->taps && (dt<45000 || dt>450000)) a->taps=0;
        a->pressed=true;
    } else {
        if (dt<35000 || dt>350000) {
            ya11y_cancel(a);
            return;
        }
        a->pressed=false;
        if (++a->taps==3) a->report=true;
    }
    a->last=at;
}

static inline int ya11y_flush(struct ya11y *a, const struct yk_keyboard *keys, int fd,
                              bool blocked)
{
    if (!a->pressed && !a->taps) return 0;
    int64_t now=ya11y_now();
    if (blocked || fd<0 || keys->held || keys->count || keys->dropped || keys->broken ||
        now<a->last || now-a->last>450000 || yk_sleep_gap(&a->sleep)) {
        ya11y_cancel(a);
        return 0;
    }
    if (!a->ready) return 0;
    ya11y_cancel(a);
    a->earliest=now+2000000;
    if (now-a->last>250000) return 0;
    const unsigned code[]={KEY_LEFTALT, KEY_LEFTMETA, KEY_F5, KEY_F5, KEY_LEFTMETA, KEY_LEFTALT};
    struct key_packet { struct data_msg hdr; struct InputEvent ev; };
    _Static_assert(sizeof(struct key_packet)==sizeof(struct data_msg)+sizeof(struct InputEvent),
                   "key message wire layout");
    struct key_packet packet[6]={0};
    for (unsigned i=0;i<6;++i) {
        packet[i].hdr=(struct data_msg){DATA_MSG_INPUT_EVENT,sizeof(struct InputEvent)};
        packet[i].ev.type=INPUT_TYPE_KEY;
        packet[i].ev.key.action=i<3 ? INPUT_ACTION_DOWN : INPUT_ACTION_UP;
        packet[i].ev.key.keycode=(int32_t)code[i];
    }
    // One write on the existing stream. Backpressure before the first byte
    // cancels the gesture. A partial frame requires the normal disconnect.
    ssize_t n;
    do n=send(fd,packet,sizeof packet,MSG_DONTWAIT|MSG_NOSIGNAL);
    while (n<0 && errno==EINTR);
    if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) return 0;
    if (n==(ssize_t)sizeof packet) return 0;
    if (n>=0) errno=EIO;
    return -1;
}
