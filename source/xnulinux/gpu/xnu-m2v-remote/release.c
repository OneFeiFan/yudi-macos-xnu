// SPDX-License-Identifier: GPL-2.0-or-later
// Reproduce the release-before-retire case without an Apple SDK or a shader.
#include "xnu_m2v.h"
#include <stdio.h>
#include <string.h>
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "%s failed\n", #expr); return 1; } } while (0)

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    Xm2vDevice *device = xm2v_device_open(argv[1], argv[2], argv[3]);
    CHECK(device);
    Xm2vQueue *queue = xm2v_queue_new(device);
    CHECK(queue);
    enum { N = 4096, FIRST = 64, COUNT = 512 };
    unsigned char initial[N];
    memset(initial, 0x47, N);
    Xm2vBuffer *src = xm2v_buffer_new(device, N, 0, initial);
    Xm2vBuffer *dst = xm2v_buffer_new(device, N, 0, NULL);
    CHECK(src && dst);
    unsigned char *bytes = xm2v_buffer_contents(dst);
    CHECK(bytes);
    Xm2vCommandBuffer *cb = xm2v_command_buffer_new(queue);
    CHECK(cb);
    Xm2vBlitEncoder *blit = xm2v_blit_encoder_new(cb);
    CHECK(blit);
    CHECK(xm2v_blit_encoder_fill_buffer(blit, src, FIRST, COUNT, 0xa5));
    CHECK(xm2v_blit_encoder_copy_buffer_to_buffer(blit, src, 0, dst, 0, N));
    CHECK(xm2v_blit_encoder_end(blit));
    CHECK(xm2v_command_buffer_commit(cb));
    // Previously the last reference could be dropped by the handler thread.
    xm2v_buffer_release(src);
    CHECK(xm2v_command_buffer_wait_until_completed(cb, 5000));
    for (int i = 0; i < N; ++i) CHECK(bytes[i] == (i >= FIRST && i < FIRST + COUNT ? 0xa5 : 0x47));
    xm2v_command_buffer_release(cb);
    // Drop both handles without any wait. The client drains this command
    // asynchronously and releases the host objects only after its reply.
    cb = xm2v_command_buffer_new(queue);
    CHECK(cb);
    blit = xm2v_blit_encoder_new(cb);
    CHECK(blit);
    CHECK(xm2v_blit_encoder_fill_buffer(blit, dst, 0, N, 0x31));
    CHECK(xm2v_blit_encoder_end(blit));
    CHECK(xm2v_command_buffer_commit(cb));
    xm2v_buffer_release(dst);
    xm2v_command_buffer_release(cb);
    xm2v_queue_release(queue);
    xm2v_device_release(device);
    puts("release-before-wait bytes=4096 ok");
    return 0;
}
