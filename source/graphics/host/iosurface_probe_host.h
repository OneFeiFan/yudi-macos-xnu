// SPDX-License-Identifier: MIT
#include "iosurface_import.h"
#include "display_gpu.h"

#include <linux/sync_file.h>

static struct gpu_display *probe_gpu;

static int probe_surface(const struct xnudrm_hdr *request, const uint8_t *payload)
{
    if (!getenv("YUDI_IOSURFACE_PROBE") || socket_mode)
        return -ENOTTY;
    if (!request->client || request->client >= MAX_CLIENTS || !clients[request->client].used ||
        request->arg0 >= 16 || request->payload_len != sizeof(uint32_t))
        return -EINVAL;

    /* Accept only a live resource registered to this client. A page list cannot
     * establish ownership of the pixels that the diagnostic is about to write. */
    uint32_t handle;
    memcpy(&handle, payload, sizeof(handle));
    const struct res *resource = res_of(handle);
    if (!resource || resource->client != request->client ||
        resource->size < YUDI_SURFACE_BYTES || resource->size > 4U * 1024U * 1024U)
        return -EINVAL;

    if (!probe_gpu)
        probe_gpu = gpu_display_create(YUDI_SURFACE_WIDTH, YUDI_SURFACE_HEIGHT, true);
    if (!probe_gpu)
        return -ENODEV;
    uint32_t type = 0;
    int owned = -1;
    if (virgl_renderer_resource_export_blob(handle, &type, &owned) ||
        type != VIRGL_RENDERER_BLOB_FD_TYPE_DMABUF || owned < 0) {
        if (owned >= 0)
            close(owned);
        return -EINVAL;
    }

    const anland_device_fb_t pixels = {
        .fd = owned, .width = YUDI_SURFACE_WIDTH, .height = YUDI_SURFACE_HEIGHT,
        .stride = YUDI_SURFACE_STRIDE, .format = 0x34325241,
    };
    uint8_t rgb[4][3];
    for (unsigned int quadrant = 0; quadrant < 4; quadrant++)
        for (unsigned int channel = 0; channel < 3; channel++)
            rgb[quadrant][channel] = yudi_surface_color(request->arg0, quadrant, channel);
    int fence = -1;
    if (gpu_display_import_render_source(probe_gpu, 0, &pixels))
        fence = gpu_display_render_source(probe_gpu, 0, rgb);
    bool fence_complete = false;
    if (fence >= 0) {
        struct pollfd completion = {.fd = fence, .events = POLLIN};
        int ready;
        do {
            ready = poll(&completion, 1, 2000);
        } while (ready < 0 && errno == EINTR);
        struct sync_file_info info = {0};
        fence_complete = ready == 1 && (completion.revents & POLLIN) &&
                         ioctl(fence, SYNC_IOC_FILE_INFO, &info) == 0 && info.status == 1;
        close(fence);
    }
    if (!gpu_display_drop_render_source(probe_gpu, 0)) {
        // Losing transport makes XnuDrm keep the pages wired until the test guest stops.
        // Replying with an error while a GPU still holds the pages would release them.
        fprintf(stderr, "YUDI_SURFACE_PROBE GPU completion indeterminate\n");
        abort();
    }
    close(owned);
    fprintf(stderr, "YUDI_SURFACE_PROBE frame=%llu export_fd=ok vk_fence=%u released=1\n",
            (unsigned long long)request->arg0, fence_complete);
    return fence_complete ? 0 : -EIO;
}

#include <linux/dma-buf.h>
#include "yudi_dma16_ioctl.h"

static struct {
    uint32_t client;
    struct gpu_display *consumer;
    int destination;
    const uint32_t *readback;
} verify_state = {.destination = -1};

static void verify_surface_close(uint32_t client)
{
    if (!verify_state.consumer || verify_state.client != client)
        return;
    gpu_display_destroy(verify_state.consumer);
    munmap((void *)verify_state.readback, YUDI_SURFACE_BYTES);
    close(verify_state.destination);
    memset(&verify_state, 0, sizeof(verify_state));
    verify_state.destination = -1;
    fprintf(stderr, "YUDI_SURFACE_CONSUMER_SESSION_RELEASED client=%u\n", client);
}

static int verify_surface_lease(uint32_t client, const void *payload, uint32_t size)
{
    struct yudi_scanout_lease lease;
    if (!getenv("YUDI_IOSURFACE_PROBE") || socket_mode || size != sizeof(lease))
        return -ENOTTY;
    memcpy(&lease, payload, sizeof(lease));
    const struct res *resource = res_of(lease.handle);
    // Turnip reports the logical image size, but the Darwin BO reserve can
    // round that size up to 4 MiB. The consumer binds only the logical image.
    const size_t maximum_backing = 4U * 1024U * 1024U;
    if (!resource || resource->client != client || resource->size < YUDI_SURFACE_BYTES ||
        resource->size > maximum_backing || clients[client].capset != VIRTGPU_DRM_CAPSET_DRM ||
        !lease.key.surface_id || !lease.ticket || lease.ticket > 12 || lease.slot) {
        fprintf(stderr, "YUDI_SURFACE_CONSUMER rejected backing=%zu ticket=%u\n",
                resource ? resource->size : 0, lease.ticket);
        return -EINVAL;
    }

    if (verify_state.consumer && verify_state.client != client)
        return -EBUSY;
    if (!verify_state.consumer) {
        if (lease.ticket != 1)
            return -EINVAL;
        int heap = open("/dev/yudi-dma16", O_RDONLY | O_CLOEXEC);
        if (heap < 0)
            return -errno;
        struct dma_heap_allocation_data allocation = {
            .len = YUDI_SURFACE_BYTES, .fd_flags = O_RDWR | O_CLOEXEC,
        };
        int result = ioctl(heap, YUDI_DMA16_IOCTL_SCANOUT_ALLOC, &allocation);
        close(heap);
        if (result < 0)
            return -ENOMEM;
        const int destination = allocation.fd;
        const uint32_t *readback = mmap(NULL, YUDI_SURFACE_BYTES, PROT_READ, MAP_SHARED, destination, 0);
        if (readback == MAP_FAILED) {
            close(destination);
            return -ENOMEM;
        }
        struct gpu_display *consumer = gpu_display_create(YUDI_SURFACE_WIDTH, YUDI_SURFACE_HEIGHT, true);
        const anland_device_fb_t output = {
            .fd = destination, .width = YUDI_SURFACE_WIDTH, .height = YUDI_SURFACE_HEIGHT,
            .stride = YUDI_SURFACE_STRIDE, .format = 0x34324241, /* ABGR8888 in memory. */
        };
        if (!consumer || !gpu_display_import(consumer, 0, &output)) {
            gpu_display_destroy(consumer);
            munmap((void *)readback, YUDI_SURFACE_BYTES);
            close(destination);
            return -ENODEV;
        }
        verify_state.client = client;
        verify_state.consumer = consumer;
        verify_state.destination = destination;
        verify_state.readback = readback;
    }

    struct gpu_display *consumer = verify_state.consumer;
    const int destination = verify_state.destination;
    const uint32_t *readback = verify_state.readback;
    uint32_t type = 0;
    int source = -1;
    if (virgl_renderer_resource_export_blob(lease.handle, &type, &source) ||
        type != VIRGL_RENDERER_BLOB_FD_TYPE_DMABUF || source < 0) {
        if (source >= 0)
            close(source);
        return -EINVAL;
    }
    const anland_device_fb_t input = {
        .fd = source, .width = YUDI_SURFACE_WIDTH, .height = YUDI_SURFACE_HEIGHT,
        .stride = YUDI_SURFACE_STRIDE, .format = 0x34325241,
    };
    int fence = -1;
    if (gpu_display_import_source(consumer, 0, &input))
        fence = gpu_display_present_shared(consumer, 0, 0);
    bool fence_complete = false;
    if (fence >= 0) {
        struct pollfd completion = {.fd = fence, .events = POLLIN};
        int ready;
        do {
            ready = poll(&completion, 1, 2000);
        } while (ready < 0 && errno == EINTR);
        struct sync_file_info info = {0};
        fence_complete = ready == 1 && (completion.revents & POLLIN) &&
                         ioctl(fence, SYNC_IOC_FILE_INFO, &info) == 0 && info.status == 1;
        close(fence);
    }
    if (!gpu_display_drop_render_source(consumer, 0)) {
        fprintf(stderr, "YUDI_SURFACE_CONSUMER completion indeterminate\n");
        abort();
    }
    close(source);
    if (!fence_complete)
        return -EIO;

    struct dma_buf_sync sync = {.flags = DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ};
    if (ioctl(destination, DMA_BUF_IOCTL_SYNC, &sync))
        return -EIO;
    const uint32_t color = (lease.ticket - 1) & 1 ? 0xff00ff00U : 0xff0000ffU;
    unsigned wrong = 0;
    for (size_t i = 0; i < YUDI_SURFACE_BYTES / sizeof(*readback); i++)
        wrong += readback[i] != color;
    sync.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
    if (ioctl(destination, DMA_BUF_IOCTL_SYNC, &sync))
        return -EIO;
    fprintf(stderr, "YUDI_SURFACE_CONSUMER frame=%u sync_file=1 released=1 mismatches=%u\n",
            lease.ticket - 1, wrong);
    if (lease.ticket == 12)
        verify_surface_close(client);
    return wrong ? -EBADMSG : 0;
}
