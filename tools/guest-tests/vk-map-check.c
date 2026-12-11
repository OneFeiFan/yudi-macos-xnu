/* SPDX-License-Identifier: MIT */
#include <vulkan/vulkan.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { BUFFER_BYTES = 16384 };

static int record(const char *step, VkResult result)
{
    printf("pid=%ld step=%s vk_result=%d\n", (long)getpid(), step, (int)result);
    return result == VK_SUCCESS;
}

static VkPhysicalDevice select_turnip(VkInstance instance)
{
    uint32_t count = 0;
    if (!record("enumerate-count", vkEnumeratePhysicalDevices(instance, &count, NULL)) || !count)
        return VK_NULL_HANDLE;
    VkPhysicalDevice *devices = calloc(count, sizeof(*devices));
    if (!devices)
        return VK_NULL_HANDLE;
    VkPhysicalDevice selected = VK_NULL_HANDLE;
    if (record("enumerate", vkEnumeratePhysicalDevices(instance, &count, devices))) {
        for (uint32_t i = 0; i < count; ++i) {
            VkPhysicalDeviceDriverProperties driver = { .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DRIVER_PROPERTIES };
            VkPhysicalDeviceProperties2 props = { .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &driver };
            vkGetPhysicalDeviceProperties2(devices[i], &props);
            if (driver.driverID == VK_DRIVER_ID_MESA_TURNIP) {
                printf("pid=%ld driver=%s device=%s\n", (long)getpid(), driver.driverName, props.properties.deviceName);
                selected = devices[i];
                break;
            }
        }
    }
    free(devices);
    return selected;
}

static int receipt_gate(int enabled, const char *stage)
{
    if (!enabled)
        return 1;
    char line[40];
    printf("pid=%ld awaiting=%s\n", (long)getpid(), stage);
    return fgets(line, sizeof(line), stdin) && strcspn(line, "\r\n") == strlen(stage) &&
           strncmp(line, stage, strlen(stage)) == 0;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    const int gates = argc == 2 && strcmp(argv[1], "--receipt-gates") == 0;
    if ((argc != 1 && !gates) || !receipt_gate(gates, "connect"))
        return 2;
    VkApplicationInfo app = { .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
                              .pApplicationName = "yudi-map-check", .apiVersion = VK_API_VERSION_1_2 };
    VkInstanceCreateInfo instance_info = { .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &app };
    VkInstance instance = VK_NULL_HANDLE;
    if (!record("instance", vkCreateInstance(&instance_info, NULL, &instance)))
        return 1;
    int passed = 0;
    VkDevice device = VK_NULL_HANDLE;
    VkBuffer buffer = VK_NULL_HANDLE;
    VkDeviceMemory memory = VK_NULL_HANDLE;
    VkPhysicalDevice gpu = select_turnip(instance);
    if (!gpu) {
        fputs("Turnip device unavailable\n", stderr);
        goto done;
    }

    /* A Vulkan device exposes at least one queue family with a queue. */
    const float priority = 1.0f;
    VkDeviceQueueCreateInfo queue = { .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = 0,
                                      .queueCount = 1, .pQueuePriorities = &priority };
    const char *extension = VK_KHR_MAP_MEMORY_2_EXTENSION_NAME;
    VkDeviceCreateInfo create = { .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .queueCreateInfoCount = 1,
                                  .pQueueCreateInfos = &queue, .enabledExtensionCount = 1,
                                  .ppEnabledExtensionNames = &extension };
    if (!record("device-map-memory2", vkCreateDevice(gpu, &create, NULL, &device)))
        goto done;
    PFN_vkMapMemory2KHR map = (PFN_vkMapMemory2KHR)vkGetDeviceProcAddr(device, "vkMapMemory2KHR");
    PFN_vkUnmapMemory2KHR unmap = (PFN_vkUnmapMemory2KHR)vkGetDeviceProcAddr(device, "vkUnmapMemory2KHR");
    if (!map || !unmap) {
        fputs("KHR map/unmap entry points unavailable\n", stderr);
        goto done;
    }
    if (!receipt_gate(gates, "allocate"))
        goto done;
    VkBufferCreateInfo info = { .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = BUFFER_BYTES,
                                .usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT, .sharingMode = VK_SHARING_MODE_EXCLUSIVE };
    if (!record("buffer", vkCreateBuffer(device, &info, NULL, &buffer)))
        goto done;
    VkMemoryRequirements req;
    VkPhysicalDeviceMemoryProperties props;
    vkGetBufferMemoryRequirements(device, buffer, &req);
    vkGetPhysicalDeviceMemoryProperties(gpu, &props);
    const uint32_t needed = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    uint32_t type = 0;
    while (type < props.memoryTypeCount && (!(req.memoryTypeBits & (1u << type)) ||
           (props.memoryTypes[type].propertyFlags & needed) != needed))
        ++type;
    if (type == props.memoryTypeCount) {
        fputs("No compatible host-visible coherent memory type\n", stderr);
        goto done;
    }
    VkMemoryAllocateInfo alloc = { .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
                                   .allocationSize = req.size, .memoryTypeIndex = type };
    printf("pid=%ld bytes=%d allocation_bytes=%" PRIu64 " type=%u\n",
           (long)getpid(), BUFFER_BYTES, (uint64_t)req.size, type);
    if (!record("allocate", vkAllocateMemory(device, &alloc, NULL, &memory)) ||
        !record("bind", vkBindBufferMemory(device, buffer, memory, 0)))
        goto done;
    VkMemoryMapInfoKHR mapping = { .sType = VK_STRUCTURE_TYPE_MEMORY_MAP_INFO_KHR,
                                   .memory = memory, .offset = 0, .size = BUFFER_BYTES };
    VkMemoryUnmapInfoKHR release = { .sType = VK_STRUCTURE_TYPE_MEMORY_UNMAP_INFO_KHR, .memory = memory };
    void *address = NULL;
    if (!record("MAP", map(device, &mapping, &address)))
        goto done;
    volatile uint8_t *bytes = address;
    for (size_t i = 0; i < BUFFER_BYTES; ++i)
        bytes[i] = (uint8_t)(i * 37u + i / 256u);
    size_t correct = 0;
    while (correct < BUFFER_BYTES && bytes[correct] == (uint8_t)(correct * 37u + correct / 256u))
        ++correct;
    printf("pid=%ld step=readback matched_bytes=%zu\n", (long)getpid(), correct);
    int ready = receipt_gate(gates, "release");
    passed = record("UNMAP", unmap(device, &release)) && correct == BUFFER_BYTES && ready;
done:
    if (buffer)
        vkDestroyBuffer(device, buffer, NULL);
    if (memory)
        vkFreeMemory(device, memory, NULL);
    if (passed && !receipt_gate(gates, "finish"))
        passed = 0;
    if (device)
        vkDestroyDevice(device, NULL);
    vkDestroyInstance(instance, NULL);
    printf("pid=%ld user_api=%s\n", (long)getpid(), passed ? "PASS" : "INCOMPLETE");
    return passed ? 0 : 1;
}
