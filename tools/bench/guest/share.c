// SPDX-License-Identifier: MIT
#include "net.h"
#include "iok.h"
static char names[256];
static int has(const char *n) { if_list(names, sizeof names); for (char *p = names; *p; p++) { u64 i = 0; while (n[i] && p[i] == n[i]) i++; if (!n[i] && p[i] == ' ') return 1; } return 0; }
static u8 xb[2048]; static u32 xn;
static void x32(u32 v) { v = __builtin_bswap32(v); memcpy(xb + xn, &v, 4); xn += 4; }
static void xs(const char *s) { u32 n = len(s); x32(n); memcpy(xb + xn, s, n); xn += (n + 3) & ~3u; }
static int mount_share(const char *dir) {
    memset(xb, 0, sizeof xb); xn = 0;
    const u32 a = 1u << 0 | 1u << 1 | 1u << 3 | 1u << 4 | 1u << 11 | 1u << 14 | 1u << 15 | 1u << 16 | 1u << 21 | 1u << 23;
    x32(88); u32 at = xn; x32(0); x32(0); x32(2); x32(a); x32(0); u32 al = xn; x32(0);
    x32(1); x32(2 | 1 << 9 | 1 << 10); x32(1); x32(2 | 1 << 9 | 1 << 10);   // flags: intr, rdirplus, nfc (mask and value)
    x32(3); x32(131072); x32(131072); x32(2);                              // vers 3, sizes, local locks
    xs("tcp4"); x32(2049); x32(2049);
    x32(1); x32(1); xs("192.168.77.1"); x32(1); xs("192.168.77.1"); x32(0); x32(0); x32(0);   // one location, one server, path /
    xs("192.168.77.1:/");
    u32 e = xn; xn = at; x32(e); xn = al; x32(e - al - 4); xn = e;
    return S(sMOUNT, "nfs", dir, 0, xb); }
static u8 big[1 << 17];
#define CHECK(what, ok) put("BENCH: %s %s\n", (ok) ? "ok  " : "FAIL", what)
int main_(void) {
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd;
    static char path[512], xml[900]; int e = -1;
    for (int i = 0; i < 100 && e; i++) { port q = io_find("IOEthernetInterface", ""), s = io_find("IONetworkStack", ""); if (q && s) { io_registry_entry_get_path(q, "IOService", path); const char *p[] = {"<dict><key>IONetworkStackUserCommand</key><integer size=\"32\">1</integer><key>IOPathMatch</key><string>", path, "</string><key>IOInterfaceUnit</key><integer size=\"32\">0</integer></dict>"}; int k = 0; for (int j = 0; j < 3; j++) for (const char *c = p[j]; *c; c++) xml[k++] = *c; xml[k] = 0; e = io_set(s, xml); } if (e) msleep(200); }
    for (int i = 0; i < 50 && !has("en0"); i++) msleep(100);
    if_up("en0"); e = if_addr("en0", 192 | 168 << 8 | 77 << 16 | 2 << 24); put("BENCH: en0 address %d\n", (long)e); msleep(2500);
    e = mount_share("/private/tmp"); put("BENCH: mount %d\n", (long)e); if (e) goto out;
    { char b[128] = {0}; int f = S(sOPEN, "/private/tmp/from-android.txt", 0); long n = f < 0 ? f : S(sREAD, f, b, 100); CHECK("read a file of Android", n == 13 && !memcmp(b, "hello android", 13)); S(sCLOSE, f); }
    { int f = S(sOPEN, "/private/tmp/照片 1.txt", 0); CHECK("name in Chinese with a space", f >= 0); S(sCLOSE, f); }
    { int f = S(sOPEN, "/private/tmp/é.txt", 0); CHECK("name with an accent", f >= 0); S(sCLOSE, f); }
    { int f = S(sOPEN, "/private/tmp/from-mac.txt", 0x601, 0644); long n = f < 0 ? f : S(sWRITE, f, "hello mac\n", 10); CHECK("write a file", n == 10); CHECK("fsync", !S(95, f)); CHECK("close", !S(sCLOSE, f)); }
    CHECK("rename", !S(128, "/private/tmp/from-mac.txt", "/private/tmp/renamed.txt"));
    CHECK("mkdir", !S(136, "/private/tmp/folder", 0755)); CHECK("rmdir", !S(137, "/private/tmp/folder"));
    { int f = S(sOPEN, "/private/tmp/big", 0x602, 0644); int ok = f >= 0; u64 t = now_ms(); for (int i = 0; i < 64 && ok; i++) { for (u32 j = 0; j < sizeof big; j += 4) *(u32 *)(big + j) = i * 7919 + j; ok = S(sWRITE, f, big, sizeof big) == sizeof big; } ok = ok && !S(95, f) && !S(sCLOSE, f); u64 w = now_ms() - t;
      f = S(sOPEN, "/private/tmp/big", 0); int same = f >= 0; t = now_ms(); for (int i = 0; i < 64 && same; i++) { u32 g = 0; long n; while (g < sizeof big && (n = S(sREAD, f, big + g, sizeof big - g)) > 0) g += n; same = g == sizeof big; for (u32 j = 0; j < sizeof big && same; j += 4) same = *(u32 *)(big + j) == i * 7919 + j; } S(sCLOSE, f);
      CHECK("8 MB written", ok); CHECK("8 MB read back the same", same); put("BENCH: write %d ms read %d ms\n", w, now_ms() - t); }
    CHECK("delete", !S(10, "/private/tmp/big"));
    { int f = S(sOPEN, "/private/tmp", 0x100000); u64 base = 0; int c = 0; long n; while (f >= 0 && (n = S(344, f, big, 65536, &base)) > 0) for (long o = 0; o < n;) { u16 r = *(u16 *)(big + o + 16); if (big[o + 21] != '.') c++; o += r; } S(sCLOSE, f); CHECK("list the folder", c == 4); put("BENCH: %d names\n", (long)c); }
    { long r = S(159, "/private/tmp", 0); CHECK("unmount", !r); if (r) put("BENCH: unmount %d\n", r); }
    { u64 m = 0, n = 8; S(sSYSCTLBYNAME, "hw.memsize", 10, &m, &n, 0, 0); put("BENCH: hw.memsize %d MiB\n", m >> 20);
      const u64 want = 700ul << 20; long a = S(197, 0, want, 3, 0x1002, -1, 0); int ok = a > 0; u64 t = now_ms(); for (u64 o = 0; ok && o < want; o += 16384) *(u64 *)(a + o) = o ^ 0x5a5a; for (u64 o = 0; ok && o < want; o += 16384) ok = *(u64 *)(a + o) == (o ^ 0x5a5a);
      CHECK("700 MB used and intact", ok); put("BENCH: in %d ms\n", now_ms() - t); S(73, a, want); }
    put("BENCH: DONE\n"); msleep(500); S(sSYNC); put("BENCH: halting %d\n", S(sREBOOT, 0x8, ""));
out: put("BENCH: END\n"); for (;;) msleep(60000); }
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
