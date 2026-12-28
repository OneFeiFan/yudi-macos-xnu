// SPDX-License-Identifier: MIT
// Caller serializes this state. No Linux sleep, I/O, allocation or wait on
// the virtual CPU. The owner keeps any completed bank until a new publish.
#ifndef YUDI_WIFI_SLOT
#define YUDI_WIFI_SLOT
#include "scan-abi.h"
// Separate, single-use producer tickets. Scans and joins can run over many
// heartbeat intervals without losing their generation or completed bank.
// Time is counted in host FKI ticks from issue, not from a delayed write.
struct yw_radio_slot {
    struct yw_key ticket;
    __UINT64_TYPE__ issued, lifetime;
    unsigned int status, abi;
    struct yw_radio value;
    struct yw_station station;
};
static inline void yw_radio_issue(struct yw_radio_slot *s, struct yw_radio_packet *p,
                                  __UINT64_TYPE__ now)
{
    s->abi = YW_RADIO_ABI;
    __builtin_memset(&s->station, 0, sizeof s->station);
    ++s->ticket.serial;
    s->issued = now;
    s->status = YW_BUSY;
    __builtin_memset(p, 0, sizeof(*p));
    p->ticket = s->ticket;
    p->report.abi = YW_RADIO_ABI;
    p->report.status = YW_STALE;
}
static inline int yw_radio_publish(struct yw_radio_slot *s, const struct yw_radio_packet *p,
                                    __UINT64_TYPE__ now)
{
    const struct yw_radio_query *r = &p->report;
    if (s->abi != YW_RADIO_ABI || s->status != YW_BUSY ||
        !yw_same(s->ticket, p->ticket)) return 0;
    s->status = YW_STALE;
    if (now - s->issued >= s->lifetime || r->abi != YW_RADIO_ABI) return 0;
    if (r->status == YW_STALE) return 1; // Explicit removal or shutdown.
    if (r->status != YW_READY || !yw_radio_valid(&r->value)) return 0;
    s->value = r->value;
    s->status = YW_READY;
    return 1;
}
static inline void yw_radio_readback(const struct yw_radio_slot *s, struct yw_radio_query *q,
                                     __UINT64_TYPE__ now)
{
    __builtin_memset(&q->value, 0, sizeof(q->value));
    q->status = YW_STALE;
    if (now - s->issued >= s->lifetime) return;
    if (s->status == YW_BUSY) q->status = YW_BUSY;
    if (s->status == YW_READY) {
        q->status = YW_READY;
        q->value = s->value;
    }
}
// Only preserve identity across contiguous, fresh reports. The R2 read
// returns an epoch, never a cached address for the producer to echo.
static inline void yw_station_issue(struct yw_radio_slot *s, struct yw_station_packet *p,
                                    __UINT64_TYPE__ now)
{
    if (s->status != YW_READY || now - s->issued >= s->lifetime)
        __builtin_memset(&s->station, 0, sizeof s->station);
    s->abi = YW_STATION_ABI;
    ++s->ticket.serial;
    s->issued = now;
    s->status = YW_BUSY;
    __builtin_memset(p, 0, sizeof *p);
    p->ticket = s->ticket;
    p->report.radio.abi = YW_STATION_ABI;
    p->report.radio.status = YW_STALE;
    p->report.station.generation = s->station.generation;
}
static inline int yw_station_publish(struct yw_radio_slot *s, const struct yw_station_packet *p,
                                     __UINT64_TYPE__ now)
{
    const struct yw_radio_query *r = &p->report.radio;
    const struct yw_station *a = &p->report.station;
    const struct yw_station empty = {{0,0}, {0}, {0}};
    if (s->abi != YW_STATION_ABI || s->status != YW_BUSY || !yw_same(s->ticket, p->ticket))
        return 0;
    s->status = YW_STALE;
    if (now - s->issued >= s->lifetime || r->abi != YW_STATION_ABI) return 0;
    if (r->status == YW_STALE) return 1;
    if (r->status != YW_READY || !yw_radio_valid(&r->value)) return 0;
    if (__builtin_memcmp(a, &empty, sizeof empty) &&
        (!(r->value.flags & YW_RADIO_ON) || !yw_station_valid(a) ||
         (!yw_same(a->generation, p->ticket) && !yw_same_station(a, &s->station)))) return 0;
    s->station = *a;
    s->value = r->value;
    s->status = YW_READY;
    return 1;
}
static inline void yw_station_readback(const struct yw_radio_slot *s, struct yw_station_query *q,
                                      __UINT64_TYPE__ now)
{
    __builtin_memset(&q->station, 0, sizeof q->station);
    yw_radio_readback(s, &q->radio, now);
    if (q->radio.status != YW_READY) return;
    if (s->abi == YW_STATION_ABI && yw_station_valid(&s->station)) {
        q->station = s->station;
    } else {
        q->radio.status = YW_STALE;
        __builtin_memset(&q->radio.value, 0, sizeof q->radio.value);
    }
}
struct yw_slot {
    struct yw_key key;
    unsigned int active;
    struct yw_snapshot *bank;
    struct yw_target target;
    unsigned int completion;
};
static inline int yw_is_ready(const struct yw_slot *s)
{
    if (s->active == YW_JOIN) return s->completion != YW_PENDING;
    return s->active && s->bank && yw_same(s->key, s->bank->key);
}
static inline int yw_candidate(const struct yw_slot *s, const struct yw_query *q)
{
    if (!s->bank || !yw_same(s->key, q->key) || !yw_same(s->key, s->bank->key) ||
        s->bank->status != YW_READY || !q->record.name_len || q->record.name_len > 32)
        return 0;
    for (unsigned int i = 0; i < s->bank->count; i++) {
        const struct yw_bss *b = &s->bank->records[i];
        if (b->name_len == q->record.name_len && !(b->capabilities & 0x10) &&
            !__builtin_memcmp(b->addr, q->record.addr, 6) &&
            !__builtin_memcmp(b->name, q->record.name, b->name_len)) return 1;
    }
    return 0;
}
static inline int yw_complete(struct yw_slot *s, const struct yw_receipt *r)
{
    if (s->active != YW_JOIN || s->completion != YW_PENDING || !yw_same(s->key,r->key)
        || r->reserved || (r->status != YW_READY && r->status != YW_ERROR)) return 0;
    s->completion = r->status;
    return 1;
}
static inline void yw_query_slot(struct yw_slot *s, struct yw_query *q)
{
    q->count = 0;
    q->status = YW_STALE;
    if (q->operation == YW_BEGIN || q->operation == YW_JOIN) {
        if (s->active) {
            q->status = YW_BUSY;
            return;
        }
        __builtin_memset(&s->target, 0, sizeof(s->target));
        if (q->operation == YW_JOIN) {
            if (!yw_candidate(s, q)) return;
            s->target.len = q->record.name_len;
            __builtin_memcpy(s->target.name, q->record.name, s->target.len);
            __builtin_memcpy(s->target.addr, q->record.addr, 6);
            if (!yw_target_ok(&s->target)) return;
        }
        ++s->key.serial;
        s->active = q->operation;
        s->completion = YW_PENDING;
        q->key = s->key;
        q->status = YW_PENDING;
    } else if (s->active && yw_same(q->key, s->key)) {
        if (q->operation == YW_END) {
            s->active = 0;
            q->status = YW_READY;
        } else if (q->operation == YW_GET) {
            if (!yw_is_ready(s)) {
                q->status = YW_PENDING;
                return;
            }
            if (s->active == YW_JOIN) {
                q->status = s->completion;
                return;
            }
            q->status = s->bank->status;
            if (q->status != YW_READY) return;
            q->count = s->bank->count;
            if (q->index < q->count) q->record = s->bank->records[q->index];
            else if (q->index || q->count) q->status = YW_ERROR;
        }
    }
}
static inline int yw_can_publish(const struct yw_slot *s, const struct yw_snapshot *in)
{
    return s->active == YW_BEGIN && !yw_is_ready(s) && yw_same(in->key, s->key);
}
static inline int yw_bank_ok(const struct yw_snapshot *in)
{
    if (in->status == YW_ERROR) return in->count == 0;
    if (in->status != YW_READY || in->count > YW_SCAN_MAX) return 0;
    for (unsigned int i = 0; i < in->count; i++)
        if (!yw_valid(&in->records[i])) return 0;
    return 1;
}
#endif
