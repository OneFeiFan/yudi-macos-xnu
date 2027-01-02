// SPDX-License-Identifier: MIT
// A stick behind Apple's own USB drivers: found, read, written, pulled out.
#include "iok.h"
#define CHECK(what, ok) put("BENCH: %s %s\n", (ok) ? "ok  " : "FAIL", what)
static u8 buf[1 << 20], one[512];
static int disk = -1;
static int stick(void) { // the disk whose first sector says so
    char n[] = "/dev/rdisk0"; for (int d = 0; d < 10; d++) { n[10] = (char)('0' + d); int f = S(sOPEN, n, 2); if (f < 0) continue; long r = S(sREAD, f, one, 512); if (r == 512 && !memcmp(one, "BENCH STICK", 11)) { disk = d; return f; } S(sCLOSE, f); } return -1; }
int main_(void) {
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(1000); put("BENCH: ready\n");
    int f = -1; for (int i = 0; i < 300 && (f = stick()) < 0; i++) msleep(200);
    char path[512] = {0}; port s = io_find("IOUSBHostInterface", ""); if (s) io_registry_entry_get_path(s, "IOService", path); put("BENCH: %s\n", path);
    put("BENCH: stick is disk%d\n", (long)disk); CHECK("macOS sees the stick", f >= 0); if (f < 0) goto out;
    { u32 blocks = 0; S(sIOCTL, f, 0x40086419, buf); blocks = *(u32 *)buf; put("BENCH: %d blocks\n", (long)blocks); CHECK("of 32 MiB", blocks == 65536); }
    { int bad = 0; u64 t = now_ms(); for (int m = 1; m < 17 && !bad; m++) { long r = S(153, f, buf, sizeof buf, (u64)m << 20); if (r != sizeof buf) { put("BENCH: read %d\n", r); bad = 1; } for (u32 i = 0; i < sizeof buf / 4 && !bad; i++) if (((u32 *)buf)[i] != ((u32)m << 20) + i * 4 * 2654435761u) bad = 2; }
      put("BENCH: 16 MiB in %d ms\n", now_ms() - t); CHECK("16 MiB read right", !bad); }
    { u64 t = now_ms(); int bad = 0; for (int i = 0; i < 200; i++) if (S(153, f, one, 512, (u64)(5000 + i * 77) * 512) != 512) bad = 1; put("BENCH: 200 single blocks in %d ms\n", now_ms() - t); CHECK("single blocks", !bad); }
    { memset(one, 0, 512); memcpy(one, "written by mac", 14); long w = S(154, f, one, 512, 40000ul * 512); S(95, f); memset(one, 0, 512); S(153, f, one, 512, 40000ul * 512); CHECK("a block written and read back", w == 512 && !memcmp(one, "written by mac", 14)); }
    put("BENCH: pull it\n"); { long r = 512; for (int i = 0; i < 100 && r == 512; i++) { msleep(200); r = S(153, f, one, 512, (u64)i * 512); } put("BENCH: then %d\n", r); CHECK("gone when it is pulled", r != 512); } S(sCLOSE, f);
    for (int i = 0; i < 50 && io_find("IOUSBHostInterface", ""); i++) msleep(200); CHECK("nothing left of it", !io_find("IOUSBHostInterface", ""));
out: put("BENCH: DONE\n"); msleep(500); S(sREBOOT, 0x8, ""); for (;;) msleep(60000); }
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
