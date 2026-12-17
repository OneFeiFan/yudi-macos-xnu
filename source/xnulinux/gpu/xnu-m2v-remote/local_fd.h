// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef YUDI_XM2V_LOCAL_FD_H
#define YUDI_XM2V_LOCAL_FD_H
#include <limits.h>
#include <stdlib.h>
#include <sys/socket.h>

// Used only by the offline two-process harness. Neither endpoint opens a port.
static inline int xr_local_fd(void) {
    const char *s = getenv("XM2V_LOCAL_FD");
    char *end;
    if (!s || *s < '0' || *s > '9') return -1;
    long n = strtol(s, &end, 10);
    if (*end || n < 3 || n > INT_MAX) return -1;
    struct sockaddr_storage peer;
    socklen_t length = sizeof peer;
    int kind;
    if (getpeername((int)n, (struct sockaddr *)&peer, &length) || peer.ss_family != AF_UNIX) return -1;
    length = sizeof kind;
    if (getsockopt((int)n, SOL_SOCKET, SO_TYPE, &kind, &length) || kind != SOCK_STREAM) return -1;
    return (int)n;
}
#endif
