#pragma once

/* The control block lives in the display metadata page, never in pixel memory. */
#define YUDI_SCANOUT_SLOTS 3
#define YUDI_SCANOUT_ABI 0x59445332U
#define YUDI_SCANOUT_GROUP_BYTES 16384U
#define YUDI_SCANOUT_MAX_GROUPS 512U
enum { YUDI_SLOT_FREE, YUDI_SLOT_WRITING, YUDI_SLOT_READY, YUDI_SLOT_READING };

struct yudi_scanout_slot {
    unsigned int state;
    unsigned int serial;
    unsigned int fingerprint;
    unsigned int reserved;
    unsigned long long groups[YUDI_SCANOUT_MAX_GROUPS];
};

struct yudi_scanout_control {
    unsigned int frame_sequence;
    unsigned int abi;
    unsigned int enabled;
    unsigned int group_count;
    struct yudi_scanout_slot slots[YUDI_SCANOUT_SLOTS];
};

struct yudi_scanout_install {
    int fds[YUDI_SCANOUT_SLOTS];
};
struct yudi_scanout_frame {
    unsigned int index;
    unsigned int serial;
};

/* Sample aligned pixels spread across the complete image. The producer and
 * consumer use the same sample to reject an inconsistent ownership handoff. */
static inline unsigned int yudi_scanout_fingerprint(const void *pixels, unsigned long bytes)
{
    const unsigned int *data = (const unsigned int *)pixels;
    const unsigned long words = bytes / sizeof(*data);
    unsigned int hash = 2166136261U;
    for (unsigned int i = 0; i < 67; ++i) {
        unsigned long position = i * (words - 1) / 66;
        hash = (hash ^ data[position]) * 16777619U;
    }
    return hash;
}

#ifdef _IOW
#define YUDI_SCANOUT_INSTALL _IOW('X', 5, struct yudi_scanout_install)
#define YUDI_SCANOUT_ACQUIRE _IOR('X', 6, struct yudi_scanout_frame)
#define YUDI_SCANOUT_RELEASE _IOW('X', 7, struct yudi_scanout_frame)
#endif
