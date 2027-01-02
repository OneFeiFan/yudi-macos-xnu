// SPDX-License-Identifier: GPL-3.0-or-later
// Producer end of the display socket, then the bridge's own input switch and
// XnuInput's own event handling, both cut from their sources by the test.
// Prints what macOS's event system would receive.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
extern "C" {
#include "protocol.h"
#include "socket_utils.h"
}
#include "anland_device.h"
#include "bridge-scroll.h"

using IOOptionBits = unsigned; using IOFixed = int32_t; using IOReturn = int;
enum { kIODirectionNone, kIOReturnSuccess = 0 };
enum : unsigned { kHIDDispatchOptionPhaseBegan = 1, kHIDDispatchOptionPhaseChanged = 2, kHIDDispatchOptionPhaseEnded = 4 };
struct IOBufferMemoryDescriptor {
    uint8_t bytes[16]; size_t size;
    static IOBufferMemoryDescriptor *withBytes(const void *p, size_t n, int) { auto *d = new IOBufferMemoryDescriptor; memcpy(d->bytes, p, n); d->size = n; return d; }
    void release() { delete this; }
};
struct XnuHIDDevice {
    const char *name;
    IOReturn handleReport(IOBufferMemoryDescriptor *r) {
        if (name[0] == 't') printf("tablet %d %d %d %d %d\n", r->bytes[0], r->bytes[1] | r->bytes[2] << 8, r->bytes[3] | r->bytes[4] << 8, int8_t(r->bytes[5]), int8_t(r->bytes[6]));
        else { printf("keys %d", r->bytes[0]); for (int i = 2; i < 8; ++i) if (r->bytes[i]) printf(" %d", r->bytes[i]); puts(""); }
        return 0;
    }
};
struct XnuScroll { void scroll(int32_t x, int32_t y, IOOptionBits o) { printf("scroll %d %d %s\n", x, y, o == 1 ? "began" : o == 2 ? "changed" : o == 4 ? "ended" : "plain"); } };
#include "xnuinput-defs.inc"
struct XnuInput {
    XnuHIDDevice keyboard{"keyboard"}, tablet{"tablet"}, *fKeyboard = &keyboard, *fTablet = &tablet;
    XnuScroll wheel, *fScroll = &wheel;
    uint8_t fModifiers = 0, fKeys[6] = {}, fLastKeyboard[8] = {}, fButtons = 0, fLastTablet[7] = {};
    int32_t fScrollX = 0, fScrollY = 0, fX = 0, fY = 0, fWheel = 0, fPan = 0;
    bool fFirstTablet = true, fTouchDown = false, fTouchUp = false, fGesture = false, fGestureBegan = false;
    XnuHIDDevice media{"media"}, *fMedia = &media;
    uint8_t fPressed = 0, fReported = 0;
    void event(const Event &e); void report(); void scrollReport(); void buttonsReport(); void padEvent(const Event &) {}
    bool tabletReport(int32_t px, int32_t py, uint8_t buttons, int8_t wheel, int8_t pan);
};
#include "xnuinput-body.inc"

static XnuInput input;
static double wheel_accum;
static void emit_rec(uint16_t t, uint16_t c, int32_t v) { input.event(Event{t, c, v}); }
static void syn() { emit_rec(0, 0, 0); }
static struct { int dstw = 2880, dsth = 1800; } b;
static void feed(const anland_device_input_t &ev)
{
#include "bridge-switch.inc"
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    setvbuf(stdout, nullptr, _IOLBF, 0);
    for (unsigned u = 0; u < 256; ++u) if (hidToLinux[u] && !linuxToHid[hidToLinux[u]]) linuxToHid[hidToLinux[u]] = uint8_t(u);
    int s = socket(AF_UNIX, SOCK_STREAM, 0), fds[5], dma[8];
    sockaddr_un a{}; a.sun_family = AF_UNIX; strcpy(a.sun_path, argv[1]);
    for (int i = 0; connect(s, reinterpret_cast<sockaddr *>(&a), sizeof a); ++i) { assert(i < 200); usleep(50000); }
    ctrl_msg h{CTRL_MSG_PRODUCER_HELLO, 0}; screen_info info;
    assert(!send_all(s, &h, sizeof h) && !recv_all(s, &h, sizeof h) && h.type == CTRL_MSG_SCREEN_INFO && !recv_all(s, &info, sizeof info));
    printf("screen %u %u\n", info.width, info.height); b.dstw = int(info.width); b.dsth = int(info.height);
    h = {CTRL_MSG_PICKUP_FDS, 0};
    int n = 5;
    assert(!send_all(s, &h, sizeof h) && recv_fds(s, &h, sizeof h, fds, 5, &n) >= 0 && h.type == CTRL_MSG_FDS_READY && n == 5);
    data_msg m; n = 8;
    assert(recv_fds(fds[2], &m, sizeof m, dma, 8, &n) >= 0 && m.type == DATA_MSG_BUFS_READY);
    for (uint32_t left = m.size; left;) { char c; assert(read(fds[2], &c, 1) == 1); --left; }
    puts("ready");
    while (!recv_all(fds[2], &m, sizeof m)) {
        InputEvent e;
        assert(m.type == DATA_MSG_INPUT_EVENT && m.size == sizeof e && !recv_all(fds[2], &e, sizeof e));
        anland_device_input_t ev{};
        memcpy(&ev, &e, sizeof e < sizeof ev ? sizeof e : sizeof ev);
        feed(ev);
    }
    puts("closed");
}
