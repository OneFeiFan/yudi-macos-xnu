// SPDX-License-Identifier: MIT
#pragma once

#include <stdint.h>
#include "decision.h"

// Pure input checks shared by the foreground app and replay. None of these
// states can create a request. Only the station can issue a fresh ticket.
enum ui_state {
    UI_REVIEW, UI_CANCEL, UI_NOT_ACTIVE, UI_LOCATION, UI_MISSING_STATION,
    UI_MANY_STATIONS, UI_MISSING_WLAN, UI_POWER, UI_CONNECTED, UI_READY,
    UI_EXPIRED, UI_REPLACED, UI_EMPTY_CACHE, UI_NO_OPEN_AP, UI_CHANGED_AP,
    UI_NOT_SELECTED, UI_DENIED, UI_SUBMITTED
};

static inline unsigned ui_remaining(struct yd_ticket ticket, uint64_t now,
                                    unsigned numerator, unsigned denominator)
{
    if (!yd_live(ticket) || !numerator || !denominator || now<ticket.issued) return 0;
    // mach_continuous_time includes sleep. Avoid rounding down an incomplete
    // second and never use the user-adjustable wall clock as an extension.
    __uint128_t elapsed=(__uint128_t)(now-ticket.issued)*numerator;
    uint64_t second=UINT64_C(1000000000)*denominator;
    if (elapsed>=(__uint128_t)YD_SECONDS*second) return 0;
    return YD_SECONDS-(unsigned)(elapsed/second);
}

static inline enum ui_state ui_ready(int foreground,int location,unsigned services,
                                     unsigned adapters,int power,int associated,
                                     struct yd_ticket ticket,unsigned seconds)
{
    if (!foreground) return UI_NOT_ACTIVE;
    if (!location) return UI_LOCATION;
    if (services!=1) return services ? UI_MANY_STATIONS : UI_MISSING_STATION;
    if (adapters!=1) return UI_MISSING_WLAN;
    if (!power) return UI_POWER;
    if (associated) return UI_CONNECTED;
    if (!yd_live(ticket)) return UI_READY;
    return seconds ? UI_REVIEW : UI_EXPIRED;
}

static inline enum ui_state ui_guard(int foreground,int location,struct yd_ticket bound,
                                     struct yd_ticket observed,unsigned seconds)
{
    if (!foreground) return UI_NOT_ACTIVE;
    if (!location) return UI_LOCATION;
    if (!seconds) return UI_EXPIRED;
    if (!yd_same(bound,observed)) return UI_REPLACED;
    return UI_REVIEW;
}

static inline int ui_same_name(const struct yd_reply *a,const struct yd_reply *b)
{
    return a->length && a->length<=sizeof a->name && a->length==b->length &&
           !__builtin_memcmp(a->name,b->name,a->length);
}

static inline int ui_duplicate(const struct yd_reply *a,const struct yd_reply *b)
{
    return ui_same_name(a,b) && __builtin_memcmp(a->address,b->address,6);
}

static inline enum ui_state ui_final(enum ui_state status,
                                     int same_interface,int exact_cache_entry,
                                     struct yd_ticket bound,const struct yd_reply *choice)
{
    if (status!=UI_REVIEW) return status;
    if (!choice) return UI_NOT_SELECTED;
    if (choice->action!=YD_CONFIRM || !yd_same(bound,choice->ticket)) return UI_REPLACED;
    return same_interface && exact_cache_entry ? UI_REVIEW : UI_CHANGED_AP;
}
