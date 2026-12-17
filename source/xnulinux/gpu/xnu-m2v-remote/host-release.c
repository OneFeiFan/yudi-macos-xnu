// SPDX-License-Identifier: GPL-2.0-or-later
// Direct M2V regression: the completion worker drops the last no-copy reference.
// Exercise this without a client-side hold or an intervening status query.
#define _GNU_SOURCE
#include "xnu_m2v.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#define REQUIRE(e) do { if (!(e)) { fprintf(stderr, "failed: %s\n", #e); return 1; } } while (0)

enum { N = 4096 };
static _Atomic int callbacks;
static void release_mapping(void *p, uint64_t len, void *ctx) {
    if (p != ctx || len != N || munmap(p, N)) _exit(2);
    ++callbacks;
}

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    Xm2vDevice *device = xm2v_device_open(argv[1], argv[2], argv[3]);
    REQUIRE(device);
    int backing = memfd_create("m2v-last-owner", MFD_CLOEXEC);
    REQUIRE(backing >= 0 && !ftruncate(backing, N));
    void *base = mmap(NULL, N, PROT_READ | PROT_WRITE, MAP_SHARED, backing, 0);
    unsigned char *peer = mmap(NULL, N, PROT_READ | PROT_WRITE, MAP_SHARED, backing, 0);
    close(backing);
    REQUIRE(base != MAP_FAILED && peer != MAP_FAILED);
    memset(peer, 0x47, N);
    REQUIRE(!xm2v_buffer_new_no_copy_dealloc(device, base, 0, 0, release_mapping, base));
    REQUIRE(!callbacks);
    Xm2vBuffer *b = xm2v_buffer_new_no_copy_dealloc(device, base, N, 0, release_mapping, base);
    REQUIRE(b);
    Xm2vQueue *q = xm2v_queue_new(device);
    REQUIRE(q);
    Xm2vCommandBuffer *cb = xm2v_command_buffer_new(q);
    REQUIRE(cb);
    Xm2vBlitEncoder *blit = xm2v_blit_encoder_new(cb);
    REQUIRE(blit);
    REQUIRE(xm2v_blit_encoder_fill_buffer(blit, b, 64, 512, 0xa5));
    REQUIRE(xm2v_blit_encoder_end(blit));
    REQUIRE(xm2v_command_buffer_commit(cb));
    xm2v_buffer_release(b);
    REQUIRE(xm2v_command_buffer_wait_until_completed(cb, 6000));
    xm2v_command_buffer_release(cb);
    for (int i = 0; i < N; ++i)
        REQUIRE(peer[i] == ((i >= 64 && i < 576) ? 0xa5 : 0x47));
    for (int i = 0; !callbacks && i < 1500; ++i) usleep(1000);
    REQUIRE(callbacks == 1);
    xm2v_queue_release(q);
    xm2v_device_release(device);
    REQUIRE(!munmap(peer, N));
    puts("PASS 4096 host bytes, last application reference dropped at commit, one unmap");
    return 0;
}
