// SPDX-License-Identifier: GPL-2.0-or-later
// Linux host only. No polling, placement changes or guest notifications.
// The single decoder owns this state. Workers never enter these functions.
#pragma once
#include <errno.h>
#include <linux/capability.h>
#include <linux/sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

// Linux sched_attr v1. Including linux/sched/types.h after pthread.h
// would redefine libc's struct sched_param.
struct xr_coop_attr {
    uint32_t size, sched_policy;
    uint64_t sched_flags;
    int32_t sched_nice;
    uint32_t sched_priority;
    uint64_t runtime, deadline, period;
    uint32_t sched_util_min, sched_util_max;
};
_Static_assert(sizeof(struct xr_coop_attr) == 56, "sched_attr v1");

enum { XR_COOP_PREFIX = 32768, XR_COOP_MIN = 384 };

struct xr_coop {
    bool enabled;
    int error;
    unsigned long raised, restored, bytes;
};

static void xr_coop_init(struct xr_coop *state, const char *mode) {
    *state = (struct xr_coop){0};
    // Keep offset-only available as a control. Require explicit opt-in
    // to run both paths on the same decoder.
    if (!mode) return;
    if (strcmp(mode, "coop")) {
        if (strcmp(mode, "offset")) return;
        const char *extra = getenv("YUDI_M2V_COOP");
        if (!extra || strcmp(extra, "1")) return;
    }
    // Clearing RESET_ON_FORK requires CAP_SYS_NICE. Do not even try to
    // borrow capacity if we would be unable to restore the original flags.
    struct __user_cap_header_struct hdr = { .version = _LINUX_CAPABILITY_VERSION_3 };
    struct __user_cap_data_struct caps[_LINUX_CAPABILITY_U32S_3] = {0};
    if (syscall(SYS_capget, &hdr, caps) != 0 ||
        !(caps[CAP_TO_INDEX(CAP_SYS_NICE)].effective & CAP_TO_MASK(CAP_SYS_NICE))) {
        state->error = EPERM;
        return;
    }
    state->enabled = true;
}

static int xr_coop_set(uint64_t flags, unsigned util_min) {
    struct xr_coop_attr attr = {
        .size = sizeof attr, .sched_policy = SCHED_NORMAL,
        .sched_flags = flags | SCHED_FLAG_KEEP_PARAMS | SCHED_FLAG_UTIL_CLAMP_MIN,
        .sched_util_min = util_min,
    };
    int rc;
    do {
        rc = syscall(SYS_sched_setattr, 0, &attr, 0);
    } while (rc && errno == EINTR);
    return rc;
}

// Hint only for a contiguous render prefix that is already available.
// Do not override a non-default task profile, even on a privileged host.
static bool xr_coop_begin(struct xr_coop *state, size_t available) {
    if (!state->enabled || available < XR_COOP_PREFIX) return false;
    struct xr_coop_attr attr = {0};
    if (syscall(SYS_sched_getattr, 0, &attr, sizeof attr, 0) != 0) {
        state->error = errno;
    } else if (attr.size < sizeof attr || attr.sched_policy != SCHED_NORMAL ||
               attr.sched_flags || attr.sched_nice || attr.sched_util_min ||
               attr.sched_util_max != 1024) {
        state->error = EOPNOTSUPP;
    } else if (xr_coop_set(SCHED_FLAG_RESET_ON_FORK, XR_COOP_MIN) == 0) {
        ++state->raised;
        return true;
    } else {
        state->error = errno;
    }
    state->enabled = false;
    return false;
}

// Always leave before decoding a control, waiting for input or handling
// an error. If privileges changed, drop the hint even if the fork flag
// cannot be cleared. Never fail a render command on a scheduling error.
static void xr_coop_end(struct xr_coop *state, size_t consumed) {
    state->bytes += consumed;
    if (xr_coop_set(0, 0) == 0) {
        ++state->restored;
        return;
    }
    state->error = errno;
    state->enabled = false;
    int rc = xr_coop_set(SCHED_FLAG_RESET_ON_FORK, 0);
    fprintf(stderr, "m2v_coop pid=%d restore_errno=%d fallback_errno=%d\n",
            getpid(), state->error, rc ? errno : 0);
}
