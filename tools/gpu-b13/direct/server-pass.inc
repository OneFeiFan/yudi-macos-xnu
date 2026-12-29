// SPDX-License-Identifier: GPL-2.0-or-later
// Experimental B13 server target. server.c owns the object table and workers,
// xnu-map.c owns the memory. Only the command decoder touches the device.
// Wait workers read terminal status after a synchronous commit.
#include "xnu_m2v.h"
#include <atomic>

struct Xm2vDevice final : Run { unsigned live{}; };
struct Xm2vQueue { Xm2vDevice *dev; };
struct Xm2vRenderEncoder { Xm2vCommandBuffer *cb; };
struct Xm2vBlitEncoder { Xm2vCommandBuffer *cb; };
struct PlaneCopy {
    Xm2vBuffer *src, *dst;
    uint64_t src_off, src_pitch, dst_off, dst_pitch, row;
    uint32_t rows;
};
struct Xm2vCommandBuffer {
    Xm2vDevice *dev;
    Xm2vRenderEncoder *open{};
    Xm2vBlitEncoder *blitter{};
    PlaneCopy copy{};
    VkViewport vp{};
    VkRect2D scissor{};
    Xm2vTexture *target{};
    Xm2vRenderPipeline *bound{};
    Xm2vTexture *textures[32]{};
    Xm2vSampler *samplers[16]{};
    float blend[4]{};
    // Retain immutable state per draw until cancellation or one final fence.
    Draw first_draws[4]{};
    Draw *draws = first_draws;
    uint32_t count{}, capacity = 4;
    float clear[4]{};
    std::atomic<uint32_t> status{0};
};

// XnuCpuMetal transmits a fixed slot span. Only slot zero may be live.
// Reject real MRT and sparse nonzero targets without renumbering outputs.
template<class Descriptor, class Active>
static bool only_color_zero(const Descriptor *s, Active active) {
    if (!s || !s->color_attachment_count ||
        s->color_attachment_count > sizeof(s->color_attachments)/sizeof(s->color_attachments[0]))
        return false;
    if (!active(s->color_attachments[0])) return false;
    for (uint32_t i = 1; i < s->color_attachment_count; ++i)
        if (active(s->color_attachments[i])) return false;
    return true;
}

extern "C" {
bool yudi_air_link(const Xm2vFunction *, const Xm2vFunction *, void *, air_pair);
bool yudi_probe_placement(const Xm2vDevice *, bool);
void yudi_probe_backing(const Xm2vBuffer *, uint64_t);
const char *xm2v_last_error(void) { return "unsupported or failed direct B13 render pass"; }
Xm2vDevice *xm2v_device_open(const char *, const char *, const char *) {
    auto *d = new (std::nothrow) Xm2vDevice{};
    if (d) {
        d->air = true;
        d->format = VK_FORMAT_B8G8R8A8_UNORM;
        if (d->open()) return d;
        delete d;
    }
    return nullptr;
}
void xm2v_device_release(Xm2vDevice *d) {
    if (d && d->live) std::_Exit(2);
    delete d;
}
size_t xm2v_device_name(const Xm2vDevice *, char *out, size_t size) {
#ifdef XR_CPU_AIR
    return snprintf(out, size, "direct B13 software test");
#else
    return snprintf(out, size, "direct B13 Turnip KGSL test");
#endif
}
uint64_t xm2v_device_max_buffer_length(const Xm2vDevice *) { return 16u << 20; }
uint32_t xm2v_device_max_viewports(const Xm2vDevice *) { return 1; }
bool xm2v_device_supports_texture_sample_count(const Xm2vDevice *, uint64_t n) { return n == 1; }
bool xm2v_device_supports_family(const Xm2vDevice *, int64_t) { return false; }
bool xm2v_device_max_threads_per_threadgroup(const Xm2vDevice *, uint64_t *) { return false; }
bool yudi_probe_placement(const Xm2vDevice *d, bool settle) {
#ifdef XR_CPU_AIR
    if (d && d->uploads) fprintf(stderr, "direct B13 sample uploads=%u\n", d->uploads);
#endif
    if (d) fprintf(stderr, "direct B13 retained=%u\n", d->live);
    return d && !settle;
}
void yudi_probe_backing(const Xm2vBuffer *b, uint64_t token) {
    if (b) fprintf(stderr, "direct B13 grant=%llu bytes=%llu\n",
                   (unsigned long long)token, (unsigned long long)b->len);
}
#ifdef XR_CPU_AIR
#define GRANT yudi_model_grant
#else
#define GRANT yudi_host_buffer_dma16
#endif
Xm2vBuffer *GRANT(Xm2vDevice *, void *, uint64_t, int, uint64_t, Xm2vDeallocatorFn, void *);
Xm2vBuffer *GRANT(Xm2vDevice *d, void *va, uint64_t len, int fd, uint64_t capacity,
                  Xm2vDeallocatorFn drop, void *ctx) {
    if (!d || !va || !len || fd < 0 || !drop || len > xm2v_device_max_buffer_length(d) ||
        capacity != ((len + 16383) & ~uint64_t(16383))) return nullptr;
    auto *b = new (std::nothrow) Xm2vBuffer{d, 1, va, len, fd, drop, ctx};
    if (b) ++d->live;
    return b;
}
#undef GRANT
void xm2v_buffer_release(Xm2vBuffer *b) {
    if (!b || --b->refs) return;
    b->drop(b->va, b->len, b->ctx);
    --b->dev->live;
    delete b;
}
Xm2vTexture *xm2v_buffer_new_iosurface_plane(Xm2vBuffer *b, const Xm2vTextureDesc *s,
                                             uint64_t offset, uint64_t pitch, bool planar) {
    if (!b || !s || offset || planar || s->texture_type != 2 || (s->pixel_format != 80 && s->pixel_format != 81) ||
        !s->width || s->width > 16384 || !s->height || s->height > 16384 ||
        s->depth != 1 || s->mipmap_level_count != 1 || s->sample_count != 1 ||
        s->array_length != 1 || s->resource_options || !(s->usage & 5) ||
        pitch > UINT32_MAX || pitch < s->width * 4 || (pitch & 3) || pitch * s->height != b->len)
        return nullptr;
    auto *t = new (std::nothrow) Xm2vTexture{b, 1, uint32_t(s->width), uint32_t(s->height), uint32_t(pitch), s->usage, s->pixel_format};
    if (t) ++b->refs;
    return t;
}
void xm2v_texture_release(Xm2vTexture *t) {
    if (!t || --t->refs) return;
    xm2v_buffer_release(t->buf);
    delete t;
}
Xm2vSampler *xm2v_sampler_new(Xm2vDevice *dev, const Xm2vSamplerDesc *s) {
    if (!dev || !s || !s->normalized_coordinates || s->min_filter>1 || s->mag_filter>1 ||
        s->mip_filter || s->max_anisotropy!=1 || s->compare_function || s->lod_min_clamp!=0 ||
        !(s->lod_max_clamp>=0)) return nullptr;
    auto address = [](uint64_t mode) {
        switch (mode) {
        case 0: return VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        case 2: return VK_SAMPLER_ADDRESS_MODE_REPEAT;
        case 3: return VK_SAMPLER_ADDRESS_MODE_MIRRORED_REPEAT;
        default: return VK_SAMPLER_ADDRESS_MODE_MAX_ENUM;
        }
    };
    VkSamplerCreateInfo ci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
    ci.magFilter=s->mag_filter ? VK_FILTER_LINEAR : VK_FILTER_NEAREST;
    ci.minFilter=s->min_filter ? VK_FILTER_LINEAR : VK_FILTER_NEAREST;
    ci.addressModeU=address(s->s_address_mode);
    ci.addressModeV=address(s->t_address_mode);
    ci.addressModeW=address(s->r_address_mode);
    if (ci.addressModeU==VK_SAMPLER_ADDRESS_MODE_MAX_ENUM ||
        ci.addressModeV==VK_SAMPLER_ADDRESS_MODE_MAX_ENUM ||
        ci.addressModeW==VK_SAMPLER_ADDRESS_MODE_MAX_ENUM) return nullptr;
    auto *sampler=new (std::nothrow) Xm2vSampler{dev,1,{}};
    if (!sampler || !dev->make_sampler(sampler->handle,ci)) {
        delete sampler;
        return nullptr;
    }
    ++dev->live;
    return sampler;
}
void xm2v_sampler_release(Xm2vSampler *s) {
    if (!s || --s->refs) return;
    s->dev->drop_sampler(s->handle);
    --s->dev->live;
    delete s;
}
bool xm2v_render_encoder_set_fragment_texture(Xm2vRenderEncoder *e, Xm2vTexture *t, uint32_t index) {
    if (!e || index>=32 || (t && t->buf->dev!=e->cb->dev)) std::_Exit(2);
    if (t) ++t->refs;
    xm2v_texture_release(e->cb->textures[index]);
    e->cb->textures[index]=t;
    return true;
}
bool xm2v_render_encoder_set_fragment_sampler(Xm2vRenderEncoder *e, Xm2vSampler *s, uint32_t index) {
    if (!e || index>=16 || (s && s->dev!=e->cb->dev)) std::_Exit(2);
    if (s) ++s->refs;
    xm2v_sampler_release(e->cb->samplers[index]);
    e->cb->samplers[index]=s;
    return true;
}

// Match metal2vulkan/src/metal/generated.rs. MTL uses bit 3 for red
// and bit 0 for alpha, independently of BGRA memory byte order.
static bool map_color(const Xm2vColorAttachmentDesc &s, VkPipelineColorBlendAttachmentState &vk) {
    if (s.pixel_format != 80 || s.write_mask > 15) return false;
    vk = {};
    const auto mask = uint32_t(s.write_mask);
    vk.colorWriteMask = (mask & 8) >> 3 | (mask & 4) >> 1 | (mask & 2) << 1 | (mask & 1) << 3;
    if (!s.blending_enabled) return true;
    constexpr VkBlendFactor factors[] = {
        VK_BLEND_FACTOR_ZERO, VK_BLEND_FACTOR_ONE,
        VK_BLEND_FACTOR_SRC_COLOR, VK_BLEND_FACTOR_ONE_MINUS_SRC_COLOR,
        VK_BLEND_FACTOR_SRC_ALPHA, VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA,
        VK_BLEND_FACTOR_DST_COLOR, VK_BLEND_FACTOR_ONE_MINUS_DST_COLOR,
        VK_BLEND_FACTOR_DST_ALPHA, VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA,
        VK_BLEND_FACTOR_SRC_ALPHA_SATURATE,
        VK_BLEND_FACTOR_CONSTANT_COLOR, VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_COLOR,
        VK_BLEND_FACTOR_CONSTANT_ALPHA, VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_ALPHA
    };
    constexpr VkBlendOp ops[] = {
        VK_BLEND_OP_ADD, VK_BLEND_OP_SUBTRACT, VK_BLEND_OP_REVERSE_SUBTRACT,
        VK_BLEND_OP_MIN, VK_BLEND_OP_MAX
    };
    constexpr size_t nf = sizeof(factors)/sizeof(*factors), no = sizeof(ops)/sizeof(*ops);
    if (s.src_rgb_blend >= nf || s.dst_rgb_blend >= nf || s.src_alpha_blend >= nf ||
        s.dst_alpha_blend >= nf || s.rgb_blend_op >= no || s.alpha_blend_op >= no)
        return false; // no dual-source fragment outputs in this profile
    vk.blendEnable = VK_TRUE;
    vk.colorBlendOp = ops[s.rgb_blend_op];
    vk.alphaBlendOp = ops[s.alpha_blend_op];
    vk.srcColorBlendFactor = factors[s.src_rgb_blend];
    vk.dstColorBlendFactor = factors[s.dst_rgb_blend];
    vk.srcAlphaBlendFactor = factors[s.src_alpha_blend];
    vk.dstAlphaBlendFactor = factors[s.dst_alpha_blend];
    return true;
}
static Xm2vRenderPipeline *take_pipeline(Xm2vDevice *d, bool ok) {
    d->drop_modules();
    auto *p = ok ? new (std::nothrow) Xm2vRenderPipeline{d, 1, d->pipeline, d->layout, d->sampled, d->texture_slot, d->sampler_slot} : nullptr;
    if (!p) d->drop_program(d->pipeline, d->layout);
    else ++d->live;
    d->pipeline = {};
    d->layout = {};
    return p;
}
Xm2vRenderPipeline *xm2v_render_pipeline_new(Xm2vDevice *d, const Xm2vRenderPipelineDesc *s) {
    struct Request {
        Xm2vDevice *dev;
        VkPipelineColorBlendAttachmentState blend;
    } request{d, {}};
    if (!d || !only_color_zero(s, [](const auto &a) { return a.pixel_format != 0; }) ||
        !map_color(s->color_attachments[0], request.blend) ||
        s->depth_attachment_pixel_format || s->stencil_attachment_pixel_format ||
        s->sample_count != 1 || s->vertex_attribute_count || s->vertex_layout_count ||
        s->vertex_linked_function_count || s->vertex_private_linked_function_count ||
        s->fragment_linked_function_count || s->fragment_private_linked_function_count)
        return nullptr;
    auto link = [](void *ctx, const air_module *v, const air_module *f) {
        auto *r = static_cast<Request *>(ctx);
        return r->dev->make_pipeline(v, f, &r->blend);
    };
    return take_pipeline(d, yudi_air_link(s->vertex_function, s->fragment_function, &request, link));
}
void xm2v_render_pipeline_release(Xm2vRenderPipeline *p) {
    if (!p || --p->refs) return;
    p->dev->drop_program(p->pipeline, p->layout);
    --p->dev->live;
    delete p;
}
Xm2vQueue *xm2v_queue_new(Xm2vDevice *d) {
    return d ? new (std::nothrow) Xm2vQueue{d} : nullptr;
}
void xm2v_queue_release(Xm2vQueue *q) { delete q; }
Xm2vCommandBuffer *xm2v_command_buffer_new(Xm2vQueue *q) {
    return q ? new (std::nothrow) Xm2vCommandBuffer{q->dev} : nullptr;
}
// Draw records have independent references. No binding may leak into
// the next Metal encoder, even when its attachment can stay on the GPU.
static void end_bindings(Xm2vCommandBuffer *c) {
    xm2v_render_pipeline_release(c->bound);
    c->bound = nullptr;
    for (auto &t : c->textures) { xm2v_texture_release(t); t=nullptr; }
    for (auto &s : c->samplers) { xm2v_sampler_release(s); s=nullptr; }
}
static void drop_pass(Xm2vCommandBuffer *c) {
    xm2v_buffer_release(c->copy.src);
    xm2v_buffer_release(c->copy.dst);
    c->copy = {};
    xm2v_texture_release(c->target);
    for (uint32_t i=0; i<c->count; ++i) {
        xm2v_buffer_release(c->draws[i].indices);
        xm2v_texture_release(c->draws[i].texture);
        xm2v_sampler_release(c->draws[i].sampler);
        xm2v_render_pipeline_release(c->draws[i].state);
    }
    if (c->draws != c->first_draws) delete[] c->draws;
    c->draws = c->first_draws;
    c->count = 0;
    c->capacity = 4;
    c->target = nullptr;
}
void xm2v_command_buffer_release(Xm2vCommandBuffer *c) {
    if (!c) return;
    if (c->open || c->blitter) std::_Exit(2);
    drop_pass(c);
    delete c;
}
Xm2vRenderEncoder *xm2v_render_encoder_new_with_target(Xm2vCommandBuffer *c,
        const Xm2vRenderPassDesc *s, uint64_t w, uint64_t h, uint64_t layers, uint64_t samples) {
    if (!c || c->status || c->open || c->blitter || c->copy.src ||
        !only_color_zero(s, [](const auto &a) { return a.texture != nullptr; }) ||
        s->depth_texture || s->stencil_texture || s->visibility_result_buffer) return nullptr;
    const auto &a = s->color_attachments[0];
    auto *t = a.texture;
    // A Store -> Load of the identical attachment within this command
    // buffer needs no intermediate copy or queue submission. A first Load
    // would require importing the prior pixels and must still be refused.
    if ((c->target ? (c->target != t || a.load_action != 1) : a.load_action != 2) ||
        t->format != 80 || !(t->usage & 4) || t->buf->dev != c->dev || a.level || a.slice ||
        a.store_action != 1 || (w && t->width != w) || (h && t->height != h) ||
        layers > 1 || samples > 1) return nullptr;
    c->open = new (std::nothrow) Xm2vRenderEncoder{c};
    if (!c->open) return nullptr;
    c->vp = {0, float(t->height), float(t->width), -float(t->height), 0, 1};
    c->scissor = {{0, 0}, {t->width, t->height}};
    memset(c->blend, 0, sizeof(c->blend));
    if (!c->target) {
        c->target = t;
        ++t->refs;
        c->clear[0] = float(a.clear_r);
        c->clear[1] = float(a.clear_g);
        c->clear[2] = float(a.clear_b);
        c->clear[3] = float(a.clear_a);
    }
    return c->open;
}
Xm2vRenderEncoder *xm2v_render_encoder_new(Xm2vCommandBuffer *c, const Xm2vRenderPassDesc *s) {
    return xm2v_render_encoder_new_with_target(c, s, 0, 0, 1, 1);
}
bool xm2v_render_encoder_set_pipeline(Xm2vRenderEncoder *enc, Xm2vRenderPipeline *p) {
    if (!enc || !p || enc->cb->dev != p->dev) std::_Exit(2);
    ++p->refs;
    xm2v_render_pipeline_release(enc->cb->bound);
    enc->cb->bound = p;
    return true;
}
bool xm2v_render_encoder_set_viewport(Xm2vRenderEncoder *e, double x, double y,
        double w, double h, double near_z, double far_z) {
    if (!e || !(x >= 0 && y >= 0 && w > 0 && h > 0 &&
            x + w <= e->cb->target->width && y + h <= e->cb->target->height &&
            near_z >= 0 && near_z <= 1 && far_z >= 0 && far_z <= 1)) std::_Exit(2);
    e->cb->vp = {float(x), float(y+h), float(w), -float(h), float(near_z), float(far_z)};
    return true;
}
bool xm2v_render_encoder_set_scissor(Xm2vRenderEncoder *e, uint64_t x, uint64_t y,
        uint64_t w, uint64_t h) {
    if (!e || x > e->cb->target->width || w > e->cb->target->width - x ||
        y > e->cb->target->height || h > e->cb->target->height - y) std::_Exit(2);
    e->cb->scissor = {{int32_t(x), int32_t(y)}, {uint32_t(w), uint32_t(h)}};
    return true;
}
bool xm2v_render_encoder_set_blend_color(Xm2vRenderEncoder *e, float r, float g, float b, float a) {
    if (!e) std::_Exit(2);
    const float color[] = {r,g,b,a};
    memcpy(e->cb->blend, color, sizeof(color));
    return true;
}
static bool encode_draw(Xm2vRenderEncoder *enc, uint64_t prim,
        uint64_t start, uint64_t count, uint64_t instances, uint64_t base,
        Xm2vBuffer *indices, VkIndexType index_type, int32_t vertex_offset) {
    if (!enc || !enc->cb->bound || prim != 3 || start > UINT32_MAX || count > UINT32_MAX ||
        instances > UINT32_MAX || base > UINT32_MAX || start+count > (1ull<<32) ||
        base+instances > (1ull<<32)) std::_Exit(2);
    if (!count || !instances) return true;
    auto *c = enc->cb;
    if (c->count == c->capacity) {
        // Bound unsubmitted command storage like one existing 16 MiB grant.
        if (c->capacity > (16u << 20) / sizeof(Draw) / 2) std::_Exit(2);
        auto *more = new (std::nothrow) Draw[c->capacity*2];
        if (!more) std::_Exit(4);
        memcpy(more, c->draws, c->count * sizeof(Draw));
        if (c->draws != c->first_draws) delete[] c->draws;
        c->draws = more;
        c->capacity *= 2;
    }
    ++c->bound->refs;
    Draw &d = c->draws[c->count++];
    d = {c->bound, c->vp, c->scissor, {}, uint32_t(start), uint32_t(count), uint32_t(instances), uint32_t(base)};
    d.indices = indices;
    d.type = index_type;
    d.vertex_offset = vertex_offset;
    if (indices) ++indices->refs;
    memcpy(d.color, c->blend, sizeof(d.color));
    if (c->bound->sampled) {
        d.texture=c->textures[c->bound->texture_slot];
        d.sampler=c->samplers[c->bound->sampler_slot];
        // Read/write aliasing needs a real feedback loop. Never sample stale target bytes.
        if (!d.texture || d.texture->format != 80 || !(d.texture->usage & 1) ||
            d.texture->buf==c->target->buf || !d.sampler)
            std::_Exit(2);
        ++d.texture->refs;
        ++d.sampler->refs;
    }
    return true;
}
bool xm2v_render_encoder_draw_primitives(Xm2vRenderEncoder *enc, uint64_t prim,
        uint64_t start, uint64_t count, uint64_t instances, uint64_t base) {
    return encode_draw(enc, prim, start, count, instances, base, nullptr, VK_INDEX_TYPE_UINT16, 0);
}
bool xm2v_render_encoder_draw_indexed_primitives(Xm2vRenderEncoder *enc, uint64_t prim,
        uint64_t count, uint64_t type, Xm2vBuffer *indices, uint64_t offset,
        uint64_t instances, int64_t vertex_offset, uint64_t base) {
    if (!enc || !indices || indices->dev != enc->cb->dev || indices == enc->cb->target->buf ||
        type > 1 || vertex_offset < INT32_MIN || vertex_offset > INT32_MAX) std::_Exit(2);
    const unsigned stride = type ? 4 : 2;
    // Check the logical grant, never its page-rounded backing or offset+count*stride.
    if (offset % stride || offset > indices->len ||
        count > (indices->len - offset) / stride) std::_Exit(2);
    return encode_draw(enc, prim, offset / stride, count, instances, base, indices,
                       type ? VK_INDEX_TYPE_UINT32 : VK_INDEX_TYPE_UINT16,
                       static_cast<int32_t>(vertex_offset));
}
bool xm2v_render_encoder_end(Xm2vRenderEncoder *enc) {
    if (!enc) std::_Exit(2);
    end_bindings(enc->cb);
    enc->cb->open = nullptr;
    delete enc;
    return true;
}
Xm2vBlitEncoder *xm2v_blit_encoder_new(Xm2vCommandBuffer *c) {
    if (!c || c->status || c->target || c->blitter || c->copy.src) return nullptr;
    c->blitter = new (std::nothrow) Xm2vBlitEncoder{c};
    return c->blitter;
}
// The shared planes are BGRA rows, not optimal-tiled images. Check the actual
// grant and every subrectangle before constructing any device copy ranges.
static uint64_t plane_offset(Xm2vTexture *t, uint64_t slice, uint64_t level, uint64_t x,
                             uint64_t y, uint64_t z, uint64_t w, uint64_t h, uint64_t depth) {
    if (!t || slice || level || z || depth != 1 || !w || !h ||
        x > t->width || w > t->width-x || y > t->height || h > t->height-y)
        std::_Exit(2);
    return y*t->pitch + 4*x;
}
static bool holds_rows(Xm2vBuffer *b, uint64_t off, uint64_t pitch, uint64_t image,
                       uint64_t row, uint64_t h) {
    if (!b || pitch < row || pitch > UINT32_MAX || ((off|pitch) & 3) || off > b->len)
        return false;
    uint64_t span = pitch*(h-1)+row;
    return span <= b->len-off && (!image || image >= span);
}
static bool record_copy(Xm2vBlitEncoder *e, Xm2vBuffer *src, uint64_t so, uint64_t sp,
        uint64_t si, Xm2vBuffer *dst, uint64_t off, uint64_t pitch, uint64_t image,
        uint64_t w, uint64_t h) {
    if (!e || e->cb->copy.src || src == dst || !holds_rows(src, so, sp, si, w*4, h) ||
        !holds_rows(dst, off, pitch, image, w*4, h) || src->dev != e->cb->dev ||
        dst->dev != e->cb->dev) std::_Exit(2);
    ++src->refs;
    ++dst->refs;
    e->cb->copy = {src, dst, so, sp, off, pitch, w*4, uint32_t(h)};
    return true;
}
bool xm2v_blit_encoder_copy_texture_to_buffer(Xm2vBlitEncoder *e, Xm2vTexture *src,
        uint64_t slice, uint64_t level, uint64_t x, uint64_t y, uint64_t z,
        uint64_t w, uint64_t h, uint64_t depth, Xm2vBuffer *dst, uint64_t off,
        uint64_t pitch, uint64_t image) {
    uint64_t so = plane_offset(src, slice, level, x, y, z, w, h, depth);
    return record_copy(e, src->buf, so, src->pitch, 0, dst, off, pitch, image, w, h);
}
bool xm2v_blit_encoder_copy_buffer_to_texture(Xm2vBlitEncoder *e, Xm2vBuffer *src,
        uint64_t off, uint64_t pitch, uint64_t image, uint64_t w, uint64_t h, uint64_t depth,
        Xm2vTexture *dst, uint64_t slice, uint64_t level, uint64_t x, uint64_t y, uint64_t z) {
    uint64_t to = plane_offset(dst, slice, level, x, y, z, w, h, depth);
    return record_copy(e, src, off, pitch, image, dst->buf, to, dst->pitch, 0, w, h);
}
bool xm2v_blit_encoder_copy_texture_to_texture(Xm2vBlitEncoder *e, Xm2vTexture *src,
        uint64_t slice, uint64_t level, uint64_t x, uint64_t y, uint64_t z, uint64_t w,
        uint64_t h, uint64_t depth, Xm2vTexture *dst, uint64_t ds, uint64_t dl,
        uint64_t dx, uint64_t dy, uint64_t dz) {
    uint64_t so = plane_offset(src, slice, level, x, y, z, w, h, depth);
    uint64_t to = plane_offset(dst, ds, dl, dx, dy, dz, w, h, depth);
    return record_copy(e, src->buf, so, src->pitch, 0, dst->buf, to, dst->pitch, 0, w, h);
}
bool xm2v_blit_encoder_end(Xm2vBlitEncoder *e) {
    if (!e || !e->cb->copy.src) std::_Exit(2);
    e->cb->blitter = nullptr;
    delete e;
    return true;
}
bool xm2v_command_buffer_commit(Xm2vCommandBuffer *c) {
    if (!c || c->status || c->open || c->blitter) std::_Exit(2);
    if (c->copy.src) {
        const auto &x = c->copy;
        if (!c->dev->blit(x.src->fd, x.src->len, x.src_off, x.src_pitch,
                          x.dst->fd, x.dst->len, x.dst_off, x.dst_pitch, x.row, x.rows))
            std::_Exit(4);
        drop_pass(c);
        c->status = 4;
        return true;
    }
    if (!c->target) std::_Exit(2);
    auto *d = c->dev;
    auto *t = c->target;
    if (!d->fit(t->width, t->height, t->pitch)) std::_Exit(4);
    memcpy(d->clear, c->clear, sizeof(d->clear));
    d->external = t->buf->fd;
    if (!d->import_output() || !d->draw(0, c->count, false, c->draws)) std::_Exit(4);
    d->retire_inputs(c->draws,c->count);
    d->release_output();
    d->rendered = true;
    drop_pass(c);
    c->status = 4;
    return true;
}
uint32_t xm2v_command_buffer_status(const Xm2vCommandBuffer *c) { return c ? c->status.load() : 5; }
bool xm2v_command_buffer_wait_until_scheduled(const Xm2vCommandBuffer *c) {
    return xm2v_command_buffer_status(c) == 4;
}
bool xm2v_command_buffer_wait_until_completed(Xm2vCommandBuffer *c, uint64_t) {
    return xm2v_command_buffer_status(c) == 4;
}
uint64_t xm2v_command_buffer_error_code(const Xm2vCommandBuffer *) { return 0; }
size_t xm2v_command_buffer_error(const Xm2vCommandBuffer *, char *out, size_t n) {
    if (out && n) *out = 0;
    return 0;
}
} // extern C
