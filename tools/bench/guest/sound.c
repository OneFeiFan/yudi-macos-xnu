// SPDX-License-Identifier: MIT
// In the place of CoreAudio's driver: maps XnuShm's memory and plays into the
// ring as XnuAudio.c does, 10 ms at a time, two runs with a pause between.
#include "iok.h"
typedef struct { u8 mig, res1, res2, encoding, ints, chars, floats, res3; } ndr;
extern ndr NDR_record;
extern port mach_task_self_;
int io_service_open_extended(port, port, u32, ndr, char *, u32, int *, port *);
int io_connect_map_memory_into_task(port, u32, port, u64 *, u64 *, u32);
int io_service_close(port);

static u8 *at;
static u64 frames;
static void tick(int run) {
    short *ring = (short *)(at + 4096);
    for (int i = 0; i < 480; i++) { u64 f = frames + i; ring[f % 8192 * 2] = (short)(f * 7 + run); ring[f % 8192 * 2 + 1] = (short)(f >> 4 ^ 0x55aa); }
    frames += 480; __atomic_store_n((u64 *)(at + 8), frames, __ATOMIC_RELEASE); }

int main_(void)
{
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(500);
    port service = 0; for (int i = 0; i < 50 && !(service = io_find("XnuShm", "")); i++) msleep(100);
    // io_find matches by provider class, and XnuShm has none of its own.
    if (!service) { const char q[] = "<dict><key>IOClass</key><string>XnuShm</string></dict>"; io_err = io_service_get_matching_service_bin(io_main(), q, sizeof q, &service); }
    if (!service) { const char q[] = "<dict><key>IOProviderClass</key><string>IOService</string><key>IONameMatch</key><string>XnuShm</string></dict>"; io_err = io_service_get_matching_service_bin(io_main(), q, sizeof q, &service); }
    int r = -1; port c = 0; u64 a = 0, n = 0;
    int e = service ? io_service_open_extended(service, mach_task_self_, 0, NDR_record, 0, 0, &r, &c) : io_err;
    put("BENCH: sound service %x open %x %x\n", (long)service, (long)(u32)e, (long)(u32)r);
    if (!e && !r) e = io_connect_map_memory_into_task(c, 0, mach_task_self_, &a, &n, 1);
    put("BENCH: %s sound memory %x, %d bytes\n", !e && a && n == 65536 ? "ok  " : "FAIL", (long)(u32)e, (long)n);
    if (!e && a && n == 65536) {
        at = (u8 *)a; u64 silent = 0; for (int i = 0; i < 8192; i++) silent |= ((u64 *)a)[i];
        put("BENCH: %s it starts empty\n", silent ? "FAIL" : "ok  ");
        msleep(1000);
        for (int run = 1; run <= 2; run++) {
            __atomic_add_fetch((u64 *)(at + 16), 1, __ATOMIC_RELAXED); __atomic_store_n((u32 *)at, 0x31444e53, __ATOMIC_RELEASE);
            msleep(20); u64 t = now_ms(); int ticks = run == 1 ? 150 : 50;
            for (int i = 0; i < ticks; i++) { tick(run); long left = (long)(t + (i + 1) * 10) - (long)now_ms(); if (left > 0) msleep(left); }
            put("BENCH: run %d wrote %d frames in %d ms\n", (long)run, (long)ticks * 480, now_ms() - t);
            msleep(100); __atomic_store_n((u32 *)at, 0, __ATOMIC_RELEASE); msleep(300);
        }
        put("BENCH: closed %x\n", (long)(u32)io_service_close(c));
    }
    put("BENCH: DONE\n"); msleep(500); S(sREBOOT, 0x8, ""); for (;;) msleep(60000);
}
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
