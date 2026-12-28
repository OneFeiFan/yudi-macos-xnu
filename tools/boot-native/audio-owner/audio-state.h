// SPDX-License-Identifier: APSL-2.0
// One immutable allocation per xnu.ko lifetime. Never re-arm a retired
// allocation. Files hold this module pinned until the last VMA has gone.
#pragma once
#include "audio-abi.h"

struct ra_state {
    struct ra_offer area;
    unsigned int retired;
};

static inline int ra_reserve(struct ra_state *s, const struct yudi_ram *ram,
                             fki_u64 pa, fki_u64 generation)
{
    if (!generation || !ra_address_ok(pa) || !ram->nr || !ram->owned ||
        s->retired || s->area.generation) return 0;
    // Reject even a partial overlap. Do not trust span membership when
    // there are holes. The owner must be Linux for all 16 base pages.
    for (unsigned i = 0; i < RA_BYTES; i += 4096)
        if (yudi_ram_va(ram, pa+i, 4096)) return 0;
    s->area = (struct ra_offer){RA_VERSION, RA_BYTES, generation, pa};
    return 1;
}

static inline int ra_live(const struct ra_state *s, fki_u64 generation)
{
    return !smp_load_acquire(&s->retired) && generation && generation == s->area.generation;
}

static inline void ra_host_query(const struct ra_state *s, struct linux64_buf_req *req)
{
    if (!req) return;
    req->result = 0;
    if (!req->buf || req->len != sizeof(s->area)) return;
    struct ra_offer *q = req->buf;
    if (q->abi != RA_VERSION || q->bytes != RA_BYTES || q->generation || q->pa ||
        !ra_live(s, s->area.generation)) return;
    *q = s->area;
    req->result = RA_VERSION;
}

static inline int ra_allow_map(const struct ra_state *s, fki_u64 generation,
                               fki_u64 size, fki_u64 offset, int shared, int writable, int exec)
{
    return ra_live(s, generation) && size == RA_BYTES && !offset && shared && !writable && !exec;
}

// Only after every guest CPU returned; never release pages here.
static inline int ra_retire(struct ra_state *s, void *memory)
{
    if (!memory || !ra_live(s, s->area.generation)) return 0;
    memzero_explicit(memory, RA_BYTES);
    smp_store_release(&s->retired, 1);
    return 1;
}
