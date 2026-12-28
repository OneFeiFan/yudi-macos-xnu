// SPDX-License-Identifier: MIT
// Isolated REC experiment. One exact, previously acknowledged JOIN. No
// address, disconnect-all switch, profile index or command supplied by XNU.
#pragma once
#include "scan-abi.h"
#define YW_DEPART_ABI 0x59574c31u
struct yw_depart {
    struct yw_key join;
    struct yw_station station;
    __UINT32_TYPE__ abi, status;
};
typedef char yw_check_depart[sizeof(struct yw_depart)==48 ? 1 : -1];
static inline int yw_depart_same(const struct yw_depart *a, const struct yw_depart *b)
{
    return a->abi==YW_DEPART_ABI && b->abi==YW_DEPART_ABI &&
           yw_same(a->join,b->join) && yw_same_station(&a->station,&b->station);
}

struct yw_depart_slot {
    struct yw_depart ticket;
    __UINT64_TYPE__ started;
};

static inline void yw_depart_admit(struct yw_depart_slot *s, struct yw_key key,
                                   const struct yw_station *station)
{
    __builtin_memset(s,0,sizeof *s);
    if (!key.serial || key.boot!=station->generation.boot || !yw_station_valid(station)) return;
    s->ticket.join=key;
    s->ticket.station=*station;
    s->ticket.abi=YW_DEPART_ABI;
}

// The first request starts one bounded operation. Polls cannot extend it.
// A queued operation blocks a later JOIN until processed or expired.
static inline int yw_depart_pending(struct yw_depart_slot *s,__UINT64_TYPE__ now,__UINT64_TYPE__ ttl)
{
    if (s->ticket.status==YW_PENDING && now-s->started>=ttl) s->ticket.status=YW_ERROR;
    return s->ticket.status==YW_PENDING;
}
static inline unsigned yw_depart_request(struct yw_depart_slot *s,const struct yw_depart *q,
                                         __UINT64_TYPE__ now,__UINT64_TYPE__ ttl)
{
    if (!yw_depart_same(&s->ticket,q)) return YW_STALE;
    if (!s->ticket.status) {
        s->started=now;
        s->ticket.status=YW_PENDING;
    }
    yw_depart_pending(s,now,ttl);
    return s->ticket.status;
}
static inline int yw_depart_ack(struct yw_depart_slot *s,const struct yw_depart *q,
                                 __UINT64_TYPE__ now,__UINT64_TYPE__ ttl,
                                 const struct yw_station_query *live)
{
    if (!yw_depart_same(&s->ticket,q) || !yw_depart_pending(s,now,ttl) ||
        (q->status!=YW_READY && q->status!=YW_ERROR)) return 0;
    // Supplicant success is insufficient without fresh unassociated R2.
    if (q->status==YW_READY &&
        (live->radio.status!=YW_READY || !yw_same_station(&live->station,&q->station) ||
         live->radio.value.flags!=YW_RADIO_ON)) return 0;
    s->ticket.status=q->status;
    return 1;
}
