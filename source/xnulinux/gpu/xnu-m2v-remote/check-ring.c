// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the shared byte stream between processes without a GPU or hostcall.
#define _GNU_SOURCE
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
#include "ring.h"

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "check-ring pid=%ld line=%d: %s\n", (long)getpid(), __LINE__, #expr); \
    _exit(1); \
} } while (0)

static const uint64_t token = UINT64_C(0x13579bdf00000000);
static const size_t total = (size_t)XR_RING_BYTES * 2 + 137;

static struct xr_ring *fresh(void) {
    struct xr_ring *r = mmap(NULL, XR_RING_BYTES, PROT_READ | PROT_WRITE,
                             MAP_SHARED | MAP_ANON, -1, 0);
    CHECK(r != MAP_FAILED);
    xr_ring_init(r, token);
    CHECK(xr_ring_valid(r, token));
    CHECK(!xr_ring_valid(r, token + (UINT64_C(1) << 32)));
    return r;
}

static void finish(struct xr_ring *r, pid_t child) {
    int status;
    CHECK(waitpid(child, &status, 0) == child);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0);
    CHECK(munmap(r, XR_RING_BYTES) == 0);
}

// A short repeating pattern could miss a whole-ring skip at the wrap.
static unsigned char byte_at(size_t i) {
    return (unsigned char)(i * 37u + (i >> 8) * 11u + (i >> 16) + (i >> 24));
}

static void round_trip(void) {
    struct xr_ring *r = fresh();
    pid_t child = fork();
    CHECK(child >= 0);
    if (!child) {
        alarm(10);
        CHECK(xr_ring_valid(r, token));
        unsigned char *p = malloc(total);
        CHECK(p);
        for (size_t i = 0; i < total; ) {
            size_t n = total - i < 4093 ? total - i : 4093;
            CHECK(xr_ring_read(r, false, p + i, n));
            i += n;
        }
        for (size_t i = 0; i < total; ++i) {
            CHECK(p[i] == byte_at(i));
            p[i] ^= 0xa5;
        }
        for (size_t i = 0; i < total; ) {
            size_t n = total - i < 8191 ? total - i : 8191;
            CHECK(xr_ring_write(r, true, p + i, n));
            i += n;
        }
        free(p);
        _exit(0);
    }
    unsigned char *p = malloc(total);
    CHECK(p);
    for (size_t i = 0; i < total; ++i) p[i] = byte_at(i);
    CHECK(xr_ring_write(r, false, p, total));
    CHECK(xr_ring_read(r, true, p, total));
    for (size_t i = 0; i < total; ++i) CHECK(p[i] == (byte_at(i) ^ 0xa5));
    free(p);
    finish(r, child);
    printf("PASS ring token mismatch rejected, commands and replies %zu bytes each, chunks 4093/8191\n", total);
}

static void stop_waiter(bool writer) {
    struct xr_ring *r = fresh();
    pid_t child = fork();
    CHECK(child >= 0);
    unsigned char marker = 0x5a;
    if (!child) {
        alarm(5);
        if (writer) {
            unsigned char *p = calloc(total, 1);
            CHECK(p);
            p[0] = marker;
            CHECK(!xr_ring_write(r, true, p, total));
            free(p);
        } else {
            CHECK(xr_ring_write(r, true, &marker, 1));
            CHECK(!xr_ring_read(r, false, &marker, 1));
        }
        _exit(0);
    }
    // The first reply byte proves that the child is running. Leave the
    // commands empty or the rest of the oversized reply undrained.
    unsigned char received = 0;
    CHECK(xr_ring_read(r, true, &received, 1) && received == marker);
    usleep(50000);
    int status;
    CHECK(waitpid(child, &status, WNOHANG) == 0);
    xr_ring_stop(r);
    finish(r, child);
    printf("PASS ring stop released blocked %s\n", writer ? "writer (full)" : "reader (empty)");
}

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    alarm(20);
    round_trip();
    stop_waiter(false);
    stop_waiter(true);
    alarm(0);
    return 0;
}
