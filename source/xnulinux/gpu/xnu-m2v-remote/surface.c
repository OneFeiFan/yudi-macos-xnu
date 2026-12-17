// SPDX-License-Identifier: GPL-2.0-or-later
// Keep the original CPU mapping through both GPU clears. Completion must
// publish the new pixels there without an extra mapping or texture readback.
#include <stdio.h>
#include <string.h>
#include "xnu_m2v.h"

// The two 64x41 controls differ only in stride. Use the same backing size.
enum {
#if defined(CONTROL_PITCH)
    W = 64, H = 41, PITCH = CONTROL_PITCH,
#elif defined(TIGHT_ROWS)
    W = 64, H = 64, PITCH = 256,
#else
    W = 67, H = 41, PITCH = 320,
#endif
    ROW = 4 * W, SPAN = PITCH * H, SIZE = 16384, CANARY = 0xa5
};
_Static_assert(ROW <= PITCH && SPAN <= SIZE, "invalid test geometry");

static int inspect(const unsigned char *base, int frame) {
    const unsigned char expected[4] = {frame ? 255 : 0, 0, frame ? 0 : 255, 255};
    for (int y = 0; y < H; y++) {
        const unsigned char *row = base + y * PITCH;
        for (int x = 0; x < W; x++) {
            const unsigned char *p = row + 4 * x;
            if (memcmp(p, expected, 4)) {
                fprintf(stderr, "frame=%d x=%d y=%d got=%02x%02x%02x%02x expected=%02x%02x%02x%02x\n",
                        frame, x, y, p[0], p[1], p[2], p[3],
                        expected[0], expected[1], expected[2], expected[3]);
                return 0;
            }
        }
        for (int k = ROW; k < PITCH; k++)
            if (row[k] != CANARY) {
                fprintf(stderr, "frame=%d y=%d padding byte=%d got=%02x\n", frame, y, k, row[k]);
                return 0;
            }
    }
    for (int k = SPAN; k < SIZE; k++)
        if (base[k] != CANARY) {
            fprintf(stderr, "frame=%d tail byte=%d got=%02x\n", frame, k, base[k]);
            return 0;
        }
    printf("frame=%d pixels=%d bgra=%02x%02x%02x%02x pitch=%d padding=ok tail=ok\n",
           frame, W * H, expected[0], expected[1], expected[2], expected[3], PITCH);
    return 1;
}

#define CHECK(expr) do { if (!(expr)) { \
    const char *why = xm2v_last_error(); \
    fprintf(stderr, "%s failed: %s\n", #expr, why ? why : ""); \
    goto done; \
} } while (0)

int main(int argc, char **argv) {
    if (argc != 4) {
        fprintf(stderr, "usage: %s loader icd.json cache-dir\n", argv[0]);
        return 2;
    }
    int result = 1;
    Xm2vQueue *q = NULL;
    Xm2vBuffer *buf = NULL;
    Xm2vTexture *tex = NULL;
    Xm2vCommandBuffer *cb = NULL;
    Xm2vDevice *dev = xm2v_device_open(argv[1], argv[2], argv[3]);
    CHECK(dev);
    q = xm2v_queue_new(dev);
    CHECK(q);
    buf = xm2v_buffer_new(dev, SIZE, 0, NULL);
    CHECK(buf);
    CHECK(xm2v_buffer_length(buf) >= SIZE);
    unsigned char *base = xm2v_buffer_contents(buf);
    CHECK(base);
    memset(base, CANARY, SIZE);
    xm2v_buffer_did_modify_range(buf, 0, SIZE);
    const Xm2vTextureDesc desc = {
        .texture_type = 2, .pixel_format = 80, .width = W, .height = H, .depth = 1,
        .mipmap_level_count = 1, .sample_count = 1, .array_length = 1,
        .resource_options = 0, .usage = 5  // shared, BGRA8Unorm, shader read + render target
    };
    tex = xm2v_buffer_new_iosurface_plane(buf, &desc, 0, PITCH, false);
    CHECK(tex);
    for (int frame = 0; frame < 2; frame++) {
        cb = xm2v_command_buffer_new(q);
        CHECK(cb);
        Xm2vRenderPassDesc pass = {.color_attachment_count = 1};
        pass.color_attachments[0] = (Xm2vRenderPassColorAttachment){
            .texture = tex, .load_action = 2, .store_action = 1,
            .clear_r = !frame, .clear_b = frame, .clear_a = 1,
        };
        Xm2vRenderEncoder *enc = frame
            ? xm2v_render_encoder_new_with_target(cb, &pass, W, H, 1, 1)
            : xm2v_render_encoder_new(cb, &pass);
        CHECK(enc);
        CHECK(xm2v_render_encoder_end(enc));
        CHECK(xm2v_command_buffer_commit(cb));
        CHECK(xm2v_command_buffer_wait_until_scheduled(cb));
        CHECK(xm2v_command_buffer_wait_until_completed(cb, 5000));
        if (!inspect(base, frame)) goto done;
        CHECK(xm2v_command_buffer_status(cb) == 4);
        CHECK(xm2v_command_buffer_error_code(cb) == 0);
        xm2v_command_buffer_release(cb);
        cb = NULL;
    }
    result = 0;
done:
    if (cb) xm2v_command_buffer_release(cb);
    if (tex) xm2v_texture_release(tex);
    if (buf) xm2v_buffer_release(buf);
    if (q) xm2v_queue_release(q);
    if (dev) xm2v_device_release(dev);
    return result;
}
