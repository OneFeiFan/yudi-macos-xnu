// SPDX-License-Identifier: MIT
// Candidate for the existing REC Ethernet loop. No host TCP port, no uplink.
// Registration/authorization belongs to the session owner, never a packet.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define REC_FILES_ALIAS "192.168.77.4"
#define REC_FILES_PORT 8080

static inline bool rec_files_packet(const uint8_t *frame, size_t n, bool online,
                                    bool registered, bool bootstrap) {
    if (n < 14) return false;
    if (frame[12] == 8 && frame[13] == 6) return bootstrap;
    if (frame[12] != 8 || frame[13] || n < 34) return false;
    const uint8_t *ip = frame+14;
    if (memcmp(ip+16, "\xc0\xa8\x4d\x04", 4))
        return online || bootstrap;
    // Always reserve this alias, including after an uplink returns.
    // Never reinterpret an expired exchange as a connection via NAT.
    if (!registered || ip[0] != 0x45 || ip[9] != 6 ||
        (ip[6] & 0xbf) || ip[7] || memcmp(ip+12, "\xc0\xa8\x4d\x02", 4))
        return false;
    size_t total = (ip[2] << 8) | ip[3];
    if (total > n-14 || total < 40) return false;
    const uint8_t *tcp = ip+20;
    size_t hdr = (tcp[12] >> 4)*4;
    return hdr >= 20 && hdr <= total-20 && ((tcp[2]<<8) | tcp[3]) == REC_FILES_PORT;
}

// Removing a guestfwd entry alone does not revoke an established stream.
// Filter delayed host replies too. The owner must still close its sockets
// and dispose of the session before reusing the same alias.
static inline bool rec_files_reply(const uint8_t *frame, size_t n, bool registered) {
    if (n < 14) return false;
    if (frame[12] != 8 || frame[13]) return true;
    if (n < 34) return false;
    const uint8_t *ip = frame+14;
    if (memcmp(ip+12, "\xc0\xa8\x4d\x04", 4)) return true;
    if (!registered || ip[0] != 0x45 || ip[9] != 6 || n < 54 ||
        (ip[6] & 0xbf) || ip[7] || memcmp(ip+16, "\xc0\xa8\x4d\x02", 4))
        return false;
    return ((ip[20]<<8)|ip[21]) == REC_FILES_PORT;
}
