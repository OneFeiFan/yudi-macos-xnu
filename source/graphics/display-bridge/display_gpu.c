#include "display_gpu.h"
#include "display_viewport.h"
#include "shared_scanout.h"

#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vulkan/vulkan.h>

#define FOURCC(a,b,c,d) ((uint32_t)(a) | (uint32_t)(b) << 8 | (uint32_t)(c) << 16 | (uint32_t)(d) << 24)
#define SYNC_FD VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_SYNC_FD_BIT
#define DMA_BUF VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT
#define TIMEOUT_NS UINT64_C(2000000000)

struct image {
    VkImage handle;
    VkDeviceMemory memory;
    VkExtent3D size;
    VkImageUsageFlags usage;
};

struct gpu_display {
    VkInstance instance;
    VkPhysicalDevice physical;
    VkPhysicalDeviceMemoryProperties memory;
    VkDevice device;
    VkQueue queue;
    uint32_t family;
    VkCommandPool pool;
    VkCommandBuffer cmd;
    VkFence finished;
    VkSemaphore exported;
    PFN_vkGetMemoryFdPropertiesKHR import_properties;
    PFN_vkGetSemaphoreFdKHR export_fd;
    VkBuffer upload;
    VkDeviceMemory upload_memory;
    void *mapped;
    bool coherent;
    bool pending;
    bool have_source;
    struct image source;
    struct image shared[YUDI_SCANOUT_SLOTS];
    struct image direct[YUDI_SCANOUT_SLOTS];
    struct image dest[ANLAND_DEVICE_MAX_BUFS];
};

static bool check(VkResult result, const char *operation)
{
    if (result == VK_SUCCESS)
        return true;
    fprintf(stderr, "GPU bridge: %s: VkResult %d\n", operation, result);
    return false;
}

#define VK_OK(operation) check((operation), #operation)

static uint32_t memory_type(const struct gpu_display *gpu, uint32_t available,
                            VkMemoryPropertyFlags required)
{
    for (uint32_t i = 0; i < gpu->memory.memoryTypeCount; i++)
        if ((available & (1u << i)) &&
            (gpu->memory.memoryTypes[i].propertyFlags & required) == required)
            return i;
    return UINT32_MAX;
}

static void release_image(struct gpu_display *gpu, struct image *image)
{
    vkDestroyImage(gpu->device, image->handle, NULL);
    vkFreeMemory(gpu->device, image->memory, NULL);
    *image = (struct image){0};
}

bool gpu_display_wait(struct gpu_display *gpu)
{
    if (!gpu->pending)
        return true;
    if (!VK_OK(vkWaitForFences(gpu->device, 1, &gpu->finished, VK_TRUE, TIMEOUT_NS)))
        return false;
    gpu->pending = false;
    return true;
}

bool gpu_display_release(struct gpu_display *gpu)
{
    if (!gpu || !gpu->device)
        return true;
    if (!gpu_display_wait(gpu))
        return false;
    for (unsigned i = 0; i < ANLAND_DEVICE_MAX_BUFS; i++)
        release_image(gpu, &gpu->dest[i]);
    return true;
}

void gpu_display_destroy(struct gpu_display *gpu)
{
    if (!gpu)
        return;
    if (gpu->device && gpu_display_release(gpu)) {
        if (gpu->mapped)
            vkUnmapMemory(gpu->device, gpu->upload_memory);
        vkDestroyBuffer(gpu->device, gpu->upload, NULL);
        vkFreeMemory(gpu->device, gpu->upload_memory, NULL);
        release_image(gpu, &gpu->source);
        for (unsigned i = 0; i < YUDI_SCANOUT_SLOTS; i++) {
            release_image(gpu, &gpu->shared[i]);
            release_image(gpu, &gpu->direct[i]);
        }
        vkDestroySemaphore(gpu->device, gpu->exported, NULL);
        vkDestroyFence(gpu->device, gpu->finished, NULL);
        vkDestroyCommandPool(gpu->device, gpu->pool, NULL);
        vkDestroyDevice(gpu->device, NULL);
    }
    if (gpu->instance && !gpu->pending)
        vkDestroyInstance(gpu->instance, NULL);
    free(gpu);
}

static bool build_source(struct gpu_display *gpu, uint32_t width, uint32_t height)
{
    gpu->source.size = (VkExtent3D){width, height, 1};
    const VkImageCreateInfo image = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
        .format = VK_FORMAT_B8G8R8A8_UNORM, .extent = gpu->source.size,
        .mipLevels = 1, .arrayLayers = 1, .samples = VK_SAMPLE_COUNT_1_BIT,
        .tiling = VK_IMAGE_TILING_OPTIMAL,
        .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
    };
    if (!VK_OK(vkCreateImage(gpu->device, &image, NULL, &gpu->source.handle)))
        return false;
    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(gpu->device, gpu->source.handle, &req);
    const VkMemoryAllocateInfo image_alloc = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = req.size,
        .memoryTypeIndex = memory_type(gpu, req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT),
    };
    if (image_alloc.memoryTypeIndex == UINT32_MAX ||
        !VK_OK(vkAllocateMemory(gpu->device, &image_alloc, NULL, &gpu->source.memory)) ||
        !VK_OK(vkBindImageMemory(gpu->device, gpu->source.handle, gpu->source.memory, 0)))
        return false;

    const VkBufferCreateInfo buffer = {
        .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = (VkDeviceSize)width * height * 4,
        .usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
    };
    if (!VK_OK(vkCreateBuffer(gpu->device, &buffer, NULL, &gpu->upload)))
        return false;
    vkGetBufferMemoryRequirements(gpu->device, gpu->upload, &req);
    const VkMemoryAllocateInfo upload_alloc = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = req.size,
        .memoryTypeIndex = memory_type(gpu, req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT),
    };
    if (upload_alloc.memoryTypeIndex == UINT32_MAX)
        return false;
    gpu->coherent = gpu->memory.memoryTypes[upload_alloc.memoryTypeIndex].propertyFlags &
                    VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    return VK_OK(vkAllocateMemory(gpu->device, &upload_alloc, NULL, &gpu->upload_memory)) &&
           VK_OK(vkBindBufferMemory(gpu->device, gpu->upload, gpu->upload_memory, 0)) &&
           VK_OK(vkMapMemory(gpu->device, gpu->upload_memory, 0, VK_WHOLE_SIZE, 0, &gpu->mapped));
}

struct gpu_display *gpu_display_create(uint32_t width, uint32_t height, bool shared)
{
    struct gpu_display *gpu = calloc(1, sizeof(*gpu));
    if (!gpu)
        return NULL;
    gpu->source.size = (VkExtent3D){width, height, 1};
    const VkApplicationInfo app = {
        .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
        .pApplicationName = "Yudi Anland GPU bridge", .apiVersion = VK_API_VERSION_1_1,
    };
    const VkInstanceCreateInfo instance = {
        .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &app,
    };
    uint32_t count = 1;
    if (!VK_OK(vkCreateInstance(&instance, NULL, &gpu->instance)) ||
        !VK_OK(vkEnumeratePhysicalDevices(gpu->instance, &count, &gpu->physical)) || count != 1)
        goto fail;
    VkPhysicalDeviceProperties properties;
    vkGetPhysicalDeviceProperties(gpu->physical, &properties);
    if (properties.vendorID != 0x5143 && !strstr(properties.deviceName, "Adreno")) {
        fprintf(stderr, "GPU bridge: expected Adreno, got %s\n", properties.deviceName);
        goto fail;
    }
    vkGetPhysicalDeviceMemoryProperties(gpu->physical, &gpu->memory);
    vkGetPhysicalDeviceQueueFamilyProperties(gpu->physical, &count, NULL);
    VkQueueFamilyProperties *families = calloc(count, sizeof(*families));
    if (!families)
        goto fail;
    vkGetPhysicalDeviceQueueFamilyProperties(gpu->physical, &count, families);
    for (gpu->family = 0; gpu->family < count; gpu->family++)
        if (families[gpu->family].queueFlags & VK_QUEUE_GRAPHICS_BIT)
            break;
    free(families);
    if (gpu->family == count)
        goto fail;

    const VkPhysicalDeviceExternalSemaphoreInfo sync_query = {
        .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_SEMAPHORE_INFO,
        .handleType = SYNC_FD,
    };
    VkExternalSemaphoreProperties sync_properties = {
        .sType = VK_STRUCTURE_TYPE_EXTERNAL_SEMAPHORE_PROPERTIES,
    };
    vkGetPhysicalDeviceExternalSemaphoreProperties(gpu->physical, &sync_query, &sync_properties);
    if (!(sync_properties.externalSemaphoreFeatures & VK_EXTERNAL_SEMAPHORE_FEATURE_EXPORTABLE_BIT)) {
        fprintf(stderr, "GPU bridge: SYNC_FD is not exportable\n");
        goto fail;
    }

    const char *extensions[] = {
        VK_KHR_EXTERNAL_MEMORY_FD_EXTENSION_NAME, VK_EXT_EXTERNAL_MEMORY_DMA_BUF_EXTENSION_NAME,
        VK_EXT_IMAGE_DRM_FORMAT_MODIFIER_EXTENSION_NAME, VK_KHR_EXTERNAL_SEMAPHORE_FD_EXTENSION_NAME,
        VK_EXT_QUEUE_FAMILY_FOREIGN_EXTENSION_NAME,
    };
    const float priority = 1.0f;
    const VkDeviceQueueCreateInfo queue_info = {
        .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = gpu->family,
        .queueCount = 1, .pQueuePriorities = &priority,
    };
    const VkDeviceCreateInfo device = {
        .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .queueCreateInfoCount = 1,
        .pQueueCreateInfos = &queue_info, .enabledExtensionCount = sizeof(extensions) / sizeof(extensions[0]),
        .ppEnabledExtensionNames = extensions,
    };
    if (!VK_OK(vkCreateDevice(gpu->physical, &device, NULL, &gpu->device)))
        goto fail;
    vkGetDeviceQueue(gpu->device, gpu->family, 0, &gpu->queue);
    gpu->import_properties = (PFN_vkGetMemoryFdPropertiesKHR)
        vkGetDeviceProcAddr(gpu->device, "vkGetMemoryFdPropertiesKHR");
    gpu->export_fd = (PFN_vkGetSemaphoreFdKHR)vkGetDeviceProcAddr(gpu->device, "vkGetSemaphoreFdKHR");
    if (!gpu->import_properties || !gpu->export_fd)
        goto fail;

    const VkCommandPoolCreateInfo pool = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, .queueFamilyIndex = gpu->family,
        .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
    };
    if (!VK_OK(vkCreateCommandPool(gpu->device, &pool, NULL, &gpu->pool)))
        goto fail;
    const VkCommandBufferAllocateInfo commands = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = gpu->pool,
        .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1,
    };
    const VkFenceCreateInfo fence = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    const VkExportSemaphoreCreateInfo sync_export = {
        .sType = VK_STRUCTURE_TYPE_EXPORT_SEMAPHORE_CREATE_INFO, .handleTypes = SYNC_FD,
    };
    const VkSemaphoreCreateInfo semaphore = {
        .sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, .pNext = &sync_export,
    };
    if (!VK_OK(vkAllocateCommandBuffers(gpu->device, &commands, &gpu->cmd)) ||
        !VK_OK(vkCreateFence(gpu->device, &fence, NULL, &gpu->finished)) ||
        !VK_OK(vkCreateSemaphore(gpu->device, &semaphore, NULL, &gpu->exported)) ||
        (!shared && !build_source(gpu, width, height)))
        goto fail;
    printf("GPU bridge: Vulkan device=%s SYNC_FD exportable\n", properties.deviceName);
    return gpu;
fail:
    gpu_display_destroy(gpu);
    return NULL;
}

static bool import_image(struct gpu_display *gpu, struct image *target,
                         unsigned index, const anland_device_fb_t *fb, VkImageUsageFlags usage)
{
    if (fb->fd < 0 || fb->modifier != 0 ||
        !fb->width || !fb->height || fb->stride < (uint64_t)fb->width * 4)
        return false;
    VkFormat format;
    switch (fb->format) {
    case FOURCC('A','B','2','4'):
    case FOURCC('X','B','2','4'): format = VK_FORMAT_R8G8B8A8_UNORM; break;
    case FOURCC('A','R','2','4'): format = VK_FORMAT_B8G8R8A8_UNORM; break;
    default: return false;
    }

    const VkPhysicalDeviceExternalImageFormatInfo external_query = {
        .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_IMAGE_FORMAT_INFO,
        .handleType = DMA_BUF,
    };
    const VkPhysicalDeviceImageDrmFormatModifierInfoEXT modifier_query = {
        .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_DRM_FORMAT_MODIFIER_INFO_EXT,
        .pNext = &external_query, .drmFormatModifier = fb->modifier,
        .sharingMode = VK_SHARING_MODE_EXCLUSIVE,
    };
    const VkPhysicalDeviceImageFormatInfo2 image_query = {
        .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2, .pNext = &modifier_query,
        .format = format, .type = VK_IMAGE_TYPE_2D, .tiling = VK_IMAGE_TILING_DRM_FORMAT_MODIFIER_EXT,
        .usage = usage,
    };
    VkExternalImageFormatProperties external = {
        .sType = VK_STRUCTURE_TYPE_EXTERNAL_IMAGE_FORMAT_PROPERTIES,
    };
    VkImageFormatProperties2 supported = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2, .pNext = &external,
    };
    if (!VK_OK(vkGetPhysicalDeviceImageFormatProperties2(gpu->physical, &image_query, &supported)) ||
        !(external.externalMemoryProperties.externalMemoryFeatures & VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT) ||
        fb->width > supported.imageFormatProperties.maxExtent.width ||
        fb->height > supported.imageFormatProperties.maxExtent.height)
        return false;

    target->usage = usage;
    target->size = (VkExtent3D){fb->width, fb->height, 1};
    const VkSubresourceLayout plane = {.offset = fb->offset, .rowPitch = fb->stride};
    const VkImageDrmFormatModifierExplicitCreateInfoEXT modifier = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_DRM_FORMAT_MODIFIER_EXPLICIT_CREATE_INFO_EXT,
        .drmFormatModifier = fb->modifier, .drmFormatModifierPlaneCount = 1,
        .pPlaneLayouts = &plane,
    };
    const VkExternalMemoryImageCreateInfo shared = {
        .sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO,
        .pNext = &modifier, .handleTypes = DMA_BUF,
    };
    const VkImageCreateInfo image = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .pNext = &shared,
        .imageType = VK_IMAGE_TYPE_2D, .extent = target->size, .format = format,
        .mipLevels = 1, .arrayLayers = 1, .samples = VK_SAMPLE_COUNT_1_BIT,
        .tiling = VK_IMAGE_TILING_DRM_FORMAT_MODIFIER_EXT, .usage = usage,
    };
    if (!VK_OK(vkCreateImage(gpu->device, &image, NULL, &target->handle)))
        return false;
    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(gpu->device, target->handle, &req);
    VkMemoryFdPropertiesKHR fd_properties = {.sType = VK_STRUCTURE_TYPE_MEMORY_FD_PROPERTIES_KHR};
    if (!VK_OK(gpu->import_properties(gpu->device, DMA_BUF, fb->fd, &fd_properties)))
        return false;
    uint32_t type = memory_type(gpu, req.memoryTypeBits & fd_properties.memoryTypeBits, 0);
    if (type == UINT32_MAX)
        return false;
    int fd = fcntl(fb->fd, F_DUPFD_CLOEXEC, 0);
    if (fd < 0)
        return false;
    const VkMemoryDedicatedAllocateInfo dedicated = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, .image = target->handle,
    };
    const VkImportMemoryFdInfoKHR import = {
        .sType = VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR,
        .pNext = &dedicated, .handleType = DMA_BUF, .fd = fd,
    };
    const VkMemoryAllocateInfo memory = {
        .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .pNext = &import,
        .allocationSize = req.size, .memoryTypeIndex = type,
    };
    if (!VK_OK(vkAllocateMemory(gpu->device, &memory, NULL, &target->memory))) {
        close(fd);
        return false;
    }
    if (!VK_OK(vkBindImageMemory(gpu->device, target->handle, target->memory, 0)))
        return false;
    printf("GPU bridge: imported %s DMA-BUF slot=%u %" PRIu32 "x%" PRIu32
           " stride=%" PRIu32 " modifier=%" PRIu64 " offset=%" PRIu32 "\n",
           usage == VK_IMAGE_USAGE_TRANSFER_SRC_BIT ? "source" : "target",
           index, fb->width, fb->height, fb->stride, fb->modifier, fb->offset);
    return true;
}

bool gpu_display_import(struct gpu_display *gpu, unsigned index, const anland_device_fb_t *fb)
{
    return index < ANLAND_DEVICE_MAX_BUFS &&
           import_image(gpu, &gpu->dest[index], index, fb, VK_IMAGE_USAGE_TRANSFER_DST_BIT);
}

bool gpu_display_import_source(struct gpu_display *gpu, unsigned index, const anland_device_fb_t *fb)
{
    return index < YUDI_SCANOUT_SLOTS &&
           import_image(gpu, &gpu->shared[index], index, fb, VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
}

static void image_barrier(struct gpu_display *gpu, const struct image *image,
                          VkImageLayout before, VkImageLayout after,
                          uint32_t from, uint32_t to,
                          VkAccessFlags read_before, VkAccessFlags access_after,
                          VkPipelineStageFlags begin, VkPipelineStageFlags end)
{
    const VkImageMemoryBarrier barrier = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER, .image = image->handle,
        .oldLayout = before, .newLayout = after, .srcQueueFamilyIndex = from,
        .dstQueueFamilyIndex = to, .srcAccessMask = read_before, .dstAccessMask = access_after,
        .subresourceRange = {.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT, .levelCount = 1, .layerCount = 1},
    };
    vkCmdPipelineBarrier(gpu->cmd, begin, end, 0, 0, NULL, 0, NULL, 1, &barrier);
}

static int present_to(struct gpu_display *gpu, const struct image *target, const uint8_t *source,
                      const struct image *shared, bool clear_only, const uint8_t rgb[4][3])
{
    const bool upload = source || rgb;
    if (!target->handle || (!clear_only && !shared && !upload && !gpu->have_source) ||
        !gpu_display_wait(gpu))
        return -1;
    const struct image *input = shared ? shared : &gpu->source;
    const VkExtent3D from = input->size;
    const VkExtent3D to = target->size;
    const struct display_viewport viewport = clear_only ? (struct display_viewport){0} :
        display_viewport(from.width, from.height, to.width, to.height);
    if (upload) {
        if (rgb) {
            uint8_t *pixel = gpu->mapped;
            for (uint32_t y = 0; y < from.height; ++y) {
                for (uint32_t x = 0; x < from.width; ++x) {
                    unsigned quadrant = (y >= from.height / 2) * 2 + (x >= from.width / 2);
                    *pixel++ = rgb[quadrant][2];
                    *pixel++ = rgb[quadrant][1];
                    *pixel++ = rgb[quadrant][0];
                    *pixel++ = 255;
                }
            }
        } else {
            memcpy(gpu->mapped, source, (size_t)from.width * from.height * 4);
        }
        const VkMappedMemoryRange range = {
            .sType = VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE, .memory = gpu->upload_memory,
            .size = VK_WHOLE_SIZE,
        };
        if (!gpu->coherent && !VK_OK(vkFlushMappedMemoryRanges(gpu->device, 1, &range)))
            return -1;
    }

    const VkCommandBufferBeginInfo begin = {
        .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
        .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
    };
    if (!VK_OK(vkResetCommandBuffer(gpu->cmd, 0)) ||
        !VK_OK(vkBeginCommandBuffer(gpu->cmd, &begin)))
        return -1;
    const uint32_t ignored = VK_QUEUE_FAMILY_IGNORED;
    const uint32_t foreign = VK_QUEUE_FAMILY_FOREIGN_EXT;
    const uint32_t local = gpu->family;
    const VkPipelineStageFlags transfer = VK_PIPELINE_STAGE_TRANSFER_BIT;
    const VkAccessFlags read = VK_ACCESS_TRANSFER_READ_BIT, write = VK_ACCESS_TRANSFER_WRITE_BIT;
    const VkImageLayout src_layout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    const VkImageLayout dst_layout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    const VkImageSubresourceLayers color = {.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT, .layerCount = 1};
    if (upload) {
        image_barrier(gpu, &gpu->source, gpu->have_source ? src_layout : VK_IMAGE_LAYOUT_UNDEFINED,
                      dst_layout, ignored, ignored, gpu->have_source ? read : 0, write,
                      gpu->have_source ? transfer : VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, transfer);
        const VkBufferImageCopy region = {.imageSubresource = color, .imageExtent = from};
        vkCmdCopyBufferToImage(gpu->cmd, gpu->upload, gpu->source.handle, dst_layout, 1, &region);
        image_barrier(gpu, &gpu->source, dst_layout, src_layout, ignored, ignored, write, read,
                      transfer, transfer);
    }
    if (shared)
        image_barrier(gpu, shared, VK_IMAGE_LAYOUT_GENERAL, src_layout, foreign, local, 0, read,
                      VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, transfer);
    image_barrier(gpu, target, VK_IMAGE_LAYOUT_UNDEFINED, dst_layout, foreign, local, 0, write,
                  VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, transfer);
    if (clear_only || viewport.width != to.width || viewport.height != to.height) {
        const VkClearColorValue black = {.float32 = {0, 0, 0, 1}};
        const VkImageSubresourceRange range = {
            .aspectMask = VK_IMAGE_ASPECT_COLOR_BIT, .levelCount = 1, .layerCount = 1,
        };
        vkCmdClearColorImage(gpu->cmd, target->handle, dst_layout, &black, 1, &range);
        if (!clear_only)
            image_barrier(gpu, target, dst_layout, dst_layout, ignored, ignored, write, write,
                          transfer, transfer);
    }
    if (!clear_only) {
        const VkImageBlit blit = {
            .srcSubresource = color, .dstSubresource = color,
            .srcOffsets = {{0}, {from.width, from.height, 1}},
            .dstOffsets = {
                {viewport.x, viewport.y, 0},
                {viewport.x + viewport.width, viewport.y + viewport.height, 1},
            },
        };
        vkCmdBlitImage(gpu->cmd, input->handle, src_layout, target->handle, dst_layout,
                       1, &blit, VK_FILTER_NEAREST);
    }
    image_barrier(gpu, target, dst_layout, VK_IMAGE_LAYOUT_GENERAL, local, foreign, write, 0,
                  transfer, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT);
    if (shared)
        image_barrier(gpu, shared, src_layout, VK_IMAGE_LAYOUT_GENERAL, local, foreign, read, 0,
                      transfer, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT);
    if (!VK_OK(vkEndCommandBuffer(gpu->cmd)))
        return -1;

    const VkSubmitInfo submit = {
        .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1,
        .pCommandBuffers = &gpu->cmd, .signalSemaphoreCount = 1, .pSignalSemaphores = &gpu->exported,
    };
    if (!VK_OK(vkResetFences(gpu->device, 1, &gpu->finished)) ||
        !VK_OK(vkQueueSubmit(gpu->queue, 1, &submit, gpu->finished)))
        return -1;
    gpu->pending = true;
    if (!clear_only)
        gpu->have_source = true;
    const VkSemaphoreGetFdInfoKHR get_fd = {
        .sType = VK_STRUCTURE_TYPE_SEMAPHORE_GET_FD_INFO_KHR, .semaphore = gpu->exported,
        .handleType = SYNC_FD,
    };
    int fd = -1;
    if (!VK_OK(gpu->export_fd(gpu->device, &get_fd, &fd)))
        return -1;
    if (fd < 0) {
        fprintf(stderr, "GPU bridge: driver returned an already-signaled payload without a sync FD\n");
        return -1;
    }
    return fd;
}

static int present(struct gpu_display *gpu, unsigned output, const uint8_t *source,
                   const struct image *shared, bool clear_only)
{
    if (output >= ANLAND_DEVICE_MAX_BUFS)
        return -1;
    return present_to(gpu, &gpu->dest[output], source, shared, clear_only, NULL);
}

bool gpu_display_drop_render_source(struct gpu_display *gpu, unsigned index)
{
    if (!gpu || index >= YUDI_SCANOUT_SLOTS || !gpu_display_wait(gpu))
        return false;
    release_image(gpu, &gpu->shared[index]);
    return true;
}

bool gpu_display_import_render_source(struct gpu_display *gpu, unsigned index,
                                      const anland_device_fb_t *fb)
{
    if (!gpu || !fb || fb->width != gpu->source.size.width ||
        fb->height != gpu->source.size.height || !gpu_display_drop_render_source(gpu, index))
        return false;
    struct image *target = &gpu->shared[index];
    if (import_image(gpu, target, index, fb, VK_IMAGE_USAGE_TRANSFER_DST_BIT))
        return true;
    release_image(gpu, target);
    return false;
}

int gpu_display_render_source(struct gpu_display *gpu, unsigned index, const uint8_t rgb[4][3])
{
    if (!gpu || !rgb || index >= YUDI_SCANOUT_SLOTS ||
        !(gpu->shared[index].usage & VK_IMAGE_USAGE_TRANSFER_DST_BIT))
        return -1;
    if (!gpu->source.handle && !build_source(gpu, gpu->source.size.width, gpu->source.size.height))
        return -1;
    if (!gpu->mapped)
        return -1;
    return present_to(gpu, &gpu->shared[index], NULL, NULL, false, rgb);
}

int gpu_display_clear_target(struct gpu_display *gpu, unsigned output)
{
    return present(gpu, output, NULL, NULL, true);
}

int gpu_display_present(struct gpu_display *gpu, unsigned output, const uint8_t *source)
{
    if (!gpu->source.handle && !build_source(gpu, gpu->source.size.width, gpu->source.size.height))
        return -1;
    return present(gpu, output, source, NULL, false);
}

int gpu_display_present_shared(struct gpu_display *gpu, unsigned output, unsigned source)
{
    if (source >= YUDI_SCANOUT_SLOTS || !(gpu->shared[source].usage & VK_IMAGE_USAGE_TRANSFER_SRC_BIT) ||
        !gpu->shared[source].handle)
        return -1;
    return present(gpu, output, NULL, &gpu->shared[source], false);
}

bool gpu_display_import_direct(struct gpu_display *gpu, unsigned index, const anland_device_fb_t *fb)
{
    if (index >= YUDI_SCANOUT_SLOTS || !gpu_display_wait(gpu))
        return false;
    release_image(gpu, &gpu->direct[index]);
    return import_image(gpu, &gpu->direct[index], index, fb, VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
}

int gpu_display_present_direct(struct gpu_display *gpu, unsigned output, unsigned source)
{
    if (source >= YUDI_SCANOUT_SLOTS || !gpu->direct[source].handle)
        return -1;
    return present(gpu, output, NULL, &gpu->direct[source], false);
}

bool gpu_display_release_direct(struct gpu_display *gpu, unsigned index)
{
    if (index >= YUDI_SCANOUT_SLOTS || !gpu_display_wait(gpu))
        return false;
    release_image(gpu, &gpu->direct[index]);
    return true;
}
