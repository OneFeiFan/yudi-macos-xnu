// SPDX-License-Identifier: MIT
// What Apple's own drivers make of the cover's touchpad.
#include "iok.h"
static long number(port s, const char *key) { u64 v = 0; u32 n = 8; char k[128] = {0}; memcpy(k, key, len(key)); return s && !io_registry_entry_get_property_bytes(s, k, (char *)&v, &n) ? (long)v : -1; }
static port find(const char *cls) { port s = 0; for (int i = 0; i < 100 && !s; i++) { s = io_find(cls, ""); if (!s) msleep(100); } char path[512] = {0}; if (s) io_registry_entry_get_path(s, "IOService", path); put("BENCH: %s %s\n", cls, s ? path : "is not there"); return s; }
#define CHECK(what, ok) put("BENCH: %s %s\n", (ok) ? "ok  " : "FAIL", what)
// io_find() looks for the class of a provider, which these are for their user clients.
static port is(const char *cls) { static char q[256]; int k = 0; const char *p[] = {"<dict><key>IOProviderClass</key><string>", cls, "</string></dict>"}; for (int i = 0; i < 3; i++) for (const char *s = p[i]; *s; s++) q[k++] = *s; q[k] = 0; (void)q; return find(cls); }
int main_(void) {
    int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(1500); put("BENCH: ready\n");
    port pad = is("XnuTrackpad"), driver = is("AppleMultitouchTrackpadHIDEventDriver"), mt = is("AppleMultitouchDevice");
    CHECK("Apple's trackpad driver has it", pad && driver); CHECK("a multitouch device for the gestures", mt != 0);
    const char *keys[] = {"Family ID", "Sensor Rows", "Sensor Columns", "Sensor Surface Width", "Sensor Surface Height", "parser-type", "parser-options", "MT Built-In", "Max Packet Size"};
    for (int i = 0; i < 9; i++) put("BENCH: %s = %d\n", keys[i], number(mt, keys[i]));
    CHECK("its size in hundredths of a millimetre", number(mt, "Sensor Surface Width") == 10400 && number(mt, "Sensor Surface Height") == 6500);
    for (int i = 0; i < 150 && number(pad, "YudiFrames") < 33; i++) msleep(200);
    put("BENCH: frames %d refused %d feature reads %d\n", number(pad, "YudiFrames"), number(pad, "YudiFramesRefused"), number(pad, "YudiFeatureReads"));
    CHECK("every frame is taken", number(pad, "YudiFrames") >= 33 && !number(pad, "YudiFramesRefused")); CHECK("the properties were read", number(pad, "YudiFeatureReads") >= 5);
    put("BENCH: DONE\n"); msleep(500); S(sREBOOT, 0x8, ""); for (;;) msleep(60000); }
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
