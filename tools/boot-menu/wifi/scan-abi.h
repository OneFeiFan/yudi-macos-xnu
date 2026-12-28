// SPDX-License-Identifier: MIT
// Local little-endian arm64 ABI. No pointers, network commands or credentials
// in the REC mailbox. Only one generation can be outstanding per hosted XNU.
#ifndef YUDI_WIFI_SCAN_ABI
#define YUDI_WIFI_SCAN_ABI
#define YUDI_LINUX64_WIFI 832
#define YW_SCAN_ABI 0x59575332u
enum { YW_IE_MAX = 2304, YW_SCAN_MAX = 128 };
enum { YW_BEGIN = 1, YW_GET = 2, YW_END = 3, YW_JOIN = 4 };
enum { YW_READY = 1, YW_PENDING = 2, YW_BUSY = 3, YW_ERROR = 4, YW_STALE = 5 };
// Optional status extension. Size and tag differ from every scan/join
// packet, including on old kernels. No SSIDs, addresses or driver text.
#define YW_RADIO_ABI 0x59575231u
enum { YW_RADIO_ON = 1, YW_RADIO_ASSOC = 2, YW_RADIO_FREQ = 4, YW_RADIO_SIGNAL = 8 };
struct yw_radio {
    __UINT32_TYPE__ flags;
    __UINT16_TYPE__ mhz;
    __INT16_TYPE__ dbm;
};
struct yw_radio_query {
    __UINT32_TYPE__ abi, status;
    struct yw_radio value;
};
static inline int yw_radio_valid(const struct yw_radio *r)
{
    unsigned f = r->flags;
    if (f & ~(YW_RADIO_ON | YW_RADIO_ASSOC | YW_RADIO_FREQ | YW_RADIO_SIGNAL))
        return 0;
    if ((f & YW_RADIO_ASSOC) && !(f & YW_RADIO_ON)) return 0;
    if ((f & (YW_RADIO_FREQ | YW_RADIO_SIGNAL)) && !(f & YW_RADIO_ASSOC)) return 0;
    if ((f & YW_RADIO_FREQ) ? (r->mhz < 2300 || r->mhz > 7125) : r->mhz != 0)
        return 0;
    return (f & YW_RADIO_SIGNAL) ? (r->dbm >= -127 && r->dbm < 0) : r->dbm == 0;
}
struct yw_bss {
    __UINT32_TYPE__ id, update;
    __UINT16_TYPE__ mhz, capabilities, beacon, ie_len;
    __INT16_TYPE__ dbm;
    __UINT8_TYPE__ addr[6], name_len, name[32], ie[YW_IE_MAX];
};
struct yw_key { __UINT64_TYPE__ boot, serial; };
// The REC producer must return a fresh host ticket, not its own timestamp.
struct yw_radio_packet {
    struct yw_key ticket;
    struct yw_radio_query report;
};
// R2 is a separate length and tag on the same status channel. The
// generation is the first host ticket of this wlan0 incarnation. No
// permanent address, BSSID, SSID or credentials are required.
#define YW_STATION_ABI 0x59575232u
struct yw_station {
    struct yw_key generation;
    __UINT8_TYPE__ addr[6], reserved[2];
};
struct yw_station_query {
    struct yw_radio_query radio;
    struct yw_station station;
};
struct yw_station_packet {
    struct yw_key ticket;
    struct yw_station_query report;
};
static inline int yw_station_valid(const struct yw_station *s)
{
    const __UINT8_TYPE__ *p = s->addr;
    return s->generation.boot && s->generation.serial && !(p[0] & 1) &&
           (p[0] | p[1] | p[2] | p[3] | p[4] | p[5]) && !(s->reserved[0] | s->reserved[1]);
}
// Only names and addresses from the last completed scan can be selected.
// Never carry a WCL request, key material or byte strings for a shell.
struct yw_target { __UINT8_TYPE__ addr[6], len, name[32]; };
struct yw_job { struct yw_key key; __UINT32_TYPE__ operation; struct yw_target target; __UINT8_TYPE__ reserved[5]; };
struct yw_receipt { struct yw_key key; __UINT32_TYPE__ status, reserved; };
static inline int yw_target_ok(const struct yw_target *t)
{
    return t && t->len && t->len <= 32 && !(t->addr[0] & 1) &&
           (t->addr[0] | t->addr[1] | t->addr[2] | t->addr[3] | t->addr[4] | t->addr[5]);
}
// Request and response between REC userspace and xnu.ko.
struct yw_snapshot {
    struct yw_key key;
    __UINT32_TYPE__ status, count;
    struct yw_bss records[YW_SCAN_MAX];
};
// One bounded read at a time, never a full scan on the kernel stack.
struct yw_query {
    struct yw_key key;
    __UINT32_TYPE__ operation, index, count, status;
    struct yw_bss record;
};
static inline int yw_same(struct yw_key a, struct yw_key b)
{
    return a.boot == b.boot && a.serial == b.serial;
}
static inline int yw_same_station(const struct yw_station *a, const struct yw_station *b)
{
    return yw_station_valid(a) && yw_station_valid(b) && yw_same(a->generation, b->generation) &&
           !__builtin_memcmp(a->addr, b->addr, sizeof(a->addr));
}
static inline int yw_valid(const struct yw_bss *b)
{
    return b->name_len <= 32 && b->ie_len <= YW_IE_MAX &&
           b->mhz >= 2300 && b->mhz <= 7125 && b->dbm >= -127 && b->dbm <= 0;
}
typedef char yw_check_station[sizeof(struct yw_station) == 24 &&
                             sizeof(struct yw_station_query) == 40 &&
                             sizeof(struct yw_station_packet) == 56 ? 1 : -1];
typedef char yw_check_radio[sizeof(struct yw_radio) == 8 &&
                           sizeof(struct yw_radio_query) == 16 &&
                           sizeof(struct yw_radio_packet) == 32 ? 1 : -1];
typedef char yw_check_layout[sizeof(struct yw_bss) == 2364 &&
                             sizeof(struct yw_query) == 2400 && sizeof(struct yw_job) == 64 &&
                             sizeof(struct yw_receipt) == 24 &&
                             sizeof(struct yw_snapshot) == 302616 ? 1 : -1];
#endif
