// SPDX-License-Identifier: MIT
#ifndef YUDI_SCANOUT_LEASE_H
#define YUDI_SCANOUT_LEASE_H

#include <stdint.h>

#define YUDI_SCANOUT_LEASE_IOCTL UINT32_C(0x59445002)
enum {
    YUDI_SCANOUT_WIDTH = 1280,
    YUDI_SCANOUT_HEIGHT = 800,
    YUDI_SCANOUT_STRIDE = YUDI_SCANOUT_WIDTH * 4,
    YUDI_SCANOUT_BYTES = YUDI_SCANOUT_STRIDE * YUDI_SCANOUT_HEIGHT,
    YUDI_SCANOUT_POOL_SLOTS = 3,
    YUDI_SCANOUT_TEST_FRAMES = 120,
};

/* Host ioctl status is carried as Linux errno on this wire. */
enum yudi_scanout_status {
    YUDI_LEASE_PENDING = -11,
    YUDI_LEASE_BUSY = -16,
    YUDI_LEASE_STALE = -116,
};

enum yudi_scanout_op {
    YUDI_LEASE_OFFER = 1,
    YUDI_LEASE_SELECT,
    YUDI_LEASE_POLL,
    YUDI_LEASE_REGISTERED,
};

struct yudi_scanout_key {
    uint32_t surface_id;
    uint32_t seed;
};

struct yudi_scanout_lease {
    struct yudi_scanout_key key;
    uint32_t handle;
    uint32_t ticket;
    uint32_t slot;
    uint32_t op;
};

static inline int yudi_scanout_same_key(struct yudi_scanout_key a, struct yudi_scanout_key b)
{
    return a.surface_id == b.surface_id && a.seed == b.seed;
}

static inline int yudi_scanout_same_lease(const struct yudi_scanout_lease *a,
                                          const struct yudi_scanout_lease *b)
{
    return yudi_scanout_same_key(a->key, b->key) && a->handle == b->handle &&
           a->ticket == b->ticket && a->slot == b->slot;
}
#endif
