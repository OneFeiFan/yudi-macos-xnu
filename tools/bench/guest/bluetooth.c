// SPDX-License-Identifier: MIT
// bluetoothd's first steps on the serial controller, then a lot of data.
#include "iok.h"
#define IOCR(g, n, s) (0x40000000u | (u32)(s) << 16 | (g) << 8 | (n))
#define IOCW(g, n, s) (0x80000000u | (u32)(s) << 16 | (g) << 8 | (n))
static u8 in[8192]; static u32 have;
static int open_it(void) {
    int fd = -1; for (int i = 0; i < 400 && fd < 0; i++) { fd = S(sOPEN, "/dev/cu.BLTH", 0x20002); if (fd < 0) msleep(100); }
    u8 t[72]; u64 speed = 3200000; long a = S(sIOCTL, fd, 0x2000740d, 0), b = S(sIOCTL, fd, IOCR('t', 19, 72), t), c = S(sIOCTL, fd, IOCW('t', 20, 72), t), d = S(sIOCTL, fd, IOCW('T', 2, 8), &speed);
    put("BENCH: BLTH %d exclusive %d get %d set %d speed %d\n", (long)fd, a, b, c, d); have = 0; return fd; }
static long need(u32 n) { return n > have ? 0 : 1; }
// One H4 packet. 0: nothing in time, or the end.
static u32 packet(int fd, u8 *to, u64 ms) {
    for (u64 end = now_ms() + ms;;) {
        u32 n = 0; if (have >= 3 && in[0] == 4) n = 3 + in[2]; else if (have >= 5 && in[0] == 2) n = 5 + (in[3] | in[4] << 8); else if (have && in[0] != 4 && in[0] != 2) { put("BENCH: FAIL stray byte %x\n", (long)in[0]); have = 0; }
        if (n && need(n)) { memcpy(to, in, n); have -= n; for (u32 i = 0; i < have; i++) in[i] = in[i + n]; return n; }
        if (now_ms() > end) return 0;
        u32 set[32] = {0}; set[fd / 32] |= 1u << fd % 32; long tv[2] = {0, 200000}; long r = S(93, fd + 1, set, 0, 0, tv);
        if (r <= 0) continue;
        long k = S(sREAD, fd, in + have, sizeof in - have); if (k <= 0) { put("BENCH: read %d\n", k); return 0; } have += k; } }
static int command(int fd, u32 op, const u8 *p, u8 n, u8 *answer) {   // returns the length of the parameters
    u8 c[260] = {1, op, op >> 8, n}; memcpy(c + 4, p, n); if (S(sWRITE, fd, c, 4 + n) != 4 + n) return -1;
    for (int i = 0; i < 8; i++) { u32 k = packet(fd, answer, 3000); if (!k) return -2; if (answer[0] == 4 && answer[1] == 14 && answer[4] == (u8)op && answer[5] == (u8)(op >> 8)) return k - 6; } return -3; }
#define CHECK(what, ok) put("BENCH: %s %s\n", (ok) ? "ok  " : "FAIL", what)
static u8 out[2048], back[8192];
int main_(void)
{
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(500);
    int t = open_it(); u8 a[300];
    port r = 0; { const char q[] = "<dict><key>IONameMatch</key><string>bluetooth</string></dict>"; io_err = io_service_get_matching_service_bin(io_main(), q, sizeof q, &r); }
    CHECK("the service named bluetooth", r != 0);
    CHECK("reset", command(t, 0x0c03, 0, 0, a) == 1 && !a[6]);
    CHECK("address", command(t, 0x1009, 0, 0, a) == 7 && a[7] == 3 && a[12] == 0x7c);
    int n = command(t, 0xfc79, 0, 0, a); put("BENCH: chip question %d: %2x %2x %2x\n", (long)n, (long)a[6], (long)a[7], (long)a[8]); CHECK("the Broadcom question is answered here", n > 1 && !a[6]);
    int bad = 0; u64 t0 = now_ms(); u32 sent = 0, got = 0, bytes = 0;
    while (got < 2000 && !bad) {
        while (sent < 2000 && sent - got < 12) { u32 k = 1 + sent * 37 % 1000; out[0] = 2; out[1] = 0x2a; out[2] = 0x20; out[3] = k; out[4] = k >> 8; for (u32 i = 0; i < k; i++) out[5 + i] = (u8)(sent * 7 + i * 13); if (S(sWRITE, t, out, 5 + k) != 5 + k) { bad = 1; break; } sent++; }
        u32 k = packet(t, back, 5000), w = 1 + got * 37 % 1000; if (k != w + 5) { put("BENCH: packet %d is %d, not %d\n", (long)got, (long)k, (long)w + 5); bad = 2; break; }
        for (u32 i = 0; i < w; i++) if (back[5 + i] != (u8)(got * 7 + i * 13)) bad = 3; got++; bytes += k; }
    put("BENCH: %d packets, %d KiB each way in %d ms\n", (long)got, (long)bytes >> 10, now_ms() - t0); CHECK("2000 packets come back the same", !bad && got == 2000);
    // bluetoothd starts again, and the chip under it.
    S(sCLOSE, t); msleep(300); t = open_it(); CHECK("reset after another start", command(t, 0x0c03, 0, 0, a) == 1);
    // REC starts the chip anew: what is open ends, and opening it again works.
    { static const u8 bye[6] = {2, 0xff, 0x2f, 1, 0, 9}; S(sWRITE, t, bye, 6); u32 k = packet(t, back, 4000); put("BENCH: after the chip left: %d\n", (long)k); CHECK("nothing comes from a chip that is gone", !k); }
    S(sCLOSE, t); msleep(1500); t = open_it(); CHECK("reset after the chip came back", command(t, 0x0c03, 0, 0, a) == 1 && !a[6]);
    put("BENCH: DONE\n"); msleep(500); S(sREBOOT, 0x8, ""); for (;;) msleep(60000);
}
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
