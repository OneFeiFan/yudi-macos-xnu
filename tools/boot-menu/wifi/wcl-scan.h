// SPDX-License-Identifier: MIT
// Wi-Fi Control Layer formats. wcl-check.py checks the 26B123 address,
// scan and association offsets. Full event semantics are still offline.
// Reference for Intel Tahoe interoperability, not a dependency:
// https://github.com/laobamac/itlwm/tree/83c423ec5e9791d4f0a5a42cc97e98133642230a/AirportItlwm/WCL
#ifndef YUDI_WCL_SCAN_H
#define YUDI_WCL_SCAN_H
#include "scan-client.h"

enum { YW_RESULT = 201, YW_DONE_EVENT = 237, YW_BEACON_BYTES = 68,
       YW_WCL_IE_MAX = 2048, YW_HW_ADDR_BYTES = 12, YW_SCAN_BYTES = 0x1550,
       YW_ASSOC_PREFIX = 0x218 + 18 };

// An interface address, never an AP address. Use the same session-owned
// address for radio initialization and queries. No allocation, logs or I/O.
static inline int yw_hw_address(const unsigned char *address, void *out, __SIZE_TYPE__ size)
{
    if (!address || !out || size != YW_HW_ADDR_BYTES || (address[0] & 1)) return 0;
    unsigned any = 0;
    for (unsigned j = 0; j < 6; ++j) any |= address[j];
    if (!any) return 0;
    unsigned char data[YW_HW_ADDR_BYTES] = {1};
    __builtin_memcpy(data + 4, address, 6);
    __builtin_memcpy(out, data, sizeof data);
    return 1;
}
struct yw_filter {
    unsigned char name[32], name_len, addr[6], directed, limited;
    unsigned char channels[197];
};
struct yw_message {
    unsigned char data[YW_BEACON_BYTES + YW_WCL_IE_MAX];
};
static inline unsigned yw_u32(const unsigned char *p)
{
    __UINT32_TYPE__ v;
    __builtin_memcpy(&v, p, sizeof v);
    return v; // both supported targets are little endian
}

static inline int yw_scan_filter(const void *request, __SIZE_TYPE__ bytes, struct yw_filter *out)
{
    if (!request || !out || bytes < 88) return -1;
    const unsigned char *src = (const unsigned char *)request;
    const unsigned n = yw_u32(src + 84);
    const unsigned kind = yw_u32(src + 64);
    const unsigned len = yw_u32(src + 28);
    if (len > 32 || !kind || kind > 4 || n > 400 || n > (bytes - 88) / 12) return -1;
    // Passive scans need a host operation that cannot transmit probe frames.
    // Never silently replace a passive request with our current active scan.
    if (kind == 2) return -2;
    __builtin_memset(out, 0, sizeof(*out));
    out->name_len = (unsigned char)len;
    __builtin_memcpy(out->name, src + 32, len);
    __builtin_memcpy(out->addr, src + 20, 6);
    unsigned any = 0, all = 255;
    for (unsigned j = 0; j < 6; j++) {
        any |= out->addr[j];
        all &= out->addr[j];
    }
    out->directed = any && all != 255;
    if (out->directed && (out->addr[0] & 1)) return -1;
    out->limited = n != 0;
    unsigned accepted = 0;
    for (unsigned i = 0; i < n; i++) {
        const unsigned char *row = src + 88 + i * 12;
        unsigned ch = yw_u32(row + 4), flags = yw_u32(row + 8);
        if (!ch || ch > 196 || (flags & 0x2000)) continue;
        if ((flags & 8) && ch > 14) continue;
        if ((flags & 16) && ch <= 14) continue;
        out->channels[ch] = 1;
        accepted++;
    }
    return n && !accepted ? -2 : 0;
}

static inline unsigned yw_channel(unsigned mhz)
{
    if (mhz == 2484) return 14;
    if (mhz >= 2412 && mhz <= 2472 && (mhz - 2407) % 5 == 0) return (mhz - 2407) / 5;
    if (mhz >= 5170 && mhz <= 5885 && mhz % 5 == 0) return (mhz - 5000) / 5;
    return 0; // no 6 GHz aliasing to 2.4 GHz channels
}

// Both replies use the current tagged radio sample. Never derive the
// associated channel from an arbitrary BSS seen by a previous scan.
enum { YW_POWER_BYTES = 24, YW_CHANNEL_BYTES = 16 };
static inline unsigned yw_power_reply(unsigned status, const struct yw_radio *radio,
                                      void *out, __SIZE_TYPE__ len)
{
    if (!out || len != YW_POWER_BYTES) return YW_ERROR;
    __builtin_memset(out, 0, len);
    if (status != YW_READY) return status;
    if (!radio || !yw_radio_valid(radio)) return YW_ERROR;
    const __UINT32_TYPE__ words[6] = {1, 1, !!(radio->flags & YW_RADIO_ON), 0, 0, 0};
    __builtin_memcpy(out, words, sizeof words);
    return YW_READY;
}
static inline unsigned yw_channel_reply(unsigned status, const struct yw_radio *radio,
                                        void *out, __SIZE_TYPE__ len)
{
    if (!out || len != YW_CHANNEL_BYTES) return YW_ERROR;
    __builtin_memset(out, 0, len);
    if (status != YW_READY) return status;
    if (!radio || !yw_radio_valid(radio)) return YW_ERROR;
    if (!(radio->flags & YW_RADIO_FREQ)) return YW_STALE;
    unsigned ch = yw_channel(radio->mhz);
    if (!ch) return YW_STALE; // No unverified 6 GHz mapping.
    // Only report band and channel. Width and regulatory flags are unknown.
    const __UINT32_TYPE__ words[4] = {1, 1, ch, radio->mhz < 2500 ? 8u : 16u};
    __builtin_memcpy(out, words, sizeof words);
    return YW_READY;
}

static inline unsigned yw_beacon(const struct yw_filter *filter, const struct yw_bss *b,
                                 struct yw_message *out)
{
    if (!filter || !b || !out || !yw_valid(b) || b->addr[0] & 1) return 0;
    // 26B123 scanResultEventHandler accepts at most 0x844 bytes total.
    // The shared scan bank also serves non-WCL callers and stays unchanged.
    if (b->ie_len > YW_WCL_IE_MAX) return 0;
    unsigned channel = yw_channel(b->mhz);
    if (!channel || (filter->limited && !filter->channels[channel])) return 0;
    if (filter->name_len && (filter->name_len != b->name_len ||
        __builtin_memcmp(filter->name, b->name, b->name_len))) return 0;
    if (filter->directed && __builtin_memcmp(filter->addr, b->addr, 6)) return 0;
    unsigned seen = 0;
    for (unsigned off = 0; off < b->ie_len;) {
        if (off + 2 > b->ie_len) return 0;
        unsigned id = b->ie[off++], size = b->ie[off++];
        if (size > b->ie_len - off) return 0;
        if (id == 0 && (seen++ || size != b->name_len ||
            __builtin_memcmp(b->name, b->ie + off, size))) return 0;
        off += size;
    }
    if (!seen) return 0;
    unsigned char *p = out->data;
    __builtin_memset(p, 0, YW_BEACON_BYTES);
    __UINT32_TYPE__ n = b->ie_len, flags = 0x4000 | (b->name_len ? 2 : 0);
    __INT32_TYPE__ signal = b->dbm;
    __UINT16_TYPE__ spec = (__UINT16_TYPE__)(channel | (channel > 14 ? 0xd000 : 0x1000));
    __builtin_memcpy(p, &n, 4);
    __builtin_memcpy(p + 4, &spec, 2);
    __builtin_memcpy(p + 6, b->name, b->name_len);
    p[38] = b->name_len;
    p[39] = (unsigned char)channel;
    __builtin_memcpy(p + 41, b->addr, 6);
    __builtin_memcpy(p + 48, &signal, 4);
    __builtin_memcpy(p + 56, &b->beacon, 2);
    __builtin_memcpy(p + 58, &b->capabilities, 2);
    __builtin_memcpy(p + 64, &flags, 4);
    __builtin_memcpy(p + YW_BEACON_BYTES, b->ie, n);
    return YW_BEACON_BYTES + n;
}


// Tested open-network subset. Accept exactly one explicitly chosen AP,
// never turn a protected or ambiguous request into an open association.
static inline int yw_open_target(const void *request, __SIZE_TYPE__ bytes, struct yw_target *out)
{
    const unsigned char *p = (const unsigned char *)request;
    if (!p || !out || bytes < YW_ASSOC_PREFIX) return -1;
    unsigned n = yw_u32(p + 28);
    if (!n || n > 32) return -1;
    if (yw_u32(p + 16) != 1 || yw_u32(p + 20) || yw_u32(p + 68) ||
        yw_u32(p + 72) || p[212] || p[213] || yw_u32(p + 532) != 1) return -2;
    __builtin_memset(out, 0, sizeof *out);
    out->len = (unsigned char)n;
    __builtin_memcpy(out->name, p + 32, n);
    __builtin_memcpy(out->addr, p + 540, 6);
    return yw_target_ok(out) ? 0 : -1;
}

enum { YW_ASSOC_DONE = 211, YW_CONNECTED = 213, YW_LINK_STATUS = 216 };
struct yw_join_events {
    unsigned char association[28], link[16], completion[164];
};
static inline void yw_join_result(struct yw_join_events *events, const struct yw_target *t,
                                  __UINT32_TYPE__ status)
{
    __builtin_memset(events, 0, sizeof *events);
    events->association[0] = events->completion[0] = status != 0;
    __builtin_memcpy(events->association + 5, t->addr, 6);
    __builtin_memcpy(events->association + 20, &status, 4);
    __builtin_memcpy(events->link, t->addr, 6);
    events->link[6] = status == 0;
    __builtin_memcpy(events->completion + 4, t->addr, 6);
    __builtin_memcpy(events->completion + 12, &status, 4);
}
#endif
