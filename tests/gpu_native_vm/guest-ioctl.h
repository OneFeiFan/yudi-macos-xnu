/* SPDX-License-Identifier: MIT */
#ifndef GUEST_IOCTL_H
#define GUEST_IOCTL_H
#include <linux/ioctl.h>
#include <linux/types.h>
#define GUEST_RUNS 8
#define GUEST_RUN_BYTES (4 << 20)
struct guest_info { __u64 run[GUEST_RUNS], bell_ns, poke_ns; __u32 lent, pokes; };
#define GUEST_INFO _IOR('G', 1, struct guest_info)
#define GUEST_ATTACH _IOW('G', 2, __u64)
#define GUEST_BELL _IO('G', 3)
#define GUEST_END _IO('G', 5)               /* the guest halts */
#define GUEST_START _IO('G', 6)
#define GUEST_IRQ _IOWR('G', 4, __u32)      /* waits for more pokes than these */
#endif
