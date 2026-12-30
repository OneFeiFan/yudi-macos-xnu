// SPDX-License-Identifier: MIT
// One guest address for the shared Android folder: NFS and its small help
// page. libslirp connects each stream to a private socket, so the folder works
// without Wi-Fi and nothing on the wireless network can reach it.
#pragma once
#include <arpa/inet.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifndef SHARE_DIR
#define SHARE_DIR "/tmp/yudi-share"
#endif

enum share_verdict { SHARE_OTHER, SHARE_PASS, SHARE_DROP };
static bool share_ready;

static void share_attach(Slirp *guest) {
    struct in_addr address;
    inet_pton(AF_INET, "192.168.77.5", &address);
    // The service may start later. A connection before that is refused.
    share_ready = !slirp_add_unix(guest, SHARE_DIR "/nfs", &address, 2049) &&
                  !slirp_add_unix(guest, SHARE_DIR "/http", &address, 80);
    if (!share_ready) fprintf(stderr, "YUDI_SHARE_UNAVAILABLE\n");
}

// The address is reserved with and without an uplink: it is never routed out.
static enum share_verdict share_packet(const uint8_t *f, size_t n) {
    const uint8_t *ip = f + 14;
    if (n < 34 || f[12] != 8 || f[13] || memcmp(ip + 16, "\xc0\xa8\x4d\x05", 4)) return SHARE_OTHER;
    const size_t total = (size_t)ip[2] << 8 | ip[3];
    const unsigned port = n >= 54 ? (unsigned)ip[22] << 8 | ip[23] : 0;
    // Whole TCP segments from a leased address only.
    return share_ready && ip[0] == 0x45 && ip[9] == 6 && !(ip[6] & 0x3f) && !ip[7] &&
           total >= 40 && total <= n - 14 && !memcmp(ip + 12, "\xc0\xa8\x4d", 3) && ip[15] >= 16 && ip[15] <= 31 &&
           (port == 2049 || port == 80) ? SHARE_PASS : SHARE_DROP;
}
