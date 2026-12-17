// SPDX-License-Identifier: GPL-2.0-or-later
// Linux/AF_UNIX offline transport. The reply header is read exactly, without
// prefetch. A successful import is followed by one byte with one SCM_RIGHTS fd.
// Serialize both writes under wr_mu. No descriptor ever rides a command packet.
#ifndef YUDI_XM2V_SHARED_FD_H
#define YUDI_XM2V_SHARED_FD_H
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#define XR_FD_MARKER 0x59
#define XR_SEALS (F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_SEAL)

static inline int xr_shareable(uint64_t len, uint64_t opts) {
    // Exclude managed/private storage, page-aligned allocation requests, and
    // all private Metal option bits. Only ordinary shared buffers enter here.
    return opts == 0 && len && len <= (4ull << 30);
}

static inline int xr_send_descriptor(int socket_fd, int backing) {
    unsigned char marker = XR_FD_MARKER;
    struct iovec iov = { &marker, 1 };
    union { struct cmsghdr align; unsigned char bytes[CMSG_SPACE(sizeof(int))]; } control = {0};
    struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1,
        .msg_control = control.bytes, .msg_controllen = sizeof control.bytes };
    struct cmsghdr *h = CMSG_FIRSTHDR(&msg);
    h->cmsg_level = SOL_SOCKET;
    h->cmsg_type = SCM_RIGHTS;
    h->cmsg_len = CMSG_LEN(sizeof backing);
    memcpy(CMSG_DATA(h), &backing, sizeof backing);
    ssize_t sent;
    do sent = sendmsg(socket_fd, &msg, MSG_NOSIGNAL); while (sent < 0 && errno == EINTR);
    return sent == 1 ? 0 : -1;
}

static inline int xr_receive_descriptor(int socket_fd) {
    unsigned char marker = 0;
    struct iovec iov = { &marker, 1 };
    union { struct cmsghdr align; unsigned char bytes[CMSG_SPACE(2*sizeof(int))]; } control;
    struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1,
        .msg_control = control.bytes, .msg_controllen = sizeof control.bytes };
    ssize_t got;
    do got = recvmsg(socket_fd, &msg, MSG_CMSG_CLOEXEC); while (got < 0 && errno == EINTR);
    if (got != 1) return -1;
    int result = -1;
    int bad = marker != XR_FD_MARKER || (msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC));
    for (struct cmsghdr *h = CMSG_FIRSTHDR(&msg); h; h = CMSG_NXTHDR(&msg, h)) {
        if (h->cmsg_level != SOL_SOCKET || h->cmsg_type != SCM_RIGHTS) { bad = 1; continue; }
        if (h->cmsg_len != CMSG_LEN(sizeof(int))) bad = 1;
        for (size_t pos = 0; CMSG_LEN(pos + sizeof(int)) <= h->cmsg_len; pos += sizeof(int)) {
            int incoming;
            memcpy(&incoming, CMSG_DATA(h) + pos, sizeof incoming);
            if (result < 0) result = incoming;
            else { close(incoming); bad = 1; }
        }
    }
    if (bad && result >= 0) { close(result); result = -1; }
    return result;
}

static inline void *xr_map_descriptor(int backing, uint64_t len) {
    struct stat info;
    int seals = fcntl(backing, F_GET_SEALS);
    if (seals < 0 || (seals & XR_SEALS) != XR_SEALS ||
        fstat(backing, &info) || !S_ISREG(info.st_mode) || info.st_size != (off_t)len)
        return MAP_FAILED;
    return mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, backing, 0);
}
#endif
