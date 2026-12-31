// SPDX-License-Identifier: MIT
#include "sys.h"
static u8 a[1 << 20] __attribute__((aligned(16384))), b[1 << 20] __attribute__((aligned(16384)));
static void fill(u8 *p, u64 n, u64 at) { for (u64 i = 0; i < n; i += 8) *(u64 *)(p + i) = (at + i) * 0x9e3779b97f4a7c15ul; }
#define CHECK(what, ok) put("BENCH: %s %s\n", (ok) ? "ok  " : "FAIL", what)
int main_(void) {
    int c = S(sOPEN, "/dev/console", 2); if (c >= 0) out_fd = c; msleep(1500);
    int d = -1; for (int i = 0; i < 60 && d < 0; i++) { d = S(sOPEN, "/dev/rdisk0", 2); if (d < 0) msleep(250); }
    u32 bs = 0; u64 n = 0; S(sIOCTL, d, 0x40046418, &bs); S(sIOCTL, d, 0x40086419, &n);
    put("BENCH: disk %d block %d count %d = %d bytes\n", (long)d, (long)bs, n, n * bs); if (d < 0 || !bs) goto out;
    { u64 size = n * bs; static const u32 len[] = {512, 4096, 8192, 65536, 131072, 1 << 20}; int ok = 1, tried = 0;
      for (u32 k = 0; k < 6; k++) { if (len[k] % bs) continue; for (u64 at = 0; at + len[k] <= size; at += size / 23 / 65536 * 65536 + (len[k] == 512 ? 512 : 4096)) { fill(a, len[k], at); if (S(154, d, a, len[k], at) != len[k]) { ok = 0; put("BENCH: write %d at %d failed\n", (long)len[k], at); break; } memset(b, 0, len[k]); if (S(153, d, b, len[k], at) != len[k] || memcmp(a, b, len[k])) { ok = 0; put("BENCH: read %d at %d differs\n", (long)len[k], at); break; } tried++; } }
      put("BENCH: %d pieces\n", (long)tried); CHECK("every size reads back", ok);
      fill(a, 65536, size - 65536); CHECK("last block", S(154, d, a, 65536, size - 65536) == 65536 && S(153, d, b, 65536, size - 65536) == 65536 && !memcmp(a, b, 65536));
      long e = S(154, d, a, bs, size), r = S(153, d, b, bs, size); put("BENCH: past the end write %d read %d\n", e, r); CHECK("nothing past the end", e <= 0 && r <= 0);
      long m = S(154, d, a, 100, 0); CHECK("part of a block refused", m < 0);
      u64 t = now_ms(); int w = 1; for (u64 at = 0; at + (1 << 20) <= size && w; at += 1 << 20) { fill(a, 1 << 20, at); w = S(154, d, a, 1 << 20, at) == 1 << 20; } CHECK("whole disk written", w); put("BENCH: %d ms\n", now_ms() - t);
      CHECK("flush", !S(sIOCTL, d, 0x20006416, 0)); }
out: put("BENCH: DONE\n"); S(sCLOSE, d); msleep(300); S(sREBOOT, 0x8, ""); for (;;) msleep(60000); }
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
