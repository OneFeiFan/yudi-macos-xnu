// SPDX-License-Identifier: MIT
// Asks for system sleep twice and checks time, disk and programs after each.
#include "net.h"
#include "iok.h"
static u8 a[65536] __attribute__((aligned(16384))), b[65536] __attribute__((aligned(16384)));
static void beat(int n) { for (int i = 0; i < n; i++) { put("BENCH: beat %d\n", now_ms()); msleep(500); } }
// mach_absolute_time() from the kernel. The counter itself goes on in sleep.
static u64 up_ms(void)
{
    register u64 x0 __asm__("x0"); register long x16 __asm__("x16") = -3; u64 f;
    __asm__ volatile("svc #0x80" : "=r"(x0) : "r"(x16) : "x1", "x2", "x3", "memory", "cc");
    __asm__ volatile("mrs %0, CNTFRQ_EL0" : "=r"(f));
    return x0 / (f / 1000);
}
static u64 wall(void) { long tv[2] = {0}; S(116, tv, 0, 0); return tv[0]; }
int main_(void)
{
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(2000);
    int d = S(sOPEN, "/dev/rdisk0", 2);
    for (int n = 1; n <= 3; n++) {   // the third time the power key asks
        for (u32 i = 0; i < sizeof a; i++) a[i] = i * 31 + n; S(154, d, a, sizeof a, 1 << 20);
        put("BENCH: awake %d\n", (long)n); beat(4);
        u64 t = up_ms(), w = wall();
        if (n < 3) { int r = io_set(io_find("BenchSleep", ""), "<dict><key>sleep</key><true/></dict>"); put("BENCH: sleep asked %d\n", (long)r); }
        // Time stands still in between, the clock on the wall does not.
        for (int i = 0; i < 240 && wall() - w < 15 + (up_ms() - t) / 1000; i++) msleep(250);
        put("BENCH: back %d after %d ms awake, %d s on the wall\n", (long)n, up_ms() - t, wall() - w);
        put("BENCH: %s time stood still\n", wall() - w >= 15 + (up_ms() - t) / 1000 ? "ok  " : "FAIL");
        long g = S(153, d, b, sizeof b, 1 << 20); put("BENCH: %s disk after waking\n", g == sizeof b && !memcmp(a, b, sizeof b) ? "ok  " : "FAIL"); beat(4);
    }
    put("BENCH: DONE\n"); msleep(300); S(sREBOOT, 0x8, ""); for (;;) msleep(60000);
}
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
