// SPDX-License-Identifier: GPL-3.0-or-later
// Touchpad of the keyboard cover, and Bluetooth or USB mice, for the REC
// display. Fingers become pointer motion, clicks and pixel scrolling on the
// DATA stream that native.c already owns. Distances are in millimetres, taken
// from the resolution the kernel reports, so other touchpads feel the same.
#pragma once
#include "protocol.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <math.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include "YudiPad.h"

// Carried in pointer_axis.discrete. The value is then in the guest's unit of
// one third of a pixel, positive for content that moves up or left.
enum { YT_SCROLL_BEGIN = 0x59540001, YT_SCROLL_MOVE, YT_SCROLL_END };
enum { YT_SLOTS = 10, YT_LEFT = 1, YT_RIGHT = 3, YT_MIDDLE = 2 };
enum yt_mode { YT_REST, YT_POINT, YT_SCROLL, YT_SPENT };
enum yt_kind { YT_NONE, YT_PAD, YT_MOUSE };

struct yt_contact { bool down, palm, seen; float x, y, px, py, travel; };
struct yt_pointer { float x, y; int width, height; }; // shared cursor
struct yt_pad {
    struct yt_pointer *at;
    struct yt_contact finger[YT_SLOTS];
    float mm_x, mm_y;            // counts per millimetre
    int slot;
    bool dropped, pressed;       // evdev state
    enum yt_mode mode;
    int fingers, most;           // now, and in this gesture
    int64_t began, moved, tapped, quiet; // microseconds
    float ax, ay;                // travel since the finger count last grew
    int button;                  // held in the guest
    bool dragging, clicked, ignored, scrolling;
    bool thumb;                  // a resting finger beside the one that points
    bool lock_x, lock_y;
    float vx, vy, rest_x, rest_y;
    int64_t coasting;            // last inertia step, 0 when still
    int swipe;                   // key to send with Control, consumed by the caller
    bool raw;                    // macOS knows the gestures: it gets the fingers
    int input;                   // its input channel
    float min_x, min_y, span_x, span_y;
};

// Motion may be dropped while the guest is not reading. A button never may.
static inline int yt_send(int data, const struct InputEvent *e, bool required)
{
    const struct data_msg h = {DATA_MSG_INPUT_EVENT, sizeof *e};
    uint8_t packet[sizeof h + sizeof *e];
    ssize_t n;
    if (data < 0) return 0;
    memcpy(packet, &h, sizeof h);
    memcpy(packet + sizeof h, e, sizeof *e);
    do n = send(data, packet, sizeof packet, MSG_DONTWAIT | MSG_NOSIGNAL);
    while (n < 0 && errno == EINTR);
    if (n == (ssize_t)sizeof packet) return 0;
    return !required && n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) ? 0 : -1;
}

static inline int yt_button(int data, int button, bool pressed)
{
    struct InputEvent e;
    memset(&e, 0, sizeof e);
    e.type = INPUT_TYPE_POINTER_BUTTON;
    e.pointer_button.button = (uint32_t)button;
    e.pointer_button.pressed = pressed;
    return yt_send(data, &e, true);
}

static inline int yt_click(int data, int button)
{
    return yt_button(data, button, true) || yt_button(data, button, false) ? -1 : 0;
}

static inline int yt_move(struct yt_pointer *p, int data, float dx, float dy)
{
    struct InputEvent e;
    if (dx == 0 && dy == 0) return 0;
    p->x = fminf(fmaxf(p->x + dx, 0), (float)(p->width - 1));
    p->y = fminf(fmaxf(p->y + dy, 0), (float)(p->height - 1));
    memset(&e, 0, sizeof e);
    e.type = INPUT_TYPE_POINTER_MOTION;
    e.pointer_motion.x = p->x;
    e.pointer_motion.y = p->y;
    e.pointer_motion.dx = dx;
    e.pointer_motion.dy = dy;
    return yt_send(data, &e, false);
}

static inline int yt_axis(int data, uint32_t axis, float value, int phase)
{
    struct InputEvent e;
    memset(&e, 0, sizeof e);
    e.type = INPUT_TYPE_POINTER_AXIS;
    e.pointer_axis.axis = axis;
    e.pointer_axis.value = value;
    e.pointer_axis.discrete = phase;
    return yt_send(data, &e, phase == YT_SCROLL_END);
}

// dx, dy: finger travel in mm at the given speed in mm/s.
static inline int yt_scroll(struct yt_pad *p, int data, float dx, float dy, float speed)
{
    // The panel has 9.5 pixels per mm and macOS draws at half of that. Slow
    // fingers move the content a little faster than themselves, flicks more.
    const float gain = 14.3f * (1.2f + fminf(speed / 110, 2.6f));
    if (p->lock_y) dx = 0;
    if (p->lock_x) dy = 0;
    p->rest_x -= dx * gain;
    p->rest_y -= dy * gain;
    const float x = truncf(p->rest_x), y = truncf(p->rest_y);
    if (x == 0 && y == 0) return 0;
    p->rest_x -= x;
    p->rest_y -= y;
    const int phase = p->scrolling ? YT_SCROLL_MOVE : YT_SCROLL_BEGIN;
    p->scrolling = true;
    if (y != 0 && yt_axis(data, 0, y, phase)) return -1;
    if (x != 0 && yt_axis(data, 1, x, y != 0 ? YT_SCROLL_MOVE : phase)) return -1;
    return 0;
}

static inline int yt_scroll_stop(struct yt_pad *p, int data)
{
    p->coasting = 0;
    p->rest_x = p->rest_y = p->vx = p->vy = 0;
    if (!p->scrolling) return 0;
    p->scrolling = false;
    return yt_axis(data, 0, 0, YT_SCROLL_END);
}

static inline int yt_release(struct yt_pad *p, int data)
{
    const int button = p->button;
    p->button = 0;
    p->dragging = false;
    return button ? yt_button(data, button, false) : 0;
}

// Forget everything after lost events, sleep or unplugging.
static inline int yt_reset(struct yt_pad *p, int data)
{
    memset(p->finger, 0, sizeof p->finger);
    p->mode = YT_REST;
    p->fingers = p->most = 0;
    p->pressed = p->clicked = p->ignored = false;
    p->swipe = 0;
    p->tapped = 0;
    return yt_scroll_stop(p, data) | yt_release(p, data);
}

static inline int yt_frame(struct yt_pad *p, int data, int64_t now)
{
    int n = 0, moved = 0;
    float dx = 0, dy = 0, far = 0, fx = 0, fy = 0, least = 1e9f, most = 0;
    for (int i = 0; i < YT_SLOTS; ++i) {
        struct yt_contact *c = &p->finger[i];
        if (!c->down || c->palm) { c->seen = false; continue; }
        ++n;
        if (c->seen) {
            const float x = (c->x - c->px) / p->mm_x, y = (c->y - c->py) / p->mm_y, d = hypotf(x, y);
            dx += x; dy += y; ++moved;
            c->travel += d;
            least = fminf(least, c->travel);
            most = fmaxf(most, c->travel);
            if (d > far) { far = d; fx = x; fy = y; }
        }
        c->px = c->x; c->py = c->y; c->seen = true;
    }
    if (moved) { dx /= moved; dy /= moved; }
    // Holding the pad down with one finger and steering with another.
    if ((p->button || p->thumb) && n > 1) { dx = fx; dy = fy; }

    if (n && !p->fingers) {
        if (yt_scroll_stop(p, data)) return -1;
        p->mode = YT_REST;
        p->most = 0;
        p->began = p->moved = now;
        p->clicked = p->lock_x = p->lock_y = p->thumb = false;
        p->ignored = now < p->quiet; // a palm while typing
    }
    if (n > p->most) {
        p->most = n;
        p->ax = p->ay = 0;
        p->thumb = false;
        least = most = 0;
        for (int i = 0; i < YT_SLOTS; ++i) p->finger[i].travel = 0;
        // A second finger may land after the first began to move.
        if (p->mode == YT_POINT && n > 1 && !p->button) p->mode = YT_REST;
    }
    const float seconds = fminf(fmaxf((float)(now - p->moved) / 1e6f, 0.004f), 0.05f);
    const float step = hypotf(dx, dy), speed = step / seconds;

    if (p->pressed && !p->button) {
        p->button = n > 1 ? YT_RIGHT : YT_LEFT;
        p->clicked = true;
        if (yt_scroll_stop(p, data) || yt_button(data, p->button, true)) return -1;
    } else if (!p->pressed && p->button && !p->dragging) {
        if (yt_release(p, data)) return -1;
        p->mode = n == 1 ? YT_POINT : YT_SPENT;
    }

    p->ax += dx;
    p->ay += dy;
    const float travel = hypotf(p->ax, p->ay);
    if (p->mode == YT_REST && !p->button && !p->ignored) {
        if (p->most == 1 && travel > 0.35f) {
            p->mode = YT_POINT;
            // Tap, then touch again and move: drag.
            if (p->tapped && p->began - p->tapped < 250000) {
                p->dragging = true;
                p->button = YT_LEFT;
                if (yt_button(data, YT_LEFT, true)) return -1;
            }
        } else if (p->most == 2 && n == 2 && most > 1.5f && least < 0.2f * most) {
            p->mode = YT_POINT;
            p->thumb = true;
        } else if (p->most == 2 && n == 2 && least > 0.4f && travel > 0.6f) {
            p->mode = YT_SCROLL;
            p->lock_y = fabsf(p->ay) > 2.2f * fabsf(p->ax);
            p->lock_x = fabsf(p->ax) > 2.2f * fabsf(p->ay);
        } else if (p->most == 3 && travel > 9) {
            p->mode = YT_SPENT;
            // Mission Control, App Expose, and the space the fingers push to.
            p->swipe = fabsf(p->ay) > fabsf(p->ax) ? (p->ay < 0 ? KEY_UP : KEY_DOWN) : (p->ax < 0 ? KEY_RIGHT : KEY_LEFT);
        }
    }
    if (step > 0) {
        if (p->button || (p->mode == YT_POINT && (n == 1 || p->thumb))) {
            const float gain = 9.5f * (1.1f + fminf(speed / 90, 3.2f));
            if (yt_move(p->at, data, dx * gain, dy * gain)) return -1;
        } else if (p->mode == YT_SCROLL && n > 1) {
            const float keep = expf(-seconds / 0.03f);
            p->vx = p->vx * keep + dx / seconds * (1 - keep);
            p->vy = p->vy * keep + dy / seconds * (1 - keep);
            if (yt_scroll(p, data, dx, dy, speed)) return -1;
        }
        p->moved = now;
    }

    if (!n && p->fingers) {
        const bool tap = p->mode == YT_REST && !p->clicked && !p->ignored && now - p->began < 230000;
        if (p->dragging && yt_release(p, data)) return -1;
        p->tapped = 0;
        if (tap && p->most < 3) {
            if (yt_click(data, p->most == 1 ? YT_LEFT : YT_RIGHT)) return -1;
            if (p->most == 1) p->tapped = now;
        }
        if (p->scrolling) {
            if (now - p->moved < 60000 && hypotf(p->lock_y ? 0 : p->vx, p->lock_x ? 0 : p->vy) > 25) p->coasting = now;
            else if (yt_scroll_stop(p, data)) return -1;
        }
        p->mode = YT_REST;
    }
    p->fingers = n;
    return 0;
}

// Inertia after the fingers have left. Call at least every 10 ms while
// yt_wait() asks for it.
static inline int yt_tick(struct yt_pad *p, int data, int64_t now)
{
    if (!p->coasting || now - p->coasting < 6000) return 0;
    const float seconds = fminf((float)(now - p->coasting) / 1e6f, 0.05f), keep = expf(-seconds / 0.325f);
    const float dx = p->vx * seconds, dy = p->vy * seconds;
    p->coasting = now;
    p->vx *= keep;
    p->vy *= keep;
    const float speed = hypotf(p->lock_y ? 0 : p->vx, p->lock_x ? 0 : p->vy);
    if (speed < 5) return yt_scroll_stop(p, data);
    return yt_scroll(p, data, dx, dy, speed);
}

static inline int64_t yt_now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

struct yt_record { uint16_t type, code; int32_t value; };

// One write for a frame, so that no other writer of the channel comes between.
static inline void yt_raw(const struct yt_pad *p, int64_t now, bool lift)
{
    struct yt_record r[YUDI_PAD_FINGERS + 1];
    int n = 0;
    for (int i = 0; i < YT_SLOTS && n < YUDI_PAD_FINGERS && !lift; ++i) {
        const struct yt_contact *c = &p->finger[i];
        if (!c->down || c->palm) continue;
        const float x = fminf(fmaxf((c->x - p->min_x) / p->span_x, 0), 1), y = fminf(fmaxf((c->y - p->min_y) / p->span_y, 0), 1);
        // The glass counts down from its upper edge, Apple's up from the lower.
        const uint32_t at = (uint32_t)lrintf(x * YUDI_PAD_X) | (uint32_t)lrintf((1 - y) * YUDI_PAD_Y) << 16;
        r[n++] = (struct yt_record){YUDI_PAD_TYPE, (uint16_t)i, (int32_t)at};
    }
    r[n++] = (struct yt_record){YUDI_PAD_TYPE, (uint16_t)(YUDI_PAD_END | (p->pressed && !lift)), (int32_t)(now / 1000)};
    if (write(p->input, r, (size_t)n * sizeof *r) < 0) { } // the guest is gone, and this program soon
}

// The channel of the module that runs macOS. The file or YUDI_TRACKPAD_CLASSIC
// keeps the gestures of this program.
#define YT_CLASSIC "/data/adb/yudi-trackpad-classic"
static inline int yt_channel(void)
{
    char path[256] = "";
    const char *given = getenv("YUDI_INPUT_IN"), *classic = getenv("YUDI_TRACKPAD_CLASSIC");
    if ((classic && *classic == '1') || !access(YT_CLASSIC, F_OK)) return -1;
    if (given) snprintf(path, sizeof path, "%s", given);
    else {
        const int fd = open("/sys/module/xnu/parameters/input_in", O_RDONLY | O_CLOEXEC);
        const ssize_t n = fd < 0 ? 0 : read(fd, path, sizeof path - 1);
        if (fd >= 0) close(fd);
        path[n > 0 ? n : 0] = 0;
        path[strcspn(path, "\n")] = 0;
    }
    return path[0] == '/' ? open(path, O_WRONLY | O_APPEND | O_CLOEXEC | O_NOFOLLOW) : -1;
}

static inline int yt_feed(struct yt_pad *p, int data, const struct input_event *e)
{
    const int64_t now = (int64_t)e->input_event_sec * 1000000 + e->input_event_usec;
    if (e->type == EV_SYN && e->code == SYN_DROPPED) {
        p->dropped = true;
        if (p->raw) { yt_raw(p, now, true); return 0; }
        return yt_reset(p, data);
    }
    if (e->type == EV_SYN && e->code == SYN_REPORT) {
        // Fingers that were down before the gap only count once they return.
        if (p->dropped) { p->dropped = false; return 0; }
        if (p->raw) { yt_raw(p, now, false); return 0; }
        return yt_frame(p, data, now);
    }
    if (p->dropped) return 0;
    if (e->type == EV_KEY && e->code == BTN_LEFT) p->pressed = e->value != 0;
    if (e->type != EV_ABS) return 0;
    if (e->code == ABS_MT_SLOT) { p->slot = e->value; return 0; }
    if (p->slot < 0 || p->slot >= YT_SLOTS) return 0;
    struct yt_contact *c = &p->finger[p->slot];
    switch (e->code) {
    case ABS_MT_TRACKING_ID:
        *c = (struct yt_contact){.down = e->value >= 0, .x = c->x, .y = c->y};
        break;
    case ABS_MT_TOOL_TYPE: c->palm = e->value == MT_TOOL_PALM; break;
    case ABS_MT_POSITION_X: c->x = (float)e->value; break;
    case ABS_MT_POSITION_Y: c->y = (float)e->value; break;
    }
    return 0;
}

struct yt_mouse { struct yt_pointer *at; int dx, dy, wheel, pan; int64_t last; unsigned held; bool dropped; };

static inline int yt_mouse_release(struct yt_mouse *m, int data)
{
    int r = 0;
    for (int b = 1; b <= 3; ++b) if (m->held >> b & 1) r |= yt_button(data, b, false);
    m->held = 0;
    m->dx = m->dy = m->wheel = m->pan = 0;
    return r;
}

static inline int yt_mouse_feed(struct yt_mouse *m, int data, const struct input_event *e)
{
    if (e->type == EV_SYN && e->code == SYN_DROPPED) { m->dropped = true; return yt_mouse_release(m, data); }
    if (e->type == EV_SYN && e->code == SYN_REPORT) {
        const int64_t now = (int64_t)e->input_event_sec * 1000000 + e->input_event_usec;
        const float seconds = fminf(fmaxf((float)(now - m->last) / 1e6f, 0.001f), 0.05f);
        const float speed = hypotf((float)m->dx, (float)m->dy) / seconds, gain = 1.2f + fminf(speed / 900, 2.4f);
        const struct yt_mouse f = *m;
        m->last = now;
        m->dx = m->dy = m->wheel = m->pan = 0;
        if (m->dropped) { m->dropped = false; return 0; }
        if (yt_move(m->at, data, (float)f.dx * gain, (float)f.dy * gain)) return -1;
        // Ten units per notch, as the bridge expects from any mouse.
        if (f.wheel && yt_axis(data, 0, (float)f.wheel * 10, f.wheel)) return -1;
        if (f.pan && yt_axis(data, 1, (float)f.pan * 10, f.pan)) return -1;
        return 0;
    }
    if (m->dropped) return 0;
    if (e->type == EV_REL) {
        if (e->code == REL_X) m->dx += e->value;
        else if (e->code == REL_Y) m->dy += e->value;
        else if (e->code == REL_WHEEL) m->wheel += e->value;
        else if (e->code == REL_HWHEEL) m->pan += e->value;
    } else if (e->type == EV_KEY && (e->value == 0 || e->value == 1)) {
        const int b = e->code == BTN_LEFT ? YT_LEFT : e->code == BTN_RIGHT ? YT_RIGHT : e->code == BTN_MIDDLE ? YT_MIDDLE : 0;
        if (!b || (m->held >> b & 1) == (unsigned)e->value) return 0;
        m->held ^= 1u << b;
        return yt_button(data, b, e->value);
    }
    return 0;
}

enum { YT_PAD_FD, YT_MOUSE_FD, YT_POLL_COUNT };
struct yt_reader {
    const char *dir;
    char node[YT_POLL_COUNT][32];
    struct yt_pointer at;
    struct yt_pad pad;
    struct yt_mouse mouse;
};

static inline bool yt_has(const uint8_t *bits, int n) { return bits[n / 8] >> n % 8 & 1; }

// Virtual nodes are REC's own, except for the vendor's keyboard cover. Its
// legacy mouse repeats the touchpad and stays closed.
static inline enum yt_kind yt_classify(int fd)
{
    struct input_id id;
    uint8_t prop[INPUT_PROP_MAX / 8 + 1] = {0}, rel[REL_MAX / 8 + 1] = {0}, key[KEY_MAX / 8 + 1] = {0};
    struct input_absinfo x, y, slot;
    if (ioctl(fd, EVIOCGID, &id) < 0) return YT_NONE;
    const bool cover = id.bustype == BUS_VIRTUAL && id.vendor == 0x15d9 && id.product == 0x00a1;
    if (id.bustype == BUS_VIRTUAL && !cover) return YT_NONE;
    ioctl(fd, EVIOCGPROP(sizeof prop), prop);
    if (yt_has(prop, INPUT_PROP_DIRECT)) return YT_NONE;
    if (yt_has(prop, INPUT_PROP_POINTER) && !ioctl(fd, EVIOCGABS(ABS_MT_SLOT), &slot) && slot.maximum > 0 &&
        !ioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), &x) && x.maximum > x.minimum &&
        !ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &y) && y.maximum > y.minimum) return YT_PAD;
    ioctl(fd, EVIOCGBIT(EV_REL, sizeof rel), rel);
    ioctl(fd, EVIOCGBIT(EV_KEY, sizeof key), key);
    return yt_has(rel, REL_X) && yt_has(rel, REL_Y) && yt_has(key, BTN_LEFT) ? YT_MOUSE : YT_NONE;
}

static inline float yt_density(const struct input_absinfo *a, float width)
{
    const float per = (float)a->resolution;
    // Believe the kernel within reason, otherwise assume a common size.
    return per >= 5 && per <= 200 ? per : (float)(a->maximum - a->minimum) / width;
}

static inline int yt_close(struct yt_reader *r, struct pollfd *pf, int which, int data)
{
    if (pf[which].fd < 0) return 0;
    close(pf[which].fd);
    pf[which] = (struct pollfd){-1, POLLIN, 0};
    r->node[which][0] = 0;
    if (which == YT_PAD_FD && r->pad.raw) {
        yt_raw(&r->pad, yt_now(), true);
        close(r->pad.input);
        r->pad.raw = false;
    }
    return which == YT_PAD_FD ? yt_reset(&r->pad, data) : yt_mouse_release(&r->mouse, data);
}

static inline void yt_open(struct yt_reader *r, struct pollfd *pf, enum yt_kind kind, int fd, const char *name)
{
    const int which = kind == YT_PAD ? YT_PAD_FD : YT_MOUSE_FD;
    int clock = CLOCK_MONOTONIC;
    ioctl(fd, EVIOCSCLOCKID, &clock);
    if (kind == YT_PAD) {
        struct input_absinfo x, y, slot;
        ioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), &x);
        ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &y);
        ioctl(fd, EVIOCGABS(ABS_MT_SLOT), &slot);
        const int64_t quiet = r->pad.quiet;
        r->pad = (struct yt_pad){.at = &r->at, .mm_x = yt_density(&x, 105), .mm_y = yt_density(&y, 65),
                                 .slot = slot.value, .quiet = quiet};
        r->pad.min_x = (float)x.minimum; r->pad.span_x = (float)(x.maximum - x.minimum);
        r->pad.min_y = (float)y.minimum; r->pad.span_y = (float)(y.maximum - y.minimum);
        r->pad.input = yt_channel();
        const struct yt_record hello = {YUDI_PAD_TYPE, YUDI_PAD_HELLO, YUDI_PAD_X | YUDI_PAD_Y << 16};
        r->pad.raw = r->pad.input >= 0 && write(r->pad.input, &hello, sizeof hello) == (ssize_t)sizeof hello;
        printf("YUDI_TRACKPAD_%s\n", r->pad.raw ? "NATIVE" : "CLASSIC");
        printf("YUDI_TRACKPAD_READY %s %.1f x %.1f mm\n", name, (float)(x.maximum - x.minimum) / r->pad.mm_x,
               (float)(y.maximum - y.minimum) / r->pad.mm_y);
    } else {
        r->mouse = (struct yt_mouse){.at = &r->at};
        printf("YUDI_MOUSE_READY %s\n", name);
    }
    memcpy(r->node[which], name, strlen(name) + 1); // yt_scan() checked the length
    pf[which] = (struct pollfd){fd, POLLIN, 0};
}

static inline int yt_scan(struct yt_reader *r, struct pollfd *pf)
{
    DIR *dir = opendir(r->dir);
    struct dirent *e;
    if (!dir) return 0;
    while ((e = readdir(dir)) && (pf[YT_PAD_FD].fd < 0 || pf[YT_MOUSE_FD].fd < 0)) {
        if (strncmp(e->d_name, "event", 5) || strlen(e->d_name) >= sizeof r->node[0] ||
            !strcmp(e->d_name, r->node[YT_PAD_FD]) || !strcmp(e->d_name, r->node[YT_MOUSE_FD])) continue;
        const int fd = openat(dirfd(dir), e->d_name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) continue;
        const enum yt_kind kind = yt_classify(fd);
        if (kind == YT_NONE || pf[kind == YT_PAD ? YT_PAD_FD : YT_MOUSE_FD].fd >= 0) close(fd);
        else yt_open(r, pf, kind, fd, e->d_name);
    }
    closedir(dir);
    return 0;
}

static inline int yt_start(struct yt_reader *r, struct pollfd *pf, const char *dir, int width, int height)
{
    *r = (struct yt_reader){.dir = dir, .at = {(float)width / 2, (float)height / 2, width, height}};
    for (int i = 0; i < YT_POLL_COUNT; ++i) pf[i] = (struct pollfd){-1, POLLIN, 0};
    return yt_scan(r, pf);
}

static inline int yt_wait(const struct yt_reader *r) { return r->pad.coasting ? 8 : 250; }

// changed: something appeared in or left the directory.
static inline int yt_dispatch(struct yt_reader *r, struct pollfd *pf, int data, bool changed)
{
    for (int i = 0; i < YT_POLL_COUNT; ++i) {
        if (pf[i].fd < 0 || !pf[i].revents) continue;
        struct input_event batch[64];
        const ssize_t n = pf[i].revents & POLLIN ? read(pf[i].fd, batch, sizeof batch) : 0;
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (n <= 0 || n % (ssize_t)sizeof batch[0]) {
            if (yt_close(r, pf, i, data)) return -1;
            changed = true;
            continue;
        }
        for (ssize_t k = 0; k < n / (ssize_t)sizeof batch[0]; ++k)
            if (i == YT_PAD_FD ? yt_feed(&r->pad, data, &batch[k]) : yt_mouse_feed(&r->mouse, data, &batch[k])) return -1;
    }
    if (changed) yt_scan(r, pf);
    return yt_tick(&r->pad, data, yt_now());
}

// Typing: a palm that lands now is not a gesture. Modifiers do not count, so
// that Command-click keeps working.
static inline void yt_typing(struct yt_reader *r) { r->pad.quiet = yt_now() + 300000; }
