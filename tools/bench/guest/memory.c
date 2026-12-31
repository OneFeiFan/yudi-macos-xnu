// SPDX-License-Identifier: MIT
// More memory than there is: does the compressor of the hosted kernel hold it?
#include "sys.h"
static u64 sys64(const char *n) { u64 v = 0, l = 8; long e = S(sSYSCTLBYNAME, n, len(n), &v, &l, 0, 0); return e ? ~0ul : l == 4 ? (u32)v : v; }
static void show(const char *when) {
    put("BENCH: %s free %d MiB, compressed %d MiB, held in %d MiB\n", when, sys64("vm.page_free_count") * 16384 >> 20, sys64("vm.compressor_input_bytes") >> 20, sys64("vm.compressor_bytes_used") >> 20); }
static u64 rnd = 88172645463325252ul; static u64 next(void) { rnd ^= rnd << 13; rnd ^= rnd >> 7; return rnd ^= rnd << 17; }
int main_(void)
{
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(500);
    put("BENCH: memsize %d MiB\n", sys64("hw.memsize") >> 20);
    show("start");
    const u64 want = (u64)WANT << 20; long a = S(197, 0, want, 3, 0x1002, -1, 0); int ok = a > 0; u64 t = now_ms();
    // a quarter of each page does not compress, about what programs hold
    for (u64 o = 0; ok && o < want; o += 16384) { u64 *p = (u64 *)(a + o); rnd = o * 2654435761ul + 1; for (int i = 0; i < 512; i++) p[i] = next(); p[2047] = o; if (o && !(o % (256ul << 20))) show("while writing"); }
    put("BENCH: %d MiB written in %d ms\n", want >> 20, now_ms() - t); show("written"); t = now_ms();
    u64 bad = 0; for (u64 o = 0; ok && o < want; o += 16384) { u64 *p = (u64 *)(a + o); rnd = o * 2654435761ul + 1; if (p[2047] != o) bad++; for (int i = 0; i < 512; i++) if (p[i] != next()) { bad++; break; } }
    put("BENCH: %s %d MiB intact, %d pages wrong, read in %d ms\n", ok && !bad ? "ok  " : "FAIL", want >> 20, bad, now_ms() - t); show("read");
    put("BENCH: DONE\n"); S(73, a, want); msleep(300); S(sREBOOT, 0x8, ""); for (;;) msleep(60000);
}
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
