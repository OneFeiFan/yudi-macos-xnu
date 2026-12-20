// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <stdatomic.h>

// First probe uses RGBA8 with 256-byte pitch alignment, no per-frame plane descriptor.
enum { WIDTH=800, HEIGHT=600, PITCH=(WIDTH*4+255)&~255, PLANE=PITCH*HEIGHT };
struct frame { uint64_t token, serial; };
_Static_assert(sizeof(struct frame)==16, "control payload");

enum lifecycle { FREE_SLOT, RENDERING, DISPLAYING };
struct slot {
    struct frame key;
    const void *base;
    _Atomic unsigned state;
};
// Calling thread serializes submit and complete. The final provider release
// can occur on another thread. The entire pool must outlive the providers.
static inline bool submit(struct slot *s,uint64_t serial) {
    unsigned expected=FREE_SLOT;
    if (!serial || serial<=s->key.serial || !s->key.token || !s->base ||
        !atomic_compare_exchange_strong(&s->state,&expected,RENDERING)) return false;
    s->key.serial=serial;
    return true;
}
static inline bool complete(struct slot *s,struct frame f) {
    unsigned expected=RENDERING;
    return f.serial==s->key.serial && f.token==s->key.token &&
        atomic_compare_exchange_strong(&s->state,&expected,DISPLAYING);
}
static inline bool released(struct slot *s) {
    unsigned expected=DISPLAYING;
    return atomic_compare_exchange_strong(&s->state,&expected,FREE_SLOT);
}
