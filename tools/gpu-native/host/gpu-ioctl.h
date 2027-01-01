/* SPDX-License-Identifier: MIT */
/* /dev/yudi-gpu, between yudi-gpu and xnu.ko. */
#ifndef YUDI_GPU_IOCTL_H
#define YUDI_GPU_IOCTL_H
#include <linux/ioctl.h>
#include <linux/types.h>

struct yg_wait { __u32 seen, timeout_ms; };                 /* seen: in, the bells known of; out, all of them */
struct yg_lend { __u64 spans; __u32 count, zero; };         /* struct yg_span[count] of guest memory */

#define YG_ATTACHED _IO('Y', 0x60)                          /* 0, or -EAGAIN before macOS gave the region */
#define YG_WAIT _IOWR('Y', 0x61, struct yg_wait)            /* 0, or -ETIME */
#define YG_LEND _IOW('Y', 0x62, struct yg_lend)             /* what the next mmap at YG_LENT maps, all of it */
#define YG_LENT (1ull << 32)
#define YG_WATCH _IOW('Y', 0x63, __s32)                     /* macOS is interrupted when this sync file signals */
struct yg_panel_watch { __s32 fd; __u32 seq; };
#define YG_PANEL_WATCH _IOW('Y', 0x65, struct yg_panel_watch)
#define YG_TELL _IO('Y', 0x64)                              /* or now */
#endif
