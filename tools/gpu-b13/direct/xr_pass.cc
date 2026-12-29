// SPDX-License-Identifier: GPL-2.0-or-later
// In-tree Turnip experiment. Same device owner, same KGSL submission path.
// The fixed reference and AIR pass share the same submission and lifetime rules.
#include "air.h"
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
#include "tu_device.h"
#include <cstdio>
#include <cstdlib>
#include <new>
#include "vert.h"
#include "frag.h"

extern "C" int yudi_run_triangles(uint64_t offset, uint32_t count);

struct Allocation {
    VkDeviceMemory memory{};
    void *mapped{};
};

#ifdef YUDI_TU_SERVER
#include "xnu_m2v.h"
namespace direct_b13 { struct SampleImage; struct Draw; }
struct Xm2vBuffer {
    Xm2vDevice *dev;
    unsigned refs;
    void *va;
    uint64_t len;
    int fd; // borrowed until drop
    Xm2vDeallocatorFn drop;
    void *ctx;
    direct_b13::Draw *index_owner{}; // valid only between recording and retirement
};
struct Xm2vTexture { Xm2vBuffer *buf; unsigned refs; uint32_t width, height, pitch; uint64_t usage, format; direct_b13::SampleImage *active{}; };
struct Xm2vSampler { Xm2vDevice *dev; unsigned refs; VkSampler handle; };
struct Xm2vRenderPipeline {
    Xm2vDevice *dev;
    unsigned refs;
    VkPipeline pipeline;
    VkPipelineLayout layout;
    bool sampled{};
    uint32_t texture_slot{}, sampler_slot{};
};
namespace direct_b13 {
struct Draw {
    Xm2vRenderPipeline *state;
    VkViewport viewport;
    VkRect2D clip;
    float color[4];
    uint32_t first, vertices, instances, base;
    Xm2vTexture *texture{};
    Xm2vSampler *sampler{};
    VkDescriptorSet set{};
    Xm2vBuffer *indices{};
    VkIndexType type{};
    int32_t vertex_offset{};
    VkBuffer index_buffer{};
    Allocation index_memory{};
    Draw *next_import{};
};
#else
namespace {
#endif
constexpr uint32_t W = 96, H = 64;

struct Vertex { float x, y; uint8_t rgba[4]; };
static_assert(sizeof(Vertex) == 12 && offsetof(Vertex, rgba) == 8);
constexpr Vertex vertices[] = {
    {-.92f,-.70f,{255,0,0,255}}, {-.42f,-.70f,{255,0,0,255}}, {-.67f,.70f,{255,0,0,255}},
    {-.25f,-.70f,{0,255,0,255}}, { .25f,-.70f,{0,255,0,255}}, { .00f,.70f,{0,255,0,255}},
    { .42f,-.70f,{0,0,255,255}}, { .92f,-.70f,{0,0,255,255}}, { .67f,.70f,{0,0,255,255}},
};

#define CHECK(call) do { VkResult result_ = (call); if (result_ != VK_SUCCESS) { \
    fprintf(stderr, "Turnip failure %d at %s\n", int(result_), #call); return false; \
} } while (0)

#ifdef YUDI_TU_SERVER
struct SampleImage {
    VkBuffer source{};
    VkImage image{};
    VkImageView view{};
    Allocation backing{}, storage{};
};
#endif

struct Run {
    VkFormat format = VK_FORMAT_R8G8B8A8_UNORM;
    uint32_t width = W, height = H, pitch = W * 4;
    bool air = false, rendered = false, failed = false;
    int external = -1; // Borrowed, never passed directly to AllocateMemory.
    VkInstance instance{};
    VkDevice device{};
    VkQueue queue{};
    VkPhysicalDeviceMemoryProperties props{};
    const vk_device_dispatch_table *d{};
    VkBuffer vb{}, readback{};
    VkImage target{};
    VkImageView view{};
    VkShaderModule vs{}, fs{};
    VkPipelineLayout layout{};
    VkPipeline pipeline{};
    VkCommandPool pool{};
    VkFence retired{};
    Allocation vertex, pixels, color;
#ifdef YUDI_TU_SERVER
    float clear[4]{};
    VkDescriptorSetLayout sample_layout{};
    VkDescriptorPool sample_pool{};
    Draw *index_imports{};
    bool sampled{};
    uint32_t texture_slot{}, sampler_slot{};
#ifdef XR_CPU_AIR
    unsigned uploads{};
#endif
#endif

    ~Run() {
        if (device) {
            if (retired) d->DestroyFence(device, retired, nullptr);
            if (pool) d->DestroyCommandPool(device, pool, nullptr);
            if (pipeline) d->DestroyPipeline(device, pipeline, nullptr);
            if (layout) d->DestroyPipelineLayout(device, layout, nullptr);
#ifdef YUDI_TU_SERVER
            if (sample_layout) d->DestroyDescriptorSetLayout(device, sample_layout, nullptr);
#endif
            if (vs) d->DestroyShaderModule(device, vs, nullptr);
            if (fs) d->DestroyShaderModule(device, fs, nullptr);
            if (view) d->DestroyImageView(device, view, nullptr);
            if (target) d->DestroyImage(device, target, nullptr);
            if (vb) d->DestroyBuffer(device, vb, nullptr);
            release_output();
            release(vertex);
            release(color);
            tu_DestroyDevice(device, nullptr);
        }
        if (instance) tu_DestroyInstance(instance, nullptr);
    }
    void release(Allocation &a) {
        if (a.mapped) d->UnmapMemory(device, a.memory);
        if (a.memory) d->FreeMemory(device, a.memory, nullptr);
    }

    bool open() {
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName = "yudi-tu-pass";
        app.apiVersion = VK_API_VERSION_1_3;
        VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        ci.pApplicationInfo = &app;
        CHECK(tu_CreateInstance(&ci, nullptr, &instance));
        uint32_t n = 1;
        VkPhysicalDevice gpu{};
        CHECK(vk_common_EnumeratePhysicalDevices(instance, &n, &gpu));
        if (!n || !gpu) return false;
        auto *p = tu_physical_device_from_handle(gpu);
        if (!p->info || p->info->chip != A7XX || p->dev_id.gpu_id != 730) {
            fprintf(stderr, "unexpected Adreno id %u\n", p->dev_id.gpu_id);
            return false;
        }
        fprintf(stderr, "Turnip KGSL %s id=%u\n", p->name, p->dev_id.gpu_id);
        vk_common_GetPhysicalDeviceMemoryProperties(gpu, &props);
        float priority = .5f;
        VkDeviceQueueCreateInfo q{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        q.queueCount = 1;
        q.pQueuePriorities = &priority;
        VkPhysicalDeviceDynamicRenderingFeatures rendering{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DYNAMIC_RENDERING_FEATURES};
        VkPhysicalDeviceSynchronization2Features sync{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SYNCHRONIZATION_2_FEATURES};
        sync.synchronization2 = VK_TRUE;
        rendering.pNext = &sync;
        rendering.dynamicRendering = VK_TRUE;
        VkDeviceCreateInfo dc{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        const char *extensions[] = {VK_KHR_EXTERNAL_MEMORY_FD_EXTENSION_NAME,
                                    VK_EXT_EXTERNAL_MEMORY_DMA_BUF_EXTENSION_NAME};
        if (air) {
            dc.enabledExtensionCount = 2;
            dc.ppEnabledExtensionNames = extensions;
        }
        dc.pNext = &rendering;
        dc.queueCreateInfoCount = 1;
        dc.pQueueCreateInfos = &q;
        CHECK(tu_CreateDevice(gpu, &dc, nullptr, &device));
        d = &tu_device_from_handle(device)->vk.dispatch_table;
        d->GetDeviceQueue(device, 0, 0, &queue);
        return queue != VK_NULL_HANDLE;
    }

    bool allocate(Allocation &dst, const VkMemoryRequirements &req, bool cpu) {
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.allocationSize = req.size;
        VkMemoryPropertyFlags needed = cpu ?
            VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT :
            VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        for (uint32_t i = 0; i < props.memoryTypeCount; ++i) {
            if (!(req.memoryTypeBits & (1u << i)) ||
                (props.memoryTypes[i].propertyFlags & needed) != needed) continue;
            ai.memoryTypeIndex = i;
            CHECK(d->AllocateMemory(device, &ai, nullptr, &dst.memory));
            if (cpu) CHECK(d->MapMemory(device, dst.memory, 0, req.size, 0, &dst.mapped));
            return true;
        }
        return false;
    }

    bool buffer(VkBuffer &b, Allocation &a, uint64_t size, VkBufferUsageFlags usage) {
        VkBufferCreateInfo info{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        info.size = size;
        info.usage = usage;
        CHECK(d->CreateBuffer(device, &info, nullptr, &b));
        VkMemoryRequirements req{};
        d->GetBufferMemoryRequirements(device, b, &req);
        if (!allocate(a, req, true)) return false;
        CHECK(d->BindBufferMemory(device, b, a.memory, 0));
        return true;
    }

    void release_output() {
        if (readback) d->DestroyBuffer(device, readback, nullptr);
        release(pixels);
        readback = {};
        pixels = {};
        external = -1;
    }

    bool import_output() {
        return import_plane(external, uint64_t(pitch) * height, false, readback, pixels);
    }

    bool import_plane(int fd, uint64_t size, bool source, VkBuffer &plane, Allocation &backing, bool index = false) {
        constexpr auto type = VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT;
        VkExternalMemoryBufferCreateInfo ext{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO};
        ext.handleTypes = type;
        VkBufferCreateInfo buf{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        buf.pNext = &ext;
        buf.size = size;
        buf.usage = index ? VK_BUFFER_USAGE_INDEX_BUFFER_BIT :
                    source ? VK_BUFFER_USAGE_TRANSFER_SRC_BIT : VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        CHECK(d->CreateBuffer(device, &buf, nullptr, &plane));
        VkMemoryRequirements req{};
        d->GetBufferMemoryRequirements(device, plane, &req);
        struct stat st{};
        if (fstat(fd, &st) || st.st_size <= 0 || uint64_t(st.st_size) < req.size ||
            uint64_t(st.st_size) != ((buf.size + 16383) & ~uint64_t(16383))) return false;
        VkMemoryFdPropertiesKHR info{VK_STRUCTURE_TYPE_MEMORY_FD_PROPERTIES_KHR};
        CHECK(tu_GetMemoryFdPropertiesKHR(device, type, fd, &info));
        const unsigned bits = info.memoryTypeBits & req.memoryTypeBits;
        if (!bits) return false;
        VkImportMemoryFdInfoKHR import_fd{VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR};
        import_fd.handleType = type;
        import_fd.fd = fcntl(fd, F_DUPFD_CLOEXEC, 3);
        if (import_fd.fd < 0) return false;
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.pNext = &import_fd;
        ai.allocationSize = st.st_size;
        ai.memoryTypeIndex = __builtin_ctz(bits);
        // KGSL takes ownership of the fd only on successful import.
        VkResult result = d->AllocateMemory(device, &ai, nullptr, &backing.memory);
        if (result != VK_SUCCESS) close(import_fd.fd);
        CHECK(result);
        CHECK(d->BindBufferMemory(device, plane, backing.memory, 0));
        return true;
    }

    bool setup() {
        if (!air) {
            if (!buffer(vb, vertex, sizeof(vertices), VK_BUFFER_USAGE_VERTEX_BUFFER_BIT) ||
                !buffer(readback, pixels, 4 * W * H, VK_BUFFER_USAGE_TRANSFER_DST_BIT))
                return false;
            memcpy(vertex.mapped, vertices, sizeof(vertices));
            memset(pixels.mapped, 0xa5, 4 * W * H);
        }
        VkImageCreateInfo im{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        im.imageType = VK_IMAGE_TYPE_2D;
        im.format = format;
        im.extent = {width, height, 1};
        im.mipLevels = im.arrayLayers = 1;
        im.samples = VK_SAMPLE_COUNT_1_BIT;
        im.usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
        CHECK(d->CreateImage(device, &im, nullptr, &target));
        VkMemoryRequirements req{};
        d->GetImageMemoryRequirements(device, target, &req);
        if (!allocate(color, req, false)) return false;
        CHECK(d->BindImageMemory(device, target, color.memory, 0));
        VkImageViewCreateInfo iv{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        iv.image = target;
        iv.viewType = VK_IMAGE_VIEW_TYPE_2D;
        iv.format = format;
        iv.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        CHECK(d->CreateImageView(device, &iv, nullptr, &view));
        return commands();
    }

    bool commands() {
        if (pool) return true; // resizing a completed target keeps the queue and fence
        VkCommandPoolCreateInfo pc{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        CHECK(d->CreateCommandPool(device, &pc, nullptr, &pool));
        VkFenceCreateInfo fc{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        CHECK(d->CreateFence(device, &fc, nullptr, &retired));
        return true;
    }

    bool make_pipeline(const air_module *v = nullptr, const air_module *f = nullptr,
                       const VkPipelineColorBlendAttachmentState *attachment = nullptr) {
        if (air != bool(v) || bool(v) != bool(f)) return false;
        VkShaderModuleCreateInfo shader{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        shader.pCode = v ? v->words : vert;
        shader.codeSize = v ? v->count * sizeof(uint32_t) : sizeof(vert);
        CHECK(d->CreateShaderModule(device, &shader, nullptr, &vs));
        shader.pCode = f ? f->words : frag;
        shader.codeSize = f ? f->count * sizeof(uint32_t) : sizeof(frag);
        CHECK(d->CreateShaderModule(device, &shader, nullptr, &fs));
        VkPipelineShaderStageCreateInfo stages[2] = {};
        for (auto &s : stages) {
            s.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
            s.pName = "main";
        }
        if (v) {
            stages[0].pName = v->entry;
            stages[1].pName = f->entry;
        }
        stages[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
        stages[0].module = vs;
        stages[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
        stages[1].module = fs;
        VkPipelineLayoutCreateInfo li{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
#ifdef YUDI_TU_SERVER
        sampled = f && f->combined;
        if (sampled) {
            if (f->combined != 1 || f->texture_slot >= 32 || f->sampler_slot >= 16) return false;
            texture_slot = f->texture_slot;
            sampler_slot = f->sampler_slot;
            if (!sample_layout) {
                VkDescriptorSetLayoutBinding binding{0,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                                                     1,VK_SHADER_STAGE_FRAGMENT_BIT,nullptr};
                VkDescriptorSetLayoutCreateInfo ci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
                ci.bindingCount = 1;
                ci.pBindings = &binding;
                CHECK(d->CreateDescriptorSetLayout(device, &ci, nullptr, &sample_layout));
            }
            li.setLayoutCount = 1;
            li.pSetLayouts = &sample_layout;
        }
#endif
        CHECK(d->CreatePipelineLayout(device, &li, nullptr, &layout));
        VkVertexInputBindingDescription binding{0, sizeof(Vertex), VK_VERTEX_INPUT_RATE_VERTEX};
        VkVertexInputAttributeDescription attrs[2] = {
            {0, 0, VK_FORMAT_R32G32_SFLOAT, 0}, {1, 0, format, 8}};
        VkPipelineVertexInputStateCreateInfo input{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        input.vertexBindingDescriptionCount = v ? 0 : 1;
        input.pVertexBindingDescriptions = &binding;
        input.vertexAttributeDescriptionCount = v ? 0 : 2;
        input.pVertexAttributeDescriptions = attrs;
        VkPipelineInputAssemblyStateCreateInfo assembly{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        assembly.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
        // Metal NDC +Y points up. Keep the original GLSL oracle unchanged.
        VkViewport vp{0, v ? float(height) : 0.0f, float(width),
                      v ? -float(height) : float(height), 0, 1};
        VkRect2D scissor{{0, 0}, {width, height}};
        VkPipelineViewportStateCreateInfo viewport{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        viewport.viewportCount = viewport.scissorCount = 1;
        viewport.pViewports = &vp;
        viewport.pScissors = &scissor;
        VkPipelineRasterizationStateCreateInfo raster{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        raster.lineWidth = 1;
        VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
        VkPipelineColorBlendAttachmentState blend{};
        blend.colorWriteMask = 15;
        VkPipelineColorBlendStateCreateInfo cb{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
        cb.attachmentCount = 1;
        cb.pAttachments = attachment ? attachment : &blend;
        VkPipelineRenderingCreateInfo render{VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO};
        render.colorAttachmentCount = 1;
        render.pColorAttachmentFormats = &format;
        VkGraphicsPipelineCreateInfo gi{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        gi.pNext = &render;
#ifdef YUDI_TU_SERVER
        VkDynamicState states[] = { VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR,
                                    VK_DYNAMIC_STATE_BLEND_CONSTANTS };
        VkPipelineDynamicStateCreateInfo dynamic{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
        dynamic.dynamicStateCount = 3;
        dynamic.pDynamicStates = states;
        if (air) gi.pDynamicState = &dynamic;
#endif
        gi.stageCount = 2;
        gi.pStages = stages;
        gi.pVertexInputState = &input;
        gi.pInputAssemblyState = &assembly;
        gi.pViewportState = &viewport;
        gi.pRasterizationState = &raster;
        gi.pMultisampleState = &ms;
        gi.pColorBlendState = &cb;
        gi.layout = layout;
        CHECK(d->CreateGraphicsPipelines(device, VK_NULL_HANDLE, 1, &gi, nullptr, &pipeline));
        return true;
    }

    void transition(VkCommandBuffer cmd, bool first, bool again) {
        VkImageMemoryBarrier2 b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2};
        b.srcStageMask = first ? (again ? VK_PIPELINE_STAGE_2_TRANSFER_BIT :
            VK_PIPELINE_STAGE_2_NONE) : VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT;
        b.dstStageMask = first ? VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT :
                                 VK_PIPELINE_STAGE_2_TRANSFER_BIT;
        b.srcAccessMask = first ? (again ? VK_ACCESS_2_TRANSFER_READ_BIT : 0) :
                                  VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT;
        b.dstAccessMask = first ? VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT : VK_ACCESS_2_TRANSFER_READ_BIT;
        b.oldLayout = first ? (again ? VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL : VK_IMAGE_LAYOUT_UNDEFINED)
                            : VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        b.newLayout = first ? VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL : VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        b.image = target;
        b.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        VkDependencyInfo dep{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        dep.imageMemoryBarrierCount = 1;
        dep.pImageMemoryBarriers = &b;
        tu_CmdPipelineBarrier2(cmd, &dep);
    }

    void transfer_ownership(VkCommandBuffer cmd, bool acquire, VkBuffer buffer, bool source,
                            bool index = false) {
        auto stage = index ? VK_PIPELINE_STAGE_2_INDEX_INPUT_BIT : VK_PIPELINE_STAGE_2_TRANSFER_BIT;
        auto access = index ? VK_ACCESS_2_INDEX_READ_BIT :
                      source ? VK_ACCESS_2_TRANSFER_READ_BIT : VK_ACCESS_2_TRANSFER_WRITE_BIT;
        VkBufferMemoryBarrier2 b{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER_2};
        b.srcQueueFamilyIndex = acquire ? VK_QUEUE_FAMILY_EXTERNAL : 0;
        b.dstQueueFamilyIndex = acquire ? 0 : VK_QUEUE_FAMILY_EXTERNAL;
        b.srcStageMask = acquire ? VK_PIPELINE_STAGE_2_NONE : stage;
        b.srcAccessMask = acquire ? 0 : access;
        b.dstStageMask = acquire ? stage : VK_PIPELINE_STAGE_2_NONE;
        b.dstAccessMask = acquire ? access : 0;
        b.buffer = buffer;
        b.size = VK_WHOLE_SIZE;
        VkDependencyInfo dep{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        dep.bufferMemoryBarrierCount = 1;
        dep.pBufferMemoryBarriers = &b;
        tu_CmdPipelineBarrier2(cmd, &dep);
    }

    bool begin_commands(VkCommandBuffer &cmd) {
        VkCommandBufferAllocateInfo alloc{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        alloc.commandPool = pool;
        alloc.commandBufferCount = 1;
        alloc.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        CHECK(d->AllocateCommandBuffers(device, &alloc, &cmd));
        VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        CHECK(d->BeginCommandBuffer(cmd, &begin));
        return true;
    }

    bool draw(uint64_t offset, uint32_t count, bool merged
#ifdef YUDI_TU_SERVER
              , Draw *draws = nullptr
#endif
              ) {
        VkCommandBuffer cmd{};
        if (!begin_commands(cmd)) return false;
#ifdef YUDI_TU_SERVER
        if (draws && !prepare_samples(cmd, draws, count)) return false;
        // Do not keep pointers into a growable draw array while encoding.
        // It is stable only here, when all encoders have already closed.
        for (uint32_t i=0; draws && i<count; ++i) {
            Draw &x=draws[i];
            auto *buf=x.indices;
            if (!buf || buf->index_owner) continue;
            if (!import_plane(buf->fd, buf->len, true, x.index_buffer, x.index_memory, true))
                return false;
            transfer_ownership(cmd, true, x.index_buffer, true, true);
            buf->index_owner=&x;
            x.next_import=index_imports;
            index_imports=&x;
        }
#endif
        transition(cmd, true, merged || rendered);
        VkRenderingAttachmentInfo attachment{VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO};
        attachment.imageView = view;
        attachment.imageLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        attachment.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
        attachment.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        attachment.clearValue.color.float32[3] = 1.0f;
#ifdef YUDI_TU_SERVER
        if (air) memcpy(attachment.clearValue.color.float32, clear, sizeof(clear));
#endif
        VkRenderingInfo ri{VK_STRUCTURE_TYPE_RENDERING_INFO};
        ri.renderArea.extent = {width, height};
        ri.layerCount = ri.colorAttachmentCount = 1;
        ri.pColorAttachments = &attachment;
        tu_CmdBeginRendering<A7XX>(cmd, &ri);
        if (pipeline) tu_CmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, pipeline);
        if (external >= 0) {
#ifdef YUDI_TU_SERVER
            // Preserve Metal draw order, vertex_id, instance_id and all per-draw
            // state. Rebinding is redundant only while this same pass is open.
            const Draw *prev = nullptr;
            for (uint32_t i = 0; i < count; ++i) {
                const auto &next = draws[i];
                if (!prev || prev->state != next.state)
                    tu_CmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, next.state->pipeline);
                if (!prev || memcmp(&prev->viewport, &next.viewport, sizeof(next.viewport)))
                    d->CmdSetViewport(cmd, 0, 1, &next.viewport);
                if (!prev || memcmp(&prev->clip, &next.clip, sizeof(next.clip)))
                    d->CmdSetScissor(cmd, 0, 1, &next.clip);
                if (!prev || memcmp(prev->color, next.color, sizeof(next.color)))
                    d->CmdSetBlendConstants(cmd, next.color);
                if (next.set && (!prev || prev->set != next.set || prev->state != next.state))
                    d->CmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, next.state->layout,
                                             0, 1, &next.set, 0, nullptr);
                if (next.indices) {
                    if (!prev || prev->indices != next.indices || prev->type != next.type) {
                        auto ib = next.indices->index_owner->index_buffer;
#ifdef XR_CPU_AIR
                        vkCmdBindIndexBuffer(cmd, ib, 0, next.type);
#else
                        tu_CmdBindIndexBuffer2KHR<A7XX>(cmd, ib, 0, VK_WHOLE_SIZE, next.type);
#endif
                    }
                    tu_CmdDrawIndexed<A7XX>(cmd, next.vertices, next.instances, next.first,
                                             next.vertex_offset, next.base);
                } else {
                    tu_CmdDraw<A7XX>(cmd, next.vertices, next.instances, next.first, next.base);
                }
                prev = &next;
            }
#else
            if (count) tu_CmdDraw<A7XX>(cmd, count, 1, 0, 0);
#endif
        } else if (merged) {
            tu_CmdBindVertexBuffers2(cmd, 0, 1, &vb, &offset, nullptr, nullptr);
            tu_CmdDraw<A7XX>(cmd, count, 1, 0, 0);
        } else {
            // Independent oracle for the three original operations.
            for (unsigned i = 0; i < 3; ++i) {
                VkDeviceSize base = i == 2 ? 6 * sizeof(Vertex) : 0;
                tu_CmdBindVertexBuffers2(cmd, 0, 1, &vb, &base, nullptr, nullptr);
                tu_CmdDraw<A7XX>(cmd, 3, 1, i == 1 ? 3 : 0, 0);
            }
        }
        d->CmdEndRendering(cmd);
#ifdef YUDI_TU_SERVER
        for (Draw *x=index_imports; x; x=x->next_import) {
            transfer_ownership(cmd, false, x->index_buffer, true, true);
        }
#endif
        transition(cmd, false, merged);
        VkBufferImageCopy2 copy{VK_STRUCTURE_TYPE_BUFFER_IMAGE_COPY_2};
        copy.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        copy.imageExtent = {width, height, 1};
        copy.bufferRowLength = pitch / 4;
        if (external >= 0) transfer_ownership(cmd, true, readback, false);
        VkCopyImageToBufferInfo2 read{VK_STRUCTURE_TYPE_COPY_IMAGE_TO_BUFFER_INFO_2};
        read.srcImage = target;
        read.srcImageLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        read.dstBuffer = readback;
        read.regionCount = 1;
        read.pRegions = &copy;
        tu_CmdCopyImageToBuffer2<A7XX>(cmd, &read);
        if (external >= 0) transfer_ownership(cmd, false, readback, false);
        return finish_commands(cmd);
    }

    bool finish_commands(VkCommandBuffer cmd) {
        VkMemoryBarrier2 host{VK_STRUCTURE_TYPE_MEMORY_BARRIER_2};
        host.srcStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT;
        host.srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
        host.dstStageMask = VK_PIPELINE_STAGE_2_HOST_BIT;
        host.dstAccessMask = VK_ACCESS_2_HOST_READ_BIT;
        VkDependencyInfo dep{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        dep.memoryBarrierCount = 1;
        dep.pMemoryBarriers = &host;
        tu_CmdPipelineBarrier2(cmd, &dep);
        CHECK(d->EndCommandBuffer(cmd));
        // Use Mesa's common queue so Turnip keeps its normal KGSL ownership,
        // ordering and fence handling, without re-packing legacy VkSubmitInfo.
        VkCommandBufferSubmitInfo bufferInfo{VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO};
        bufferInfo.commandBuffer = cmd;
        bufferInfo.deviceMask = 1;
        VkSubmitInfo2 si{VK_STRUCTURE_TYPE_SUBMIT_INFO_2};
        si.commandBufferInfoCount = 1;
        si.pCommandBufferInfos = &bufferInfo;
        VkResult submitted = vk_common_QueueSubmit2(queue, 1, &si, retired);
        if (submitted != VK_SUCCESS && external >= 0) {
            fprintf(stderr, "KGSL submit failed (%d), withholding retirement\n", int(submitted));
            std::_Exit(4);
        }
        CHECK(submitted);
        VkResult wait = d->WaitForFences(device, 1, &retired, VK_TRUE, 5000000000ull);
        if (wait != VK_SUCCESS) {
            // No grant acknowledgement or reuse on uncertain completion.
            fprintf(stderr, "KGSL completion failed (%d), no retry\n", int(wait));
            std::_Exit(4);
        }
        CHECK(d->ResetFences(device, 1, &retired));
        d->FreeCommandBuffers(device, pool, 1, &cmd);
        return true;
    }

#ifdef YUDI_TU_SERVER
    bool make_sampler(VkSampler &result, const VkSamplerCreateInfo &ci) {
        CHECK(d->CreateSampler(device, &ci, nullptr, &result));
        return true;
    }
    void drop_sampler(VkSampler sampler) { d->DestroySampler(device,sampler,nullptr); }

    bool stage_input(VkCommandBuffer cmd, Xm2vTexture *t) {
        // A B13 grant is a strided buffer. Never interpret it as an optimal
        // image or alias it while its external owner still holds the queue.
        auto *s = new (std::nothrow) SampleImage{};
        if (!s) return false;
        t->active = s;
        if (!import_plane(t->buf->fd, t->buf->len, true, s->source, s->backing)) return false;
        VkImageCreateInfo im{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        im.imageType = VK_IMAGE_TYPE_2D;
        im.format = t->format == 81 ? VK_FORMAT_B8G8R8A8_SRGB : VK_FORMAT_B8G8R8A8_UNORM;
        im.extent = {t->width, t->height, 1};
        im.mipLevels = im.arrayLayers = 1;
        im.samples = VK_SAMPLE_COUNT_1_BIT;
        im.usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        CHECK(d->CreateImage(device,&im,nullptr,&s->image));
        VkMemoryRequirements req{};
        d->GetImageMemoryRequirements(device,s->image,&req);
        if (!allocate(s->storage,req,false)) return false;
        CHECK(d->BindImageMemory(device,s->image,s->storage.memory,0));
        VkImageViewCreateInfo view_info{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        view_info.image = s->image;
        view_info.viewType = VK_IMAGE_VIEW_TYPE_2D;
        view_info.format = im.format;
        view_info.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1};
        CHECK(d->CreateImageView(device,&view_info,nullptr,&s->view));
        transfer_ownership(cmd, true, s->source, true);
        VkImageMemoryBarrier2 barrier{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2};
        barrier.image = s->image;
        barrier.srcQueueFamilyIndex = barrier.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        barrier.subresourceRange = view_info.subresourceRange;
        barrier.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        barrier.dstStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT;
        barrier.dstAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
        VkDependencyInfo dep{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        dep.imageMemoryBarrierCount = 1;
        dep.pImageMemoryBarriers = &barrier;
        tu_CmdPipelineBarrier2(cmd,&dep);
        VkBufferImageCopy2 region{VK_STRUCTURE_TYPE_BUFFER_IMAGE_COPY_2};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
        region.imageExtent = im.extent;
        region.bufferRowLength = t->pitch/4;
        VkCopyBufferToImageInfo2 copy{VK_STRUCTURE_TYPE_COPY_BUFFER_TO_IMAGE_INFO_2};
        copy.srcBuffer = s->source;
        copy.dstImage = s->image;
        copy.dstImageLayout = barrier.newLayout;
        copy.regionCount = 1;
        copy.pRegions = &region;
        tu_CmdCopyBufferToImage2<A7XX>(cmd,&copy);
        transfer_ownership(cmd, false, s->source, true);
        barrier.oldLayout = barrier.newLayout;
        barrier.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        barrier.srcStageMask = barrier.dstStageMask;
        barrier.srcAccessMask = barrier.dstAccessMask;
        barrier.dstStageMask = VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT;
        barrier.dstAccessMask = VK_ACCESS_2_SHADER_SAMPLED_READ_BIT;
        tu_CmdPipelineBarrier2(cmd,&dep);
#ifdef XR_CPU_AIR
        ++uploads;
#endif
        return true;
    }

    bool prepare_samples(VkCommandBuffer cmd, Draw *draws, uint32_t count) {
        uint32_t needed=0;
        for (uint32_t i=0;i<count;++i)
            if (draws[i].texture && (!i || draws[i-1].texture!=draws[i].texture ||
                draws[i-1].sampler!=draws[i].sampler)) ++needed;
        if (!needed) return true;
        VkDescriptorPoolSize size{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,needed};
        VkDescriptorPoolCreateInfo ci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        ci.maxSets=needed;
        ci.poolSizeCount=1;
        ci.pPoolSizes=&size;
        CHECK(d->CreateDescriptorPool(device,&ci,nullptr,&sample_pool));
        for (uint32_t i=0;i<count;++i) {
            auto &draw=draws[i];
            auto *t=draw.texture;
            if (!t) continue;
            if (i && draws[i-1].texture==t && draws[i-1].sampler==draw.sampler) {
                draw.set=draws[i-1].set;
                continue;
            }
            if (!t->active && !stage_input(cmd,t)) return false;
            VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
            ai.descriptorPool=sample_pool;
            ai.descriptorSetCount=1;
            ai.pSetLayouts=&sample_layout;
            CHECK(d->AllocateDescriptorSets(device,&ai,&draw.set));
            VkDescriptorImageInfo image{draw.sampler->handle,t->active->view,VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
            VkWriteDescriptorSet w{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
            w.dstSet=draw.set;
            w.descriptorType=size.type;
            w.descriptorCount=1;
            w.pImageInfo=&image;
            d->UpdateDescriptorSets(device,1,&w,0,nullptr);
        }
        return true;
    }

    void retire_inputs(Draw *draws, uint32_t count) {
        while (index_imports) {
            Draw *x=index_imports;
            index_imports=x->next_import;
            x->indices->index_owner=nullptr;
            d->DestroyBuffer(device,x->index_buffer,nullptr);
            release(x->index_memory);
        }
        if (!sample_pool) return;
        d->DestroyDescriptorPool(device,sample_pool,nullptr);
        sample_pool={};
        for (uint32_t i=0;i<count;++i) {
            auto *t=draws[i].texture;
            if (!t || !t->active) continue;
            auto *s=t->active;
            d->DestroyImageView(device,s->view,nullptr);
            d->DestroyImage(device,s->image,nullptr);
            d->DestroyBuffer(device,s->source,nullptr);
            release(s->storage);
            release(s->backing);
            delete s;
            t->active=nullptr;
        }
    }

    // Single shared-memory blit. Do not detour through an image or CPU rows.
    bool blit(int src_fd, uint64_t src_len, uint64_t src_off, uint64_t src_pitch,
              int dst_fd, uint64_t dst_len, uint64_t dst_off, uint64_t dst_pitch,
              uint64_t bytes, uint32_t rows) {
        VkBuffer source{};
        Allocation input{};
        external = dst_fd;
        VkCommandBuffer cmd{};
        if (!commands() || !import_plane(src_fd, src_len, true, source, input) ||
            !import_plane(dst_fd, dst_len, false, readback, pixels) || !begin_commands(cmd))
            return false; // terminal failure, caller withholds retirement
        transfer_ownership(cmd, true, source, true);
        transfer_ownership(cmd, true, readback, false);
        if (src_pitch == bytes && dst_pitch == bytes) {
            bytes *= rows;
            rows = 1;
        }
        VkBufferCopy2 ranges[32]{};
        VkCopyBufferInfo2 copy{VK_STRUCTURE_TYPE_COPY_BUFFER_INFO_2};
        copy.srcBuffer = source;
        copy.dstBuffer = readback;
        copy.pRegions = ranges;
        while (rows) {
            copy.regionCount = rows < 32 ? rows : 32;
            for (uint32_t i = 0; i < copy.regionCount; ++i) {
                ranges[i] = {VK_STRUCTURE_TYPE_BUFFER_COPY_2, nullptr, src_off, dst_off, bytes};
                src_off += src_pitch;
                dst_off += dst_pitch;
            }
            tu_CmdCopyBuffer2<A7XX>(cmd, &copy);
            rows -= copy.regionCount;
        }
        transfer_ownership(cmd, false, source, true);
        transfer_ownership(cmd, false, readback, false);
        if (!finish_commands(cmd)) return false;
        d->DestroyBuffer(device, source, nullptr);
        release(input);
        release_output();
        return true;
    }

    bool fit(uint32_t w, uint32_t h, uint32_t stride) {
        pitch = stride;
        if (target && width == w && height == h) return true;
        // The serial decoder cannot resize an in-flight surface. Every draw
        // waits for retirement before another pass can reuse this attachment.
        if (view) d->DestroyImageView(device, view, nullptr);
        if (target) d->DestroyImage(device, target, nullptr);
        release(color);
        color = {};
        view = {};
        target = {};
        rendered = false;
        width = w;
        height = h;
        return setup();
    }
    void drop_modules() {
        if (vs) d->DestroyShaderModule(device, vs, nullptr);
        if (fs) d->DestroyShaderModule(device, fs, nullptr);
        vs = fs = {};
    }
    void drop_program(VkPipeline p, VkPipelineLayout l) {
        if (p) d->DestroyPipeline(device, p, nullptr);
        if (l) d->DestroyPipelineLayout(device, l, nullptr);
    }
#endif
    bool compare(uint64_t offset, uint32_t count) {
        if (count != 9 || offset || !draw(0, 0, false)) return false;
        uint8_t reference[W * H * 4];
        memcpy(reference, pixels.mapped, sizeof(reference));
        const uint8_t colors[][4] = {
            {255,0,0,255}, {0,255,0,255}, {0,0,255,255}, {0,0,0,255}
        };
        const unsigned at[] = {32 * W + 16, 32 * W + 48, 32 * W + 80, 0};
        for (unsigned i = 0; i < 4; ++i)
            if (memcmp(reference + at[i] * 4, colors[i], 4)) {
                fprintf(stderr, "bad reference pixel %u\n", at[i]);
                return false;
            }
        memset(pixels.mapped, 0x5a, sizeof(reference));
        if (!draw(offset, count, true)) return false;
        for (unsigned i = 0; i < sizeof(reference); ++i)
            if (reference[i] != static_cast<uint8_t *>(pixels.mapped)[i]) {
                fprintf(stderr, "pixel mismatch x=%u y=%u channel=%u\n", i/4%W, i/4/W, i%4);
                return false;
            }
        printf("Adreno 730 KGSL: 3 -> 1 draw, 2 completed submissions, %u pixels equal\n", W * H);
        return true;
    }
};
} // namespace
#ifdef YUDI_TU_SERVER
using namespace direct_b13;
#endif

extern "C" int yudi_run_triangles(uint64_t offset, uint32_t count)
{
    Run r;
    return r.open() && r.setup() && r.make_pipeline() && r.compare(offset, count) ? 0 : 1;
}

#ifdef YUDI_TU_SERVER
#include "server-pass.inc"
#else
struct yudi_tu_pass final : Run {};

extern "C" yudi_tu_pass *yudi_tu_prepare(uint32_t width, uint32_t height, uint32_t pitch,
                                         const air_source *vs, const air_source *fs)
{
    if (!width || !height || width > 16384 || height > 16384 ||
        pitch < width * 4 || (pitch & 3) || uint64_t(pitch) * height > (16u << 20)) return nullptr;
    auto *r = new (std::nothrow) yudi_tu_pass{};
    if (!r) return nullptr;
    r->air = true;
    r->width = width;
    r->height = height;
    r->pitch = pitch;
    r->format = VK_FORMAT_B8G8R8A8_UNORM;
    auto consume = [](void *ctx, const air_module *v, const air_module *f) {
        auto &run = *static_cast<yudi_tu_pass *>(ctx);
        return run.open() && run.setup() && run.make_pipeline(v, f);
    };
    if (!yudi_air_compile(vs, fs, r, consume)) {
        delete r;
        return nullptr;
    }
    // The pipeline owns the compiled code. Keep only the executable and
    // private drawing resources between grants.
    r->d->DestroyShaderModule(r->device, r->vs, nullptr);
    r->d->DestroyShaderModule(r->device, r->fs, nullptr);
    r->vs = r->fs = {};
    return r;
}

extern "C" bool yudi_tu_surface(yudi_tu_pass *r, int fd)
{
    if (!r || r->failed || fd < 0 || r->external >= 0) return false;
    r->external = fd;
    const bool complete = r->import_output() && r->draw(0, 3, false);
    r->release_output();
    r->failed = !complete;
    r->rendered = complete;
    return complete;
}

extern "C" void yudi_tu_release(yudi_tu_pass *r)
{
    delete r;
}
#endif
