// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the renderer without an Apple SDK, a shader compiler or a display.
#include <stdio.h>
#include <string.h>
#include "xnu_m2v.h"
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%s: %s\n", #x, xm2v_last_error()); return 1; } } while (0)

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    Xm2vDevice *device = xm2v_device_open(argv[1], argv[2], argv[3]);
    CHECK(device);
    Xm2vQueue *q = xm2v_queue_new(device);
    CHECK(q);
    enum { W = 67, H = 41, PITCH = W * 4 + 12 };
    const Xm2vTextureDesc desc = { 2, 80, W, H, 1, 1, 1, 1, 16, 5 };
    Xm2vTexture *tex = xm2v_texture_new(device, &desc);
    CHECK(tex);
    for (int frame = 0; frame < 2; ++frame) {
        Xm2vCommandBuffer *cb = xm2v_command_buffer_new(q);
        CHECK(cb);
        Xm2vRenderPassDesc pass = { .color_attachment_count = 1 };
        pass.color_attachments[0] = (Xm2vRenderPassColorAttachment){
            .texture = tex, .load_action = 2, .store_action = 1,
            .clear_r = !frame, .clear_b = frame, .clear_a = 1,
        };
        Xm2vRenderEncoder *e = frame
            ? xm2v_render_encoder_new_with_target(cb, &pass, W, H, 1, 1)
            : xm2v_render_encoder_new(cb, &pass);
        CHECK(e);
        CHECK(xm2v_render_encoder_end(e));
        CHECK(xm2v_command_buffer_commit(cb));
        CHECK(xm2v_command_buffer_wait_until_scheduled(cb));
        CHECK(xm2v_command_buffer_wait_until_completed(cb, 5000));
        CHECK(xm2v_command_buffer_status(cb) == 4);
        CHECK(xm2v_command_buffer_error_code(cb) == 0);
        unsigned char pixels[H][PITCH];
        memset(pixels, 0xa5, sizeof pixels);
        CHECK(xm2v_texture_get_bytes(tex, pixels, PITCH, 0, 0, 0, 0, W, H, 1, 0, 0));
        const unsigned char bgra[4] = { frame ? 255 : 0, 0, frame ? 0 : 255, 255 };
        for (int y = 0; y < H; ++y) {
            for (int x = 0; x < W; ++x) {
                unsigned char *p = pixels[y] + 4*x;
                if (memcmp(p, bgra, 4)) {
                    fprintf(stderr, "frame %d (%d,%d) got %02x%02x%02x%02x\n", frame, x, y, p[0], p[1], p[2], p[3]);
                    return 1;
                }
            }
            for (int k = 4*W; k < PITCH; ++k) CHECK(pixels[y][k] == 0xa5);
        }
        printf("frame=%d pixels=%d bgra=%02x%02x%02x%02x padding=ok\n", frame, W*H, bgra[0], bgra[1], bgra[2], bgra[3]);
        xm2v_command_buffer_release(cb);
    }
    // The client cannot drop the source ID or its dirty bytes until commit.
    // Reuse pressure from another allocation must not replace that source.
    enum { N = 16384 + 64 };
    Xm2vBuffer *src = xm2v_buffer_new(device, N, 0, NULL);
    Xm2vBuffer *dst = xm2v_buffer_new(device, N, 0, NULL);
    CHECK(src && dst);
    unsigned char *bytes = xm2v_buffer_contents(src);
    CHECK(bytes);
    Xm2vCommandBuffer *copy = xm2v_command_buffer_new(q);
    CHECK(copy);
    Xm2vBlitEncoder *blit = xm2v_blit_encoder_new(copy);
    CHECK(blit);
    CHECK(xm2v_blit_encoder_copy_buffer_to_buffer(blit, src, 0, dst, 0, N));
    CHECK(xm2v_blit_encoder_end(blit));
    for (int i = 0; i < N; ++i) bytes[i] = (unsigned char)(i * 13 + 7);
    xm2v_buffer_did_modify_range(src, 0, N);
    xm2v_buffer_release(src);
    Xm2vBuffer *other = xm2v_buffer_new(device, N, 0, NULL);
    CHECK(other);
    CHECK(xm2v_command_buffer_commit(copy));
    CHECK(xm2v_command_buffer_wait_until_completed(copy, 5000));
    bytes = xm2v_buffer_contents(dst);
    CHECK(bytes);
    for (int i = 0; i < N; ++i) CHECK(bytes[i] == (unsigned char)(i * 13 + 7));
    printf("recorded-buffer bytes=%d released-before-commit=ok\n", N);
    xm2v_command_buffer_release(copy);
    xm2v_buffer_release(other);
    xm2v_buffer_release(dst);
    xm2v_texture_release(tex);
    xm2v_queue_release(q);
    xm2v_device_release(device);
    return 0;
}
