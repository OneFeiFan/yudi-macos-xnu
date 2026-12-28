// SPDX-License-Identifier: APSL-2.0
// Private, opt-in query of a host-owned SND1 area. No PA input from a guest.
#pragma once
#define YUDI_LINUX64_AUDIO 833
#define RA_VERSION 0x52415331U  /* RAS1, separate from the shared SND1 payload */
#define RA_BYTES 65536U

struct ra_offer {
    __UINT32_TYPE__ abi, bytes;
    __UINT64_TYPE__ generation, pa;
};

static inline int ra_address_ok(__UINT64_TYPE__ pa)
{
    return pa && !(pa & (RA_BYTES - 1U)) && pa <= (1ULL << 48)-RA_BYTES;
}

#ifdef YUDI_AUDIO_GUEST
static inline int ra_query(struct ra_offer *area)
{
    struct linux64_buf_req req = {area, sizeof(*area), 0};
    *area = (struct ra_offer){RA_VERSION, RA_BYTES, 0, 0};
    if (!linux64_hook) return 0;
    linux64_call2((enum linux64_call)YUDI_LINUX64_AUDIO, (unsigned long)&req, RA_VERSION);
    return req.result == RA_VERSION && area->abi == RA_VERSION &&
           area->bytes == RA_BYTES && area->generation && ra_address_ok(area->pa);
}
#endif
