// SPDX-License-Identifier: MIT
#ifndef WATCH
#define WATCH 1
#endif
#ifndef REJOIN
#define REJOIN 1
#endif
#ifndef PRIVATE
#define PRIVATE 1
#endif
#include "net.h"
#include "iok.h"
static char names[256];
static int has(const char *n) { if_list(names, sizeof names); for (char *p = names; *p; p++) { u64 i = 0; while (n[i] && p[i] == n[i]) i++; if (!n[i] && p[i] == ' ') return 1; } return 0; }
static char path[512], xml[900];
static void join(char *d, const char *const *p, int n) { int k = 0; for (int i = 0; i < n; i++) for (const char *s = p[i]; *s; s++) d[k++] = *s; d[k] = 0; }
// configd's InterfaceNamer
static int name_ethernet(void) {
    port i = io_find("IOEthernetInterface", ""), s = io_find("IONetworkStack", ""); if (!i || !s) return -1;
    int e = io_registry_entry_get_path(i, "IOService", path); if (e) return e;
    const char *p[] = {"<dict><key>IONetworkStackUserCommand</key><integer size=\"32\">1</integer><key>IOPathMatch</key><string>", path, "</string><key>IOInterfaceUnit</key><integer size=\"32\">0</integer></dict>"};
    join(xml, p, 3); return io_set(s, xml); }
// ---- airportd: the family's ioctls
struct wreq { char name[16]; int type, val; u32 len; u32 pad; void *data; };
static u8 big[0x1598], res[0x8cc];
static long wset(int type, int val, void *d, u32 n) { struct wreq r; memset(&r, 0, sizeof r); setname(r.name, "en2"); r.type = type; r.val = val; r.len = n; r.data = d; return S(sIOCTL, ctl(), (u32)IOW | (sizeof r << 16) | ('i' << 8) | 200, &r); }
static long wget(int type, int *val, void *d, u32 n) { struct wreq r; memset(&r, 0, sizeof r); setname(r.name, "en2"); r.type = type; r.len = n; r.data = d; long e = S(sIOCTL, ctl(), (u32)IOWR | (sizeof r << 16) | ('i' << 8) | 201, &r); if (val) *val = r.val; return e; }
static const char SSID[] = "BenchOpen";
static u8 bssid[6];
static int seen(void) {   // walks the family's scan list
    int hit = 0;
    for (int i = 0; i < 40; i++) {
        memset(res, 0, sizeof res); long e = wget(11, 0, res, sizeof res);
        if (e < 0) { if (!i) put("BENCH: scan result %d\n", e); break; }
        for (u32 o = 0; o + 9 < sizeof res; o++) if (!memcmp(res + o, SSID, 9)) { hit = 1; put("BENCH: found the network, name at %x\n", (long)o);
            for (u32 b = 0; b + 6 < 80; b++) if (res[b] == 2 && !res[b+1] && !res[b+2] && !res[b+3] && res[b+4] == 1 && !res[b+5]) { memcpy(bssid, res + b, 6); put("BENCH: address at %x\n", (long)b); break; } break; }
        if (hit) break; }
    return hit; }
// ---- IPConfiguration: DHCP through BPF
static int bpf = -1; static u8 mac2[6], pkt[4096]; static u32 my_ip, server;
static void bpf_open(void) {
    char dev[] = "/dev/bpf0"; for (int i = 0; i < 4 && bpf < 0; i++) { dev[8] = '0' + i; bpf = S(sOPEN, dev, 2); }
    struct ifreq_ r; memset(&r, 0, sizeof r); setname(r.name, "en2"); u32 n = 4096, one = 1;
    long a = S(sIOCTL, bpf, IOC(IOWR, 'B', 102, u32), &n), b = S(sIOCTL, bpf, IOC(IOW, 'B', 108, struct ifreq_), &r);
    S(sIOCTL, bpf, IOC(IOW, 'B', 112, u32), &one); S(sIOCTL, bpf, IOC(IOW, 'B', 117, u32), &one); long t[2] = {0, 300000}; S(sIOCTL, bpf, IOC(IOW, 'B', 109, long[2]), t);
    put("BENCH: bpf %d %d %d\n", (long)bpf, a, b); }
static long dhcp(int type) {
    static u8 f[342]; memset(f, 0, sizeof f); memset(f, 255, 6); memcpy(f + 6, mac2, 6); f[12] = 8; u8 *ip = f + 14; ip[0] = 0x45; ip[2] = 1; ip[3] = 0x48; ip[8] = 64; ip[9] = 17; memset(ip + 16, 255, 4);
    u32 s = 0; for (int i = 0; i < 20; i += 2) s += ip[i] << 8 | ip[i+1]; s = (s >> 16) + (s & 65535); s = ~s; ip[10] = s >> 8; ip[11] = s;
    u8 *u = ip + 20; u[1] = 68; u[3] = 67; u[4] = 1; u[5] = 0x34; u8 *b = u + 8; b[0] = 1; b[1] = 1; b[2] = 6; memcpy(b + 4, "yudi", 4); memcpy(b + 28, mac2, 6); memcpy(b + 236, "\x63\x82\x53\x63", 4);
    u8 *o = b + 240; *o++ = 53; *o++ = 1; *o++ = type; if (type == 3) { *o++ = 50; *o++ = 4; memcpy(o, &my_ip, 4); o += 4; *o++ = 54; *o++ = 4; memcpy(o, &server, 4); o += 4; } *o++ = 255;
    return S(sWRITE, bpf, f, sizeof f); }
static void drain(void) { for (int i = 0; i < 6; i++) if (S(sREAD, bpf, pkt, 4096) <= 0) break; }
static int answer(u64 ms) {   // the DHCP type of the next answer
    u64 end = now_ms() + ms;
    while (now_ms() < end) { long n = S(sREAD, bpf, pkt, 4096); if (n <= 0) continue;
        for (long at = 0; at + 20 < n;) { u32 cap = *(u32 *)(pkt + at + 8); u16 h = *(u16 *)(pkt + at + 16); u8 *f = pkt + at + h;
            if (cap >= 282 && f[12] == 8 && !f[13] && f[23] == 17 && f[37] == 68 && !memcmp(f + 46, "yudi", 4)) { memcpy(&my_ip, f + 58, 4); u8 *o = f + 282; int t = 0; while (o < f + cap && *o != 255) { if (*o == 53) t = o[2]; if (*o == 54) memcpy(&server, o + 2, 4); o += *o ? 2 + o[1] : 1; } return t; }
            at += (h + cap + 3) & ~3ul; } }
    return 0; }
static void if_stats(const char *n, const char *what) {   // netstat -I: if_msghdr2
    int mib[6] = {4, 17, 0, 0, 6, 0}; static u8 b[16384]; u64 l = sizeof b; int idx = 0; if (S(sSYSCTL, mib, 6, b, &l, 0, 0) < 0) return;
    (void)idx; for (u64 o = 0; o + 4 < l;) { u16 m = *(u16 *)(b + o); if (!m) break; if (b[o + 3] == 0x12) { u8 *h = b + o; u8 *sdl = h + 32 + 128; u64 *d = (u64 *)(h + 32 + 24);
            for (int z = 0; z < 32 && !(sdl[1] == 18); z += 4) sdl += 4; int same = 1; for (int i = 0; n[i]; i++) same &= sdl[8 + i] == n[i];
            if (same) put("BENCH: stats %s: queued %d max %d drops %d, in %d/%d errors, out %d/%d errors\n", what, (long)*(u32 *)(h + 16), (long)*(u32 *)(h + 20), (long)*(u32 *)(h + 24), d[0], d[1], d[2], d[3]); } o += m; } }
static void show_state(const char *what) { int st = -1; long e = wget(13, &st, 0, 0); put("BENCH: %s flags %x state %d (%d)\n", what, (long)if_flags("en2"), (long)st, e); }
static void web(void) {   // a page behind the access point, through this interface
    struct { u16 len; u8 ver, type; u16 index; u16 pad; int flags, addrs, pid, seq, err, use; u32 inits; u32 m[14]; u8 dst[16], gw[16], mask[16]; } r; memset(&r, 0, sizeof r);
    int rs = S(sSOCKET, 17, 3, 0); r.len = sizeof r; r.ver = 5; r.type = 1; r.flags = 0x1 | 0x2 | 0x800; r.addrs = 7; r.seq = 1; r.dst[0] = r.gw[0] = r.mask[0] = 16; r.dst[1] = r.gw[1] = 2; r.gw[4] = 192; r.gw[5] = 168; r.gw[6] = 77; r.gw[7] = 1;
    static int once; long e = once++ ? 0 : S(sWRITE, rs, &r, sizeof r); S(sCLOSE, rs);
    int c = S(sSOCKET, 2, 1, 0); u8 to[16] = {16, 2, 8000 >> 8, 8000 & 255, 10, 9, 0, 1}; u64 t0 = now_ms(); long tv[2] = {8, 0}; S(sSETSOCKOPT, c, 0xffff, 0x1006, tv, 16);
    long k = S(98, c, to, 16); static char page[512]; memset(page, 0, sizeof page); const char q[] = "GET /hello HTTP/1.0\r\n\r\n"; long w = k ? -1 : S(sWRITE, c, q, sizeof q - 1); long n = 0, m; while (w > 0 && n < 500 && (m = S(sREAD, c, page + n, 500 - n)) > 0) n += m; S(sCLOSE, c);
    char *b = page; for (long i = 0; i + 4 < n; i++) if (!memcmp(page + i, "\r\n\r\n", 4)) b = page + i + 4;
    put("BENCH: web route %d connect %d read %d in %d ms: %s\n", e, k, n, now_ms() - t0, b); }
static int got; static u64 t;
static void scan_once(void) { memset(big, 0, sizeof big); u32 *q = (u32 *)big; q[0] = 1; q[1] = 3; memset(big + 8, 255, 6); q[13] = 1; q[14] = 1; big[0x3c] = 110; put("BENCH: scan %d\n", wset(10, 0, big, sizeof big)); msleep(5000); }
static const char *net = "BenchOpen"; static u8 net_last; static int secured;
static const u8 PMK[32] = {PMK_GOOD};
static const u8 BADK[32] = {PMK_BAD}; static int wrong, rush;
static int join_once(const char *what) {
    put("BENCH: ---- %s\n", what); got = 0;
    static u8 a[0x290]; memset(a, 0, sizeof a); *(u32 *)a = 1; *(u16 *)(a + 4) = 2; *(u32 *)(a + 8) = 1; *(u32 *)(a + 0x10) = len(net); memcpy(a + 0x14, net, len(net)); bssid[5] = net_last;
    if (secured) { *(u32 *)(a + 0xc) = secured == 2 ? 0x1000 : 8; } memcpy(a + 0x34, bssid, 6); *(u32 *)(a + 0x3c) = 1; if (secured) { if (secured == 2) { *(u32 *)(a + 0x40) = 11; *(u32 *)(a + 0x44) = 10; memcpy(a + 0x4c, "benchsecret", 11); } else { *(u32 *)(a + 0x40) = 32; *(u32 *)(a + 0x44) = 6; memcpy(a + 0x4c, wrong ? BADK : PMK, 32); } static const u8 ie[22] = {0x30, 20, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 2, 0, 0}; *(u16 *)(a + 0xd0) = 22; memcpy(a + 0xd2, ie, 22); } memcpy(a + 0x1fc, mac2, 6); if (PRIVATE) { static const u8 pm[6] = {6, 0x11, 0x22, 0x33, 0x44, 0x55}; memcpy(a + 0x1fc, pm, 6); a[0x1d4] |= 8; }
    t = now_ms(); long said = wset(20, 0, a, sizeof a); put("BENCH: associate %d\n", said);
    if (rush && said) { msleep(210); said = wset(20, 0, a, sizeof a); put("BENCH: associate again %d\n", said); }
    int up = 0; for (int i = 0; i < 80 && !up; i++) { msleep(250); int st = 0; wget(13, &st, 0, 0); up = st == 4 || st == 5; }
    put("BENCH: joined %d after %d ms\n", (long)up, now_ms() - t); show_state("after join"); if_mac("en2", mac2); put("BENCH: en2 address now %2x:%2x:%2x:%2x:%2x:%2x\n", (long)mac2[0], (long)mac2[1], (long)mac2[2], (long)mac2[3], (long)mac2[4], (long)mac2[5]); if (bpf < 0) bpf_open(); else drain();
    for (int i = 0; i < 6 && !got; i++) { long w = dhcp(1); got = answer(2500); put("BENCH: DHCP discover sent %d answer %d\n", w, (long)got); if_stats("en2", "en2"); }
    if (got == 2) { drain(); long w = dhcp(3); got = answer(3000); put("BENCH: DHCP request sent %d answer %d ip %d.%d.%d.%d\n", w, (long)got, (long)(my_ip & 255), (long)(my_ip >> 8 & 255), (long)(my_ip >> 16 & 255), (long)(my_ip >> 24)); }
    if (got == 5) { put("BENCH: address set %d, PASS network\n", (long)if_addr("en2", my_ip)); web(); } else put("BENCH: FAIL no address\n");
    return got == 5;
}
// What the menu's bars come from. The rate comes back in the request itself.
static void quality(const char *when) {
    int rssi[13], rate; long e = -1, f = -1;
    for (int i = 0; i < 30; i++) { memset(rssi, 0, sizeof rssi); rate = 0; e = wget(16, 0, rssi, sizeof rssi); f = wget(8, &rate, 0, 0); if (!e && !f) break; msleep(500); }
    put("BENCH: %s signal %d %d dBm, rate %d: %d Mbit/s\n", when, e, e ? 0 : (long)rssi[7], f, f ? 0 : (long)rate); }
static void wifi(void) {
    if_mac("en2", mac2); put("BENCH: en2 up %d mac %2x:%2x:%2x:%2x:%2x:%2x\n", (long)if_up("en2"), (long)mac2[0], (long)mac2[1], (long)mac2[2], (long)mac2[3], (long)mac2[4], (long)mac2[5]);
    u32 pw[6] = {1, 1, 1, 1, 1, 1}; put("BENCH: power %d\n", wset(19, 0, pw, sizeof pw)); show_state("after power");
    // SCAN_RESULT over ioctl is an empty shell in 27.2; the family keeps what it found for the join
    for (int i = 0; i < 2; i++) { memset(big, 0, sizeof big); u32 *q = (u32 *)big; q[0] = 1; q[1] = 3; memset(big + 8, 255, 6); q[13] = 1; q[14] = 1; big[0x3c] = 110;
#ifdef RUSH
        q[13] = 2;   // listen only, as airportd begins. The first join lives on what that finds.
#endif
        put("BENCH: scan %d\n", wset(10, 0, big, sizeof big)); msleep(5000); }
    // airportd looks here first and refuses what the card does not claim (-3903).
    u8 cap[23]; memset(cap, 0, sizeof cap); long ce = wget(12, 0, cap, sizeof cap);
#define CAP(n) ((long)(cap[(n) / 8] >> ((n) % 8) & 1))
    put("BENCH: card %d says ccmp %d wpa2 %d sae %d, wpa1 %d wep %d tkip %d\n", ce, CAP(3), CAP(14), CAP(75), CAP(13), CAP(0), CAP(1));
    memcpy(bssid, "\2\0\0\0\1\0", 6);
    quality("before");
    join_once("first join");
    quality("joined");
    for (int i = 0; i < WATCH; i++) { msleep(4500); long w = got == 5 ? dhcp(3) : dhcp(1); int r = answer(500); int st = 0; wget(13, &st, 0, 0); put("BENCH: +%d s state %d flags %x renew %d/%d\n", (now_ms() - t) / 1000, (long)st, (long)if_flags("en2"), w, (long)r); }
    quality("later");
#ifdef RUSH
    // What the tablet does and one emulated processor cannot: reports of the
    // host get lost (bench.py makes every fifth fail), and airportd leaves and
    // joins in one breath, trying the join twice within a quarter of a second.
    { int bad = 0; for (int i = 0; i < 20; i++) { msleep(1000); int st = 0; wget(13, &st, 0, 0); bad += st != 4; } long w = dhcp(3); int r = answer(3000);
      put("BENCH: %s link with lost reports: %d of 20 s down, renew %d/%d, en2 %d\n", bad || r != 5 || !has("en2") ? "FAIL" : "ok  ", (long)bad, w, (long)r, (long)has("en2")); }
    // gap: between leaving and joining. scan: so long before that the menu began a scan. stay: no leave at all.
    static const struct { const char *n; u8 last; int sec, gap, scan, stay; } to[] = {{"BenchWpa", 2, 1, 0, 0, 0}, {"BenchOpen", 0, 0, 200, 0, 0},
        {"BenchTwo", 1, 0, 0, 300, 0}, {"BenchWpa", 2, 1, 200, 2500, 0}, {"BenchOpen", 0, 0, 0, 1000, 1}, {"BenchWpa", 2, 1, 0, 0, 1}};
    for (int i = 0; i < 6; i++) { u32 d[2] = {1, 8};
        if (to[i].scan) { memset(big, 0, sizeof big); u32 *q = (u32 *)big; q[0] = 1; q[1] = 3; memset(big + 8, 255, 6); q[13] = 1; q[14] = 1; big[0x3c] = 110; put("BENCH: scan behind it %d\n", wset(10, 0, big, sizeof big)); msleep(to[i].scan); }
        if (!to[i].stay) put("BENCH: leave %d\n", wset(22, 0, d, 8)); if (to[i].gap) msleep(to[i].gap);
        put("BENCH: case gap %d scan %d stay %d\n", (long)to[i].gap, (long)to[i].scan, (long)to[i].stay); net = to[i].n; net_last = to[i].last; secured = to[i].sec; rush = 1;
        put("BENCH: %s straight to %s\n", join_once("leave and join in one breath") ? "ok  " : "FAIL", net); rush = 0; msleep(2000); }
    // Five seconds without a word from REC. The link may go, the interface may not.
    put("BENCH: OUTAGE\n"); msleep(9000); show_state("after the outage"); put("BENCH: %s en2 is still there\n", has("en2") ? "ok  " : "FAIL");
    scan_once(); secured = 0; net = "BenchOpen"; net_last = 0; put("BENCH: %s joins after the outage\n", join_once("join after the outage") ? "ok  " : "FAIL");
#endif
#ifdef NAP
    // Asleep for 20 s and more with the network joined, woken by a key.
    put("BENCH: nap asked %d\n", (long)io_set(io_find("BenchSleep", ""), "<dict><key>sleep</key><true/></dict>"));
    for (int i = 0; i < 6; i++) { msleep(1000); show_state("after the nap"); }
    if (bpf >= 0) { drain(); long w = dhcp(3); put("BENCH: nap renew sent %d answer %d\n", w, answer(3000)); }
    web(); scan_once(); join_once("join again after the nap");
    // The tablet refused a WPA2 network after a sleep (-3903).
    net = "BenchWpa"; net_last = 2; secured = 1; join_once("WPA2 after the nap"); secured = 0; net = "BenchOpen"; net_last = 0;
#endif
    if (REJOIN) {
        u32 d[2] = {1, 8};
        net = "BenchTwo"; net_last = 1; join_once("switch to another network while connected"); msleep(3000);
        net = "BenchWpa"; net_last = 2; secured = 1; join_once("switch to a WPA2 network"); msleep(3000);
        put("BENCH: disassociate %d\n", wset(22, 0, d, 8)); msleep(3000); show_state("after leave"); join_once("WPA2 again");
        secured = 0; net = "BenchOpen"; net_last = 0; join_once("back to the first");
        net = "BenchWpa"; net_last = 2; secured = 1; wrong = 1; join_once("WPA2 with a wrong password"); wrong = 0; scan_once(); join_once("WPA2 with the right one after that");
        net = "BenchSae"; net_last = 3; secured = 2; join_once("WPA3");
        secured = 0; net = "BenchOpen"; net_last = 0; join_once("open again");
        put("BENCH: KICK\n"); msleep(6000); show_state("after the access point dropped us"); join_once("after a kick"); if (got != 5) { scan_once(); join_once("after a kick and a scan"); } msleep(4000); show_state("end"); }
}
int main_(void)
{
    int fd = S(sOPEN, "/dev/console", 2);
    if (fd >= 0) out_fd = fd;
    put("BENCH: hello from pid %d io %x\n", S(sGETPID), (long)io_main());
    { port a = io_find("IOEthernetInterface", ""); int ea = io_err; port b = io_find("IONetworkStack", ""); int eb = io_err; port c = io_find("IOPlatformExpertDevice", ""); put("BENCH: find %x/%x %x/%x %x/%x\n", (long)a, (long)(u32)ea, (long)b, (long)(u32)eb, (long)c, (long)(u32)io_err); }
    int e = -1;
    for (int i = 0; i < 100 && (e = name_ethernet()); i++) msleep(200);
    put("BENCH: named en0 %x %s\n", (long)(u32)e, path);
    for (int i = 0; i < 50 && !has("en0"); i++) msleep(100);
    e = if_up("en0"); u8 m[6] = {0}; if_mac("en0", m);
    put("BENCH: en0 up %d flags %x mac %2x:%2x:%2x, interfaces %s\n", (long)e, (long)if_flags("en0"), (long)m[0], (long)m[1], (long)m[5], names);
    static u8 block[4096]; long d = -1, got = -1;
    for (int i = 0; i < 60 && d < 0; i++) { d = S(sOPEN, "/dev/rdisk0", 0); if (d < 0) msleep(250); }
    if (d >= 0) got = S(sREAD, d, block, 4096);
    put("BENCH: disk %d read %d\n", d, got);
    port w = 0; u64 t = now_ms();
    while (!(w = io_find("IOSkywalkNetworkInterface", "")) && now_ms() - t < 40000) msleep(250);
    static char cls[128]; if (w) io_object_get_class(w, cls);
    put("BENCH: Wi-Fi interface %x %s after %d ms\n", (long)w, cls, now_ms() - t);
    if (w) {
        io_registry_entry_get_path(w, "IOService", path); put("BENCH: at %s\n", path);
        // configd names the legacy shell that the family puts on a Skywalk interface
        port l = 0; for (int i = 0; i < 60 && !(l = io_find("IOSkywalkLegacyEthernetInterface", "")); i++) msleep(250);
        if (l) io_registry_entry_get_path(l, "IOService", path);
        port k = io_find("IONetworkStack", "");
        const char *q[] = {"<dict><key>IONetworkStackUserCommand</key><integer size=\"32\">1</integer><key>IOPathMatch</key><string>", path, "</string><key>IOInterfaceUnit</key><integer size=\"32\">2</integer></dict>"};
        join(xml, q, 3); e = l ? io_set(k, xml) : -1; put("BENCH: named en2 %x %s\n", (long)(u32)e, path);
        port c = 0; for (int i = 0; i < 40 && !(c = io_find("IOSkywalkNetworkBSDClient", "")); i++) msleep(250); put("BENCH: BSD client %x\n", (long)c);
    }
    while (!has("en2") && now_ms() - t < 20000) msleep(250);
    put("BENCH: after %d ms: %s, en2 flags %x\n", now_ms() - t, names, (long)if_flags("en2"));
    if (has("en2")) wifi();
    put("BENCH: DONE\n");
    for (;;) msleep(60000);
}
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
