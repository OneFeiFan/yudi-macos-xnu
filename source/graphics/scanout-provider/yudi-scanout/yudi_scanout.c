// SPDX-License-Identifier: GPL-2.0-only
#include <linux/dma-buf.h>
#include <linux/err.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sizes.h>
#include <linux/vmalloc.h>
#include <asm/barrier.h>
#include "../shared_scanout.h"

struct yudi_scanout_buffer {
    struct dma_buf *dmabuf;
    void *map;
};

void yudi_scanout_put(void *handle)
{
    struct yudi_scanout_buffer *buffer = handle;

    if (!buffer)
        return;
    dma_buf_vunmap(buffer->dmabuf, buffer->map);
    dma_buf_put(buffer->dmabuf);
    kfree(buffer);
}
EXPORT_SYMBOL(yudi_scanout_put);

int yudi_scanout_hold(int fd, unsigned long len, void **handle, u64 *groups)
{
    struct yudi_scanout_buffer *buffer;
    struct dma_buf *dma;
    unsigned long offset;
    phys_addr_t first = 0;
    int ret = -EINVAL;

    if (!len || (len & (SZ_16K - 1)))
        return -EINVAL;
    dma = dma_buf_get(fd);
    if (IS_ERR(dma))
        return PTR_ERR(dma);
    if (dma->size != len || !dma->exp_name || strcmp(dma->exp_name, "yudi-dma16"))
        goto out;
    buffer = kzalloc(sizeof(*buffer), GFP_KERNEL);
    if (!buffer) {
        ret = -ENOMEM;
        goto out;
    }
    buffer->dmabuf = dma;
    buffer->map = dma_buf_vmap(dma);
    if (IS_ERR_OR_NULL(buffer->map)) {
        ret = buffer->map ? PTR_ERR(buffer->map) : -ENOMEM;
        kfree(buffer);
        goto out;
    }
    /* Require the dedicated exporter and validate alignment inside every
     * 16 KiB group. Not even root can give this interface a raw address. */
    for (offset = 0; offset < len; offset += PAGE_SIZE) {
        void *va = buffer->map + offset;
        struct page *page = NULL;
        phys_addr_t address;
        const unsigned long intra = offset & (SZ_16K - 1);
        if (is_vmalloc_addr(va))
            page = vmalloc_to_page(va);
        else if (virt_addr_valid(va))
            page = virt_to_page(va);
        if (!page)
            goto bad_mapping;
        address = page_to_phys(page);
        if (!intra) {
            if (!address || (address & (SZ_16K - 1)))
                goto bad_mapping;
            first = address;
            groups[offset / SZ_16K] = first;
        } else if (address != first + intra) {
            goto bad_mapping;
        }
    }
    *handle = buffer;
    return 0;

bad_mapping:
    yudi_scanout_put(buffer);
    return -EINVAL;
out:
    dma_buf_put(dma);
    return ret;
}
EXPORT_SYMBOL(yudi_scanout_hold);

/* Guest pixels are clean before READY. If the host sees stale data, refresh
 * its view of the full frame, including pixels outside the fingerprint. */
static void yudi_scanout_refresh_cpu_view(void *map, unsigned long bytes)
{
    unsigned long ctr, line_size;
    unsigned long start = (unsigned long)map;

    asm volatile("mrs %0, ctr_el0" : "=r" (ctr));
    line_size = 4UL << ((ctr >> 16) & 15);
    for (unsigned long line = start & ~(line_size - 1); line < start + bytes; line += line_size)
        asm volatile("dc civac, %0" : : "r" (line) : "memory");
    dsb(sy);
}

int yudi_scanout_publish(void *handle, unsigned long pixel_bytes, u32 expected)
{
    struct yudi_scanout_buffer *buffer = handle;

    if (pixel_bytes < sizeof(u32) || pixel_bytes > buffer->dmabuf->size)
        return -EINVAL;
    if (yudi_scanout_fingerprint(buffer->map, pixel_bytes) != expected) {
        yudi_scanout_refresh_cpu_view(buffer->map, pixel_bytes);
        if (yudi_scanout_fingerprint(buffer->map, pixel_bytes) != expected)
            return -EBADMSG;
        pr_info_ratelimited("yudi_scanout: fingerprint matched after refreshing host cache\n");
    }
    return dma_buf_end_cpu_access(buffer->dmabuf, DMA_TO_DEVICE);
}
EXPORT_SYMBOL(yudi_scanout_publish);

MODULE_DESCRIPTION("Keep framebuffer DMA-BUFs pinned across the hosted display lifetime");
MODULE_LICENSE("GPL");
MODULE_IMPORT_NS(DMA_BUF);
