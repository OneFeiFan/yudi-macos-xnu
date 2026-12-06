// SPDX-License-Identifier: GPL-2.0-only
#ifndef YUDI_DMA16_IOCTL_H
#define YUDI_DMA16_IOCTL_H

#ifdef __KERNEL__
#include <uapi/linux/dma-heap.h>
#else
#include <linux/dma-heap.h>
#endif

#define YUDI_DMA16_IOCTL_SCANOUT_ALLOC _IOWR('Y', 0x16, struct dma_heap_allocation_data)

#endif
