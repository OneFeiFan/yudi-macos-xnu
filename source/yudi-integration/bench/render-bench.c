// SPDX-License-Identifier: MIT
// render-bench.c - macOS-side Vulkan raster benchmark over the Venus ICD
// Usage: VT_ICD=/path/libvulkan_virtio.dylib ./render-bench [width height frames tris]
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static PFN_vkGetInstanceProcAddr gipa;
#define G(name) static PFN_##name name
G(vkCreateInstance); G(vkEnumeratePhysicalDevices); G(vkGetPhysicalDeviceProperties);
G(vkGetPhysicalDeviceFormatProperties); G(vkCreateDevice); G(vkGetDeviceQueue);
G(vkCreateImage); G(vkGetImageMemoryRequirements); G(vkAllocateMemory);
G(vkBindImageMemory); G(vkCreateImageView); G(vkCreateRenderPass);
G(vkCreateFramebuffer); G(vkCreateShaderModule); G(vkCreatePipelineLayout);
G(vkCreateGraphicsPipelines); G(vkCreateCommandPool); G(vkAllocateCommandBuffers);
G(vkBeginCommandBuffer); G(vkCmdBeginRenderPass); G(vkCmdBindPipeline);
G(vkCmdPushConstants); G(vkCmdDraw); G(vkCmdEndRenderPass); G(vkEndCommandBuffer);
G(vkCreateFence); G(vkQueueSubmit); G(vkWaitForFences); G(vkResetFences);
G(vkGetPhysicalDeviceMemoryProperties); G(vkDestroyInstance); G(vkDeviceWaitIdle);
#undef G

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}

static void load_global(void) {
    const char *icd = getenv("VT_ICD");
    void *h = dlopen(icd ? icd : "libvulkan.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!h) { printf("FAIL dlopen %s: %s\n", icd ? icd : "libvulkan.so.1", dlerror()); exit(1); }
    gipa = (PFN_vkGetInstanceProcAddr)dlsym(h, icd ? "vk_icdGetInstanceProcAddr" : "vkGetInstanceProcAddr");
    if (!gipa) { printf("FAIL no GetInstanceProcAddr\n"); exit(1); }
}

static void *read_file(const char *path, size_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) { printf("FAIL open %s\n", path); exit(1); }
    fseek(f, 0, SEEK_END); long sz = ftell(f); rewind(f);
    void *buf = malloc((size_t)sz);
    if (!buf || fread(buf, 1, (size_t)sz, f) != (size_t)sz) { printf("FAIL read %s\n", path); exit(1); }
    fclose(f); *size = (size_t)sz; return buf;
}

#define CK(x) do { VkResult r_ = (x); if (r_) { printf("FAIL %s = %d\n", #x, r_); exit(1); } } while (0)

int main(int argc, char **argv) {
    uint32_t W = argc > 1 ? (uint32_t)atoi(argv[1]) : 1280;
    uint32_t H = argc > 2 ? (uint32_t)atoi(argv[2]) : 800;
    uint32_t FRAMES = argc > 3 ? (uint32_t)atoi(argv[3]) : 120;
    uint32_t TRIS = argc > 4 ? (uint32_t)atoi(argv[4]) : 200000;

    load_global();
    vkCreateInstance = (PFN_vkCreateInstance)gipa(NULL, "vkCreateInstance");
    if (!vkCreateInstance) { printf("FAIL no vkCreateInstance\n"); return 1; }

    VkApplicationInfo ai = { VK_STRUCTURE_TYPE_APPLICATION_INFO, 0, "render-bench", 1, 0, 0, VK_API_VERSION_1_1 };
    VkInstanceCreateInfo ic = { VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, 0, 0, &ai };
    VkInstance inst;
    CK(vkCreateInstance(&ic, 0, &inst));
#define L(n) n = (PFN_##n)gipa(inst, #n); if (!n) { printf("FAIL no %s\n", #n); return 1; }
    L(vkEnumeratePhysicalDevices) L(vkGetPhysicalDeviceProperties) L(vkGetPhysicalDeviceFormatProperties)
    L(vkCreateDevice) L(vkGetDeviceQueue) L(vkCreateImage) L(vkGetImageMemoryRequirements)
    L(vkAllocateMemory) L(vkBindImageMemory) L(vkCreateImageView) L(vkCreateRenderPass)
    L(vkCreateFramebuffer) L(vkCreateShaderModule) L(vkCreatePipelineLayout)
    L(vkCreateGraphicsPipelines) L(vkCreateCommandPool) L(vkAllocateCommandBuffers)
    L(vkBeginCommandBuffer) L(vkCmdBeginRenderPass) L(vkCmdBindPipeline) L(vkCmdPushConstants)
    L(vkCmdDraw) L(vkCmdEndRenderPass) L(vkEndCommandBuffer) L(vkCreateFence)
    L(vkQueueSubmit) L(vkWaitForFences) L(vkResetFences) L(vkGetPhysicalDeviceMemoryProperties)
    L(vkDestroyInstance) L(vkDeviceWaitIdle)
#undef L

    uint32_t npd = 1; VkPhysicalDevice pd;
    CK(vkEnumeratePhysicalDevices(inst, &npd, &pd));
    VkPhysicalDeviceProperties pp; vkGetPhysicalDeviceProperties(pd, &pp);
    printf("device: %s\n", pp.deviceName);

    float pr = 1; VkDeviceQueueCreateInfo qc = { VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, 0, 0, 0, 1, &pr };
    VkDeviceCreateInfo dc = { VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, 0, 0, 1, &qc };
    VkDevice dev; CK(vkCreateDevice(pd, &dc, 0, &dev));
    VkQueue q; vkGetDeviceQueue(dev, 0, 0, &q);

    VkFormat fmt = VK_FORMAT_B8G8R8A8_UNORM;
    VkFormatProperties fp; vkGetPhysicalDeviceFormatProperties(pd, fmt, &fp);
    if (!(fp.optimalTilingFeatures & VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT)) {
        fmt = VK_FORMAT_R8G8B8A8_UNORM;
        vkGetPhysicalDeviceFormatProperties(pd, fmt, &fp);
        if (!(fp.optimalTilingFeatures & VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT)) {
            printf("FAIL no color-attachment format\n"); return 1;
        }
    }
    printf("format: %d\n", fmt);

    VkImageCreateInfo ici = { VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, 0, 0, VK_IMAGE_TYPE_2D, fmt, { W, H, 1 }, 1, 1,
                              VK_SAMPLE_COUNT_1_BIT, VK_IMAGE_TILING_OPTIMAL,
                              VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT,
                              VK_SHARING_MODE_EXCLUSIVE, 0, 0, VK_IMAGE_LAYOUT_UNDEFINED };
    VkImage img; CK(vkCreateImage(dev, &ici, 0, &img));
    VkMemoryRequirements mr; vkGetImageMemoryRequirements(dev, img, &mr);
    VkPhysicalDeviceMemoryProperties mp; vkGetPhysicalDeviceMemoryProperties(pd, &mp);
    uint32_t mt = ~0u;
    for (uint32_t i = 0; i < mp.memoryTypeCount; i++)
        if ((mr.memoryTypeBits >> i & 1) && (mp.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) { mt = i; break; }
    VkMemoryAllocateInfo ma = { VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, 0, mr.size, mt };
    VkDeviceMemory mem; CK(vkAllocateMemory(dev, &ma, 0, &mem));
    CK(vkBindImageMemory(dev, img, mem, 0));

    VkImageViewCreateInfo vci = { VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, 0, 0, img, VK_IMAGE_VIEW_TYPE_2D, fmt,
                                  { VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY },
                                  { VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1 } };
    VkImageView view; CK(vkCreateImageView(dev, &vci, 0, &view));

    VkAttachmentDescription att = { 0, fmt, VK_SAMPLE_COUNT_1_BIT, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE,
                                    VK_ATTACHMENT_LOAD_OP_DONT_CARE, VK_ATTACHMENT_STORE_OP_DONT_CARE,
                                    VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL };
    VkAttachmentReference ar = { 0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL };
    VkSubpassDescription sp = { 0, VK_PIPELINE_BIND_POINT_GRAPHICS, 0, 0, 1, &ar, 0, 0, 0, 0 };
    VkRenderPassCreateInfo rpci = { VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO, 0, 0, 1, &att, 1, &sp, 0, 0 };
    VkRenderPass rp; CK(vkCreateRenderPass(dev, &rpci, 0, &rp));

    VkFramebufferCreateInfo fbci = { VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO, 0, 0, rp, 1, &view, W, H, 1 };
    VkFramebuffer fb; CK(vkCreateFramebuffer(dev, &fbci, 0, &fb));

    size_t vsz, fsz;
    void *vcode = read_file("vert.spv", &vsz);
    void *fcode = read_file("frag.spv", &fsz);
    VkShaderModuleCreateInfo smci = { VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, 0, 0, vsz, vcode };
    VkShaderModule vsm; CK(vkCreateShaderModule(dev, &smci, 0, &vsm));
    smci.codeSize = fsz; smci.pCode = fcode;
    VkShaderModule fsm; CK(vkCreateShaderModule(dev, &smci, 0, &fsm));

    VkPipelineShaderStageCreateInfo stages[2] = {
        { VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, 0, 0, VK_SHADER_STAGE_VERTEX_BIT, vsm, "main" },
        { VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, 0, 0, VK_SHADER_STAGE_FRAGMENT_BIT, fsm, "main" } };
    VkPipelineVertexInputStateCreateInfo vi = { VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO };
    VkPipelineInputAssemblyStateCreateInfo ia = { VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO, 0, 0, VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST, VK_FALSE };
    VkViewport vp = { 0, 0, (float)W, (float)H, 0, 1 };
    VkRect2D sc = { { 0, 0 }, { W, H } };
    VkPipelineViewportStateCreateInfo vps = { VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO, 0, 0, 1, &vp, 1, &sc };
    VkPipelineRasterizationStateCreateInfo rs = { VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO, 0, 0,
        VK_FALSE, VK_FALSE, VK_POLYGON_MODE_FILL, VK_CULL_MODE_NONE, VK_FRONT_FACE_COUNTER_CLOCKWISE,
        VK_FALSE, 0, 0, 0, 1.0f };
    VkPipelineMultisampleStateCreateInfo ms = { VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO, 0, 0, VK_SAMPLE_COUNT_1_BIT };
    VkPipelineColorBlendAttachmentState cba = { VK_FALSE, VK_BLEND_FACTOR_ONE, VK_BLEND_FACTOR_ZERO, VK_BLEND_OP_ADD, VK_BLEND_FACTOR_ONE, VK_BLEND_FACTOR_ZERO, VK_BLEND_OP_ADD,
                                                VK_COLOR_COMPONENT_R_BIT | VK_COLOR_COMPONENT_G_BIT | VK_COLOR_COMPONENT_B_BIT | VK_COLOR_COMPONENT_A_BIT };
    VkPipelineColorBlendStateCreateInfo cbs = { VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO, 0, 0, VK_FALSE, VK_LOGIC_OP_COPY, 1, &cba };
    VkPushConstantRange pcr = { VK_SHADER_STAGE_VERTEX_BIT, 0, 4 };
    VkPipelineLayoutCreateInfo plci = { VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, 0, 0, 0, 0, 1, &pcr };
    VkPipelineLayout pl; CK(vkCreatePipelineLayout(dev, &plci, 0, &pl));
    VkGraphicsPipelineCreateInfo gpci = { VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO, 0, 0, 2, stages, &vi, &ia, 0, &vps, &rs, &ms, 0, &cbs, 0, pl, 0, 0, 0 };
    VkPipeline pipe; CK(vkCreateGraphicsPipelines(dev, 0, 1, &gpci, 0, &pipe));

    VkCommandPoolCreateInfo cpci = { VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, 0, 0, 0 };
    VkCommandPool cp; CK(vkCreateCommandPool(dev, &cpci, 0, &cp));
    VkCommandBufferAllocateInfo cbai = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, 0, cp, VK_COMMAND_BUFFER_LEVEL_PRIMARY, 1 };
    VkCommandBuffer cb; CK(vkAllocateCommandBuffers(dev, &cbai, &cb));
    VkFenceCreateInfo fci = { VK_STRUCTURE_TYPE_FENCE_CREATE_INFO, 0, 0 };
    VkFence fence; CK(vkCreateFence(dev, &fci, 0, &fence));

    VkClearValue clear = { { { 0.05f, 0.05f, 0.1f, 1.0f } } };
    VkRenderPassBeginInfo rbi = { VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO, 0, rp, fb, { { 0, 0 }, { W, H } }, 1, &clear };

    /* warm-up frame (pipeline caches, shader JIT) */
    for (uint32_t warm = 0; warm < 3; warm++) {
        VkCommandBufferBeginInfo bi = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO };
        CK(vkBeginCommandBuffer(cb, &bi));
        vkCmdBeginRenderPass(cb, &rbi, VK_SUBPASS_CONTENTS_INLINE);
        vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
        float t0 = (float)warm;
        vkCmdPushConstants(cb, pl, VK_SHADER_STAGE_VERTEX_BIT, 0, 4, &t0);
        vkCmdDraw(cb, TRIS * 3, 1, 0, 0);
        vkCmdEndRenderPass(cb);
        CK(vkEndCommandBuffer(cb));
        VkSubmitInfo si = { VK_STRUCTURE_TYPE_SUBMIT_INFO, 0, 0, 0, 0, 1, &cb };
        CK(vkQueueSubmit(q, 1, &si, fence));
        CK(vkWaitForFences(dev, 1, &fence, VK_TRUE, UINT64_MAX));
        CK(vkResetFences(dev, 1, &fence));
    }

    double t_start = now_ms();
    for (uint32_t f = 0; f < FRAMES; f++) {
        VkCommandBufferBeginInfo bi = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO };
        CK(vkBeginCommandBuffer(cb, &bi));
        vkCmdBeginRenderPass(cb, &rbi, VK_SUBPASS_CONTENTS_INLINE);
        vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
        float t = (float)f;
        vkCmdPushConstants(cb, pl, VK_SHADER_STAGE_VERTEX_BIT, 0, 4, &t);
        vkCmdDraw(cb, TRIS * 3, 1, 0, 0);
        vkCmdEndRenderPass(cb);
        CK(vkEndCommandBuffer(cb));
        VkSubmitInfo si = { VK_STRUCTURE_TYPE_SUBMIT_INFO, 0, 0, 0, 0, 1, &cb };
        CK(vkQueueSubmit(q, 1, &si, fence));
        CK(vkWaitForFences(dev, 1, &fence, VK_TRUE, UINT64_MAX));
        CK(vkResetFences(dev, 1, &fence));
    }
    double elapsed = now_ms() - t_start;
    double fps = FRAMES * 1000.0 / elapsed;
    double mspf = elapsed / FRAMES;
    printf("render-bench %ux%u tris/frame=%u frames=%u\n", W, H, TRIS, FRAMES);
    printf("elapsed %.1f ms  FPS %.1f  frame %.3f ms  Mtris/s %.1f\n",
           elapsed, fps, mspf, TRIS * FRAMES / (elapsed / 1000.0) / 1e6);
    vkDeviceWaitIdle(dev);
    vkDestroyInstance(inst, 0);
    return 0;
}
