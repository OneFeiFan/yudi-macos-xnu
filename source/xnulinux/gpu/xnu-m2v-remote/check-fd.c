// SPDX-License-Identifier: GPL-2.0-or-later
// Validate that a bad grant cannot become a mapping or leak a received fd.
#define _GNU_SOURCE
#include "shared_fd.h"
#include <stdio.h>
#include <stdlib.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); exit(1); } } while (0)

static void bad_record(int pair[2], int backing, size_t count, unsigned char marker) {
    int fds[4] = {backing, backing, backing, backing};
    union { struct cmsghdr align; unsigned char bytes[CMSG_SPACE(sizeof fds)]; } control = {0};
    struct iovec iov = { &marker, 1 };
    struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1, .msg_control = control.bytes,
                          .msg_controllen = CMSG_SPACE(count * sizeof(int)) };
    struct cmsghdr *h = CMSG_FIRSTHDR(&msg);
    h->cmsg_type = SCM_RIGHTS;
    h->cmsg_level = SOL_SOCKET;
    h->cmsg_len = CMSG_LEN(count * sizeof(int));
    memcpy(CMSG_DATA(h), fds, count * sizeof(int));
    int next = dup(backing);
    CHECK(next >= 0);
    close(next);
    CHECK(sendmsg(pair[0], &msg, MSG_NOSIGNAL) == 1);
    CHECK(xr_receive_descriptor(pair[1]) < 0);
    int reused = dup(backing);
    CHECK(reused == next);
    close(reused);
}

int main(void) {
    int pair[2];
    CHECK(!socketpair(AF_UNIX, SOCK_STREAM, 0, pair));
    int backing = memfd_create("check-yudi", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    CHECK(backing >= 0 && !ftruncate(backing, 4096));
    CHECK(xr_map_descriptor(backing, 4096) == MAP_FAILED);
    CHECK(!fcntl(backing, F_ADD_SEALS, XR_SEALS));
    CHECK(ftruncate(backing, 2048) < 0 && ftruncate(backing, 8192) < 0);
    CHECK(!xr_shareable(0, 0) && !xr_shareable(1ull << 33, 0));
    CHECK(!xr_shareable(4096, 16) && !xr_shareable(4096, 32) && !xr_shareable(4096, 1u << 24));
    bad_record(pair, backing, 1, 0);
    bad_record(pair, backing, 2, XR_FD_MARKER);
    bad_record(pair, backing, 4, XR_FD_MARKER);
    CHECK(!xr_send_descriptor(pair[0], backing));
    int copy = xr_receive_descriptor(pair[1]);
    CHECK(copy >= 0 && (fcntl(copy, F_GETFD) & FD_CLOEXEC));
    CHECK(xr_map_descriptor(copy, 8192) == MAP_FAILED);
    unsigned char *a = xr_map_descriptor(backing, 4096);
    unsigned char *b = xr_map_descriptor(copy, 4096);
    CHECK(a != MAP_FAILED && b != MAP_FAILED && a != b);
    close(copy);
    close(backing);
    a[4095] = 0x9c;
    CHECK(!munmap(a, 4096) && b[4095] == 0x9c);
    CHECK(!munmap(b, 4096));
    close(pair[0]); close(pair[1]);
    puts("PASS sealed extent, descriptor ownership, mapping lifetime and malformed grants");
}
