#pragma once

/* The control block lives in the display metadata page, never in pixel memory. */
#define YUDI_SCANOUT_SLOTS 3
#define YUDI_SCANOUT_ABI 0x59445333U
#define YUDI_SCANOUT_GROUP_BYTES 16384U
#define YUDI_SCANOUT_MAX_GROUPS 512U
enum { YUDI_SLOT_FREE, YUDI_SLOT_WRITING, YUDI_SLOT_READY, YUDI_SLOT_READING };

struct yudi_scanout_slot {
    unsigned int state;
    unsigned int serial;
    unsigned int fingerprint;
    /* Zero identifies a legacy publisher. */
    unsigned int generation;
    unsigned long long groups[YUDI_SCANOUT_MAX_GROUPS];
};

/* The ticket is part of the atomic word so a cancelled slot cannot be
 * mistaken for a newer offer occupying the same slot. */
enum yudi_direct_state {
    YUDI_DIRECT_EMPTY,
    YUDI_DIRECT_OFFERED,
    YUDI_DIRECT_SELECTING,
    YUDI_DIRECT_SELECTED,
    YUDI_DIRECT_READING,
};

struct yudi_direct_slot {
    unsigned long long state;
    unsigned int surface_id;
    unsigned int seed;
    unsigned int serial;
};

static inline unsigned long long yudi_direct_word(unsigned int ticket, unsigned int state)
{
    return ((unsigned long long)ticket << 32) | state;
}

static inline int yudi_direct_select(struct yudi_direct_slot *slot,
                                     unsigned int surface_id, unsigned int seed,
                                     unsigned int serial)
{
    unsigned long long offered = __atomic_load_n(&slot->state, __ATOMIC_ACQUIRE);
    if ((unsigned int)offered != YUDI_DIRECT_OFFERED ||
        __atomic_load_n(&slot->surface_id, __ATOMIC_RELAXED) != surface_id ||
        __atomic_load_n(&slot->seed, __ATOMIC_RELAXED) != seed)
        return 0;
    unsigned long long selecting = yudi_direct_word(offered >> 32, YUDI_DIRECT_SELECTING);
    if (!__atomic_compare_exchange_n(&slot->state, &offered, selecting, 0,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return 0;
    __atomic_store_n(&slot->serial, serial, __ATOMIC_RELAXED);
    __atomic_store_n(&slot->state, yudi_direct_word(offered >> 32, YUDI_DIRECT_SELECTED),
                     __ATOMIC_RELEASE);
    return 1;
}

struct yudi_scanout_direct {
    unsigned int index;
    unsigned int ticket;
    unsigned int surface_id;
    unsigned int seed;
    unsigned int serial;
};

/* A single WindowServer surface, retained until the host's source read finishes. */
#define YUDI_BORROW_GROUPS 250U
#define YUDI_SHADOW_LIMIT 96U
enum { YUDI_BORROW_LIVE = 1, YUDI_BORROW_SHADOW };
enum { YUDI_BORROW_IDLE, YUDI_BORROW_POSTED, YUDI_BORROW_READING,
       YUDI_BORROW_DONE, YUDI_BORROW_ERROR };

struct yudi_borrow_frame {
    unsigned int serial;
    unsigned int surface_id;
    unsigned int seed;
    unsigned int success;
    unsigned int fingerprint;
    unsigned int cache_cleaned;
};

struct yudi_borrow_state {
    unsigned int enabled;
    unsigned int phase;
    struct yudi_borrow_frame frame;
    unsigned long long groups[YUDI_BORROW_GROUPS];
};

/* An exclusive writer or one display reader can own the original pages. */
#define YUDI_SURFACE_WRITER_CLIENT 0x584e5747U
#define YUDI_SURFACE_WRITER_BEGIN 4U
#define YUDI_SURFACE_WRITER_END 5U
#define YUDI_SURFACE_READER 1u
#define YUDI_SURFACE_HISTORY 8u

struct yudi_surface_access {
    unsigned long long owner;
    unsigned int recently_written[YUDI_SURFACE_HISTORY];
    unsigned int cursor;
};

struct yudi_scanout_control {
    unsigned int frame_sequence;
    unsigned int abi;
    unsigned int enabled;
    unsigned int group_count;
    struct yudi_scanout_slot slots[YUDI_SCANOUT_SLOTS];
    struct yudi_direct_slot direct[YUDI_SCANOUT_SLOTS];
    unsigned int direct_enabled;
    unsigned int boot_serial;
    unsigned int refresh_request;
    /* Previously zero-initialized alignment padding. Zero identifies a legacy host. */
    unsigned int publication_generation;
    struct yudi_borrow_state borrowed;
    struct yudi_surface_access surface_access;
};

/* New and legacy participants share these exact offsets. */
#ifdef __cplusplus
#define YUDI_SCANOUT_LAYOUT_ASSERT static_assert
#else
#define YUDI_SCANOUT_LAYOUT_ASSERT _Static_assert
#endif
YUDI_SCANOUT_LAYOUT_ASSERT(__builtin_offsetof(struct yudi_scanout_slot, generation) == 12,
                          "scanout slot generation reuses the old reserved field");
YUDI_SCANOUT_LAYOUT_ASSERT(__builtin_offsetof(struct yudi_scanout_slot, groups) == 16 &&
                          sizeof(struct yudi_scanout_slot) == 4112, "scanout slot ABI");
YUDI_SCANOUT_LAYOUT_ASSERT(__builtin_offsetof(struct yudi_scanout_control, slots) == 16 &&
                          __builtin_offsetof(struct yudi_scanout_control, refresh_request) == 12432 &&
                          __builtin_offsetof(struct yudi_scanout_control, publication_generation) == 12436 &&
                          __builtin_offsetof(struct yudi_scanout_control, borrowed) == 12440 &&
                          __builtin_offsetof(struct yudi_scanout_control, surface_access) == 14472 &&
                          sizeof(struct yudi_scanout_control) == 14520, "scanout control ABI");
/* Opt-in only. The original prefix and its size stay fixed. The panel
 * extension lives in the remaining bytes of the 16 KiB metadata page.
 * Acquire enabled before interpreting slots as original IOSurface groups.
 * READY publishes groups and meta together. READING survives NEXT and
 * cursor-only updates until explicit retirement of the matching serial. */
#define YUDI_PANEL_ABI 0x59504434U
#define YUDI_PANEL_BELL 852
#define YUDI_PANEL_DESKTOP 1U
#define YUDI_PANEL_CURSOR 2U
#define YUDI_PANEL_BANKS 4U
/* On direct scanout only, slot.generation is an optional, one-shot
 * resample handshake. Neither endpoint can release a pin through it. */
enum { YUDI_PANEL_CAN_SAMPLE=0x59505331U, YUDI_PANEL_SAMPLE_REQUEST,
       YUDI_PANEL_SAMPLE_DONE, YUDI_PANEL_SAMPLE_FAILED };
struct yudi_panel_meta {
    unsigned int surface_id, seed;
};
struct yudi_panel_control {
    unsigned int enabled;
    struct yudi_panel_meta frames[YUDI_SCANOUT_SLOTS];
    unsigned int retirement;
    unsigned int producer[YUDI_SCANOUT_SLOTS];
    /* Last frame at display-off. This asks the owner to stop scanning,
     * never grants the writer permission to reuse the surface. */
    unsigned int sleep_after;
};
struct yudi_panel_frame {
    unsigned int index, serial, surface_id, seed, fingerprint;
    unsigned int bank, hit, invalidate;
    unsigned int producer;
    int acquire_fd; /* -1 for an already verified synchronous frame */
};
static inline struct yudi_panel_control *yudi_panel(struct yudi_scanout_control *control)
{
    return (struct yudi_panel_control *)(control + 1);
}
YUDI_SCANOUT_LAYOUT_ASSERT(sizeof(struct yudi_scanout_control) +
                           sizeof(struct yudi_panel_control) <= YUDI_SCANOUT_GROUP_BYTES &&
                           sizeof(struct yudi_panel_frame) == 40, "panel lease ABI");
#undef YUDI_SCANOUT_LAYOUT_ASSERT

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

/* Use a second, denser sample for the offscreen renderer and guest to compare. */
static inline unsigned int yudi_shadow_fingerprint(const void *pixels)
{
    const unsigned int *pixel = (const unsigned int *)pixels;
    unsigned int hash = 2166136261U;
    for (unsigned long index = 97; index < 1280UL * 800; index += 101)
        hash = (hash ^ pixel[index]) * 16777619U;
    return hash;
}

/* The two independent lanes hash every byte of the 1280x800 BGRA plane. */
static inline unsigned long long yudi_frame_fingerprint(const void *pixels)
{
    const unsigned long long *words = (const unsigned long long *)pixels;
    unsigned long long first = 0xcbf29ce484222325ULL;
    unsigned long long second = 0x9e3779b97f4a7c15ULL;
    for (unsigned long i = 0; i < 1280UL * 800 * 4 / sizeof(*words); i += 2) {
        first = (first ^ words[i]) * 0x100000001b3ULL;
        second = (second ^ words[i + 1]) * 0x100000001b3ULL;
    }
    return first ^ (second << 17 | second >> 47);
}

static inline int yudi_scanout_after(unsigned int serial, unsigned int previous)
{
    unsigned int delta = serial - previous;
    return serial && (!previous || (delta && delta < 0x80000000U));
}

#ifdef _IOW
#define YUDI_SCANOUT_INSTALL _IOW('X', 5, struct yudi_scanout_install)
#define YUDI_SCANOUT_ACQUIRE _IOR('X', 6, struct yudi_scanout_frame)
#define YUDI_SCANOUT_RELEASE _IOW('X', 7, struct yudi_scanout_frame)
#define YUDI_SCANOUT_DIRECT_OFFER _IOW('X', 8, struct yudi_scanout_direct)
#define YUDI_SCANOUT_DIRECT_TAKE _IOR('X', 9, struct yudi_scanout_direct)
#define YUDI_SCANOUT_DIRECT_CANCEL _IOW('X', 10, struct yudi_scanout_direct)
#define YUDI_SCANOUT_DIRECT_DONE _IOW('X', 11, struct yudi_scanout_direct)
#define YUDI_SCANOUT_DIRECT_ENABLE _IO('X', 12)
#define YUDI_SCANOUT_REFRESH _IO('X', 13)
#define YUDI_BORROW_ENABLE _IO('X', 15)
#define YUDI_BORROW_ACQUIRE _IOR('X', 16, struct yudi_borrow_frame)
#define YUDI_BORROW_RELEASE _IOW('X', 17, struct yudi_borrow_frame)
#define YUDI_SHADOW_ENABLE _IO('X', 18)
#define YUDI_BORROW_DISABLE _IO('X', 19)
#define YUDI_SCANOUT_REARM _IO('X', 20)
#define YUDI_PANEL_START _IO('X', 21)
/* A miss returns the new CLOEXEC DMA-BUF fd, a hit returns 0 and
 * uses the still-open fd for bank. Discard invalidate before installing. */
#define YUDI_PANEL_CHECK _IOWR('X', 25, struct yudi_panel_frame)
#define YUDI_PANEL_EVENTS _IO('X', 24)
#define YUDI_PANEL_NEXT _IOR('X', 22, struct yudi_panel_frame)
#define YUDI_PANEL_RETIRE _IOW('X', 23, struct yudi_panel_frame)
#endif
