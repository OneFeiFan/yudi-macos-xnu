// SPDX-License-Identifier: GPL-3.0-or-later
// Optional evdev keyboard path. The caller owns the fds and serializes DATA
// writes with touch. No device discovery loop, key logging or private protocol.
#pragma once
#include "protocol.h"
#include <errno.h>
#include <linux/input.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>

enum yk_capability { YK_KEYS = 1, YK_REL_POINTER = 2, YK_MT = 4 };
struct yk_caps {
    uint16_t bus;
    uint8_t key[KEY_MAX/8+1], prop[INPUT_PROP_MAX/8+1];
    uint8_t abs[ABS_MAX/8+1], rel[REL_MAX/8+1];
};

static inline bool yk_bit(const uint8_t *bits, unsigned code)
{
    return (bits[code/8] & (1u << (code % 8))) != 0;
}

static inline unsigned yk_classify(const struct yk_caps *c)
{
    if (c->bus == BUS_VIRTUAL || yk_bit(c->prop, INPUT_PROP_DIRECT))
        return 0;
    unsigned flags = 0;
    if (yk_bit(c->key, KEY_A) && yk_bit(c->key, KEY_SPACE) && yk_bit(c->key, KEY_ENTER))
        flags |= YK_KEYS;
    // An MT node may also expose legacy REL axes. Never consume both paths.
    if (yk_bit(c->abs, ABS_MT_POSITION_X) || yk_bit(c->abs, ABS_MT_POSITION_Y))
        flags |= YK_MT;
    else if (yk_bit(c->rel, REL_X) && yk_bit(c->rel, REL_Y) && yk_bit(c->key, BTN_LEFT))
        flags |= YK_REL_POINTER;
    return flags;
}

// The two yudi chassis keys live on DIFFERENT nodes. A matching volume bit
// alone is not enough. Never forward the other code even from an approved fd.
static inline int yk_volume_code(const struct yk_caps *c, const char *name)
{
    if (yk_classify(c) || yk_bit(c->prop, INPUT_PROP_DIRECT)) return 0;
    if (c->bus == BUS_HOST && !strcmp(name, "gpio-keys") &&
        yk_bit(c->key, KEY_VOLUMEUP) && !yk_bit(c->key, KEY_VOLUMEDOWN))
        return KEY_VOLUMEUP;
    if (c->bus == 0 && !strcmp(name, "pmic_resin") &&
        yk_bit(c->key, KEY_VOLUMEDOWN) && !yk_bit(c->key, KEY_VOLUMEUP))
        return KEY_VOLUMEDOWN;
    return 0;
}

// Inspect only advertised capabilities. Do not poll held keys on attach.
static inline int yk_probe(int evdev, struct yk_caps *caps)
{
    struct input_id id;
    struct yk_caps c = {0};
    *caps = c;
    if (ioctl(evdev, EVIOCGID, &id) < 0 ||
        ioctl(evdev, EVIOCGPROP(sizeof c.prop), c.prop) < 0 ||
        ioctl(evdev, EVIOCGBIT(EV_KEY, sizeof c.key), c.key) < 0 ||
        ioctl(evdev, EVIOCGBIT(EV_ABS, sizeof c.abs), c.abs) < 0 ||
        ioctl(evdev, EVIOCGBIT(EV_REL, sizeof c.rel), c.rel) < 0)
        return -1;
    c.bus = id.bustype;
    *caps = c;
    return 0;
}

// A generation token is unique per open, never a recycled fd or event number.
// One selected keyboard at a time. A known dock wins over detached input.
enum yk_source { YK_BT, YK_USB, YK_I2C, YK_SOURCES };
struct yk_edge { uint8_t code, down; };
struct yk_keyboard {
    uint64_t token[YK_SOURCES], owner;
    struct yk_edge pending[32];
    unsigned count, regular, held;
    bool down[KEY_F24+1], dropped, broken;
};

static inline bool yk_modifier(unsigned code)
{
    return code == KEY_LEFTCTRL || code == KEY_RIGHTCTRL ||
           code == KEY_LEFTSHIFT || code == KEY_RIGHTSHIFT ||
           code == KEY_LEFTALT || code == KEY_RIGHTALT ||
           code == KEY_LEFTMETA || code == KEY_RIGHTMETA;
}

// A subset of XnuInput::linuxToHid. Never pass power, system request, volume,
// touchpad button or unmapped vendor codes through the key path.
static inline bool yk_supported(unsigned code)
{
    return (code >= KEY_ESC && code <= KEY_KPDOT) ||
           (code >= KEY_102ND && code <= KEY_F12) ||
           (code >= KEY_KPENTER && code <= KEY_DELETE &&
            code != KEY_SYSRQ && code != KEY_LINEFEED) ||
           code == KEY_KPEQUAL || code == KEY_PAUSE || code == KEY_KPCOMMA ||
           (code >= KEY_LEFTMETA && code <= KEY_COMPOSE) ||
           (code >= KEY_F13 && code <= KEY_F24);
}

static inline int yk_emit(struct yk_keyboard *k, int data, unsigned code, bool down)
{
    if (!yk_supported(code) || k->down[code] == down)
        return 0;
    // The guest accepts eight modifiers plus six ordinary usages.
    bool regular = !yk_modifier(code);
    if (down && regular && k->regular >= 6)
        return 0;

    const struct data_msg hdr = {DATA_MSG_INPUT_EVENT, sizeof(struct InputEvent)};
    struct InputEvent event;
    memset(&event, 0, sizeof event);
    event.type = INPUT_TYPE_KEY;
    event.key.action = down ? INPUT_ACTION_DOWN : INPUT_ACTION_UP;
    event.key.keycode = (int32_t)code;
    uint8_t packet[sizeof hdr + sizeof event];
    memcpy(packet, &hdr, sizeof hdr);
    memcpy(packet + sizeof hdr, &event, sizeof event);
    ssize_t n;
    do {
        n = send(data, packet, sizeof packet, MSG_DONTWAIT | MSG_NOSIGNAL);
    } while (n < 0 && errno == EINTR);
    if (n != (ssize_t)sizeof packet) {
        // A partial stream frame must not be followed by another message.
        if (n >= 0) errno = EIO;
        k->broken = true;
        return -1;
    }
    k->down[code] = down;
    k->held = down ? k->held + 1 : k->held - 1;
    if (regular)
        k->regular = down ? k->regular + 1 : k->regular - 1;
    return 0;
}

// Release ordinary keys first. Never emit a buffered but uncommitted press.
static inline int yk_release(struct yk_keyboard *k, int data)
{
    if (k->broken) return -1;
    k->count = 0;
    for (int modifiers = 0; modifiers <= 1; ++modifiers)
        for (unsigned code = 0; code <= KEY_F24; ++code)
            if (k->down[code] && yk_modifier(code) == modifiers && yk_emit(k, data, code, false))
                return -1;
    return 0;
}

static inline int yk_reselect(struct yk_keyboard *k, int data)
{
    uint64_t next = 0;
    for (int i = 0; i < YK_SOURCES; ++i)
        if (k->token[i]) next = k->token[i];
    if (next == k->owner) return 0;
    if (yk_release(k, data)) return -1;
    k->owner = next;
    k->dropped = false;
    return 0;
}

static inline enum yk_source yk_source_for(const struct yk_caps *caps)
{
    if (!(yk_classify(caps) & YK_KEYS)) return YK_SOURCES;
    switch (caps->bus) {
    case BUS_BLUETOOTH: return YK_BT;
    case BUS_USB: return YK_USB;
    case BUS_I2C: return YK_I2C;
    default: return YK_SOURCES;
    }
}

// 1 accepted, 0 unsupported, -1 transport failure. Unknown transports stay
// off until the actual accessory's bus has been verified.
static inline int yk_attach(struct yk_keyboard *k, int data, uint64_t token,
                            const struct yk_caps *caps)
{
    if (k->broken) return -1;
    enum yk_source source = yk_source_for(caps);
    if (!token || source == YK_SOURCES) return 0;
    for (unsigned i=0; i<YK_SOURCES; ++i)
        if (k->token[i] == token) return i == source;
    k->token[source] = token;
    return yk_reselect(k, data) ? -1 : 1;
}

static inline int yk_detach(struct yk_keyboard *k, int data, uint64_t token)
{
    if (k->broken) return -1;
    for (unsigned i=0; i<YK_SOURCES; ++i)
        if (token && k->token[i] == token) k->token[i] = 0;
    return yk_reselect(k, data);
}

static inline int yk_feed(struct yk_keyboard *k, int data, uint64_t token,
                          const struct input_event *e)
{
    if (k->broken) return -1;
    if (!token || token != k->owner) return 0;
    if (data < 0) { // Before the consumer handshake, do not queue any input.
        k->count = 0;
        return 0;
    }
    if (e->type == EV_SYN && e->code == SYN_REPORT) {
        k->dropped = false;
        for (unsigned i=0; i<k->count; ++i)
            if (yk_emit(k, data, k->pending[i].code, k->pending[i].down)) return -1;
        k->count = 0;
        return 0;
    }
    if (k->dropped) return 0;
    if (e->type == EV_KEY && (e->value == 0 || e->value == 1) && yk_supported(e->code)) {
        if (k->count < sizeof k->pending / sizeof k->pending[0]) {
            k->pending[k->count++] = (struct yk_edge){(uint8_t)e->code, (uint8_t)e->value};
            return 0;
        }
        // Treat a truncated frame like an overrun rather than replay a prefix.
    } else if (e->type != EV_SYN || e->code != SYN_DROPPED) {
        return 0;
    }
    k->dropped = true;
    return yk_release(k, data);
}
