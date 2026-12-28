// SPDX-License-Identifier: GPL-3.0
// Run against the actual REC append and HID delivery helpers. The host file
// is anonymous and never connected to a device. Only failures are injected.
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <sys/mman.h>
#include <unistd.h>

static int limit=-1, failure;
static unsigned writes;
static ssize_t append(int fd, const void *p, size_t n)
{
    ++writes;
    if (failure) {
        errno=failure;
        if (failure==EINTR) failure=0;
        return -1;
    }
    if (limit>=0) {
        assert((unsigned)limit<n);
        n=(size_t)limit;
        limit=-1;
    }
    return write(fd,p,n);
}
#define write append
#include "../source/graphics/display-bridge/bridge-keyboard.h"
#undef write
#include "../source/xnulinux/kexts/XnuInput/YudiKeyboardHID.h"

static_assert(sizeof(bridge_key_record)==8,"host input record");

// Model only Command and A. The actual helpers are responsible for decisions
// about retries, invalid markers, ordering and neutral reports.
struct Receiver {
    YudiKeyboardHID hid{};
    uint8_t modifiers=0, keys[6]={}, sent[8]={}, observed[8]={};
    unsigned presses=0, delivered=0, allocations=0, submissions=0;
    off_t cursor=0;
    bool noMemory=false, reject=false;

    void report(bool reset=false) {
        hid.report(modifiers,keys,sent,reset,[this](const uint8_t *bytes) {
            ++allocations;
            if (noMemory) return false;
            ++submissions;
            if (reject) return false;
            if (bytes[2] && !observed[2]) ++presses;
            memcpy(observed,bytes,sizeof observed);
            ++delivered;
            return true;
        });
    }
    void readFrom(int fd) {
        bridge_key_record e;
        while (pread(fd,&e,sizeof e,cursor)==(ssize_t)sizeof e) {
            cursor+=sizeof e;
            if (e.type==0) {
                if (YudiKeyboardHID::resetRecord(e.code,e.value)) report(true);
                else if (!e.code) report();
            } else if (e.type==1 && e.value!=2 && !hid.pendingRelease) {
                if (e.code==125) modifiers=e.value ? 8 : 0;
                if (e.code==30) keys[0]=e.value ? 4 : 0;
            }
        }
    }
    bool neutral() const {
        const uint8_t zero[8]={};
        return !memcmp(observed,zero,sizeof zero) && !memcmp(sent,zero,sizeof zero)
               && !modifiers && !keys[0] && !hid.pendingRelease;
    }
};
struct Channel {
    int fd=memfd_create("wake-test",MFD_CLOEXEC);
    bridge_keyboard keys{};
    Receiver guest;
    Channel() {
        assert(fd>=0);
        bridge_keyboard_start(&keys,fd);
        guest.readFrom(fd);
        assert(guest.neutral());
    }
    ~Channel() { close(fd); }
    void edge(unsigned code, bool down) {
        bridge_keyboard_key(&keys,fd,code,down);
        guest.readFrom(fd);
    }
    void disconnect() {
        bridge_keyboard_disconnect(&keys,fd);
        guest.readFrom(fd);
    }
    void tick() {
        bridge_keyboard_flush(&keys,fd);
        guest.readFrom(fd);
        if (guest.hid.pendingRelease) guest.report(true);
    }
    void fresh() {
        assert(guest.neutral() && guest.cursor==lseek(fd,0,SEEK_END));
        unsigned before=guest.presses;
        edge(30,true);edge(30,false);
        assert(guest.neutral() && guest.presses==before+1);
    }
};

static void lifecycle()
{
    Channel c;
    failure=EINTR;
    c.edge(125,true);c.edge(30,true);
    assert(c.guest.observed[0]==8 && c.guest.presses==1);
    unsigned before=writes;
    for (int i=0;i<5000;++i) c.tick();
    assert(writes==before && c.guest.observed[0]==8);
    c.disconnect();
    assert(c.guest.neutral() && c.guest.presses==1);
    before=writes;c.disconnect();assert(writes==before);
    c.edge(125,true);
    c.keys={}; // writer restart without an orderly disconnect
    bridge_keyboard_start(&c.keys,c.fd);c.tick();
    c.fresh();
}

static void shortWrites()
{
    for (int cut=0;cut<16;++cut) for (int mode=0;mode<3;++mode) {
        Channel c;
        c.edge(125,true);
        limit=cut;
        if (mode==2) c.edge(125,false);
        else c.edge(30,true);
        assert(c.keys.pending);
        if (mode==1) {
            c.keys={}; // startup also repairs the incomplete suffix
            bridge_keyboard_start(&c.keys,c.fd);
        } else {
            unsigned before=writes;
            c.edge(30,true);c.edge(30,false);
            assert(writes==before); // no text buffered during recovery
            limit=(int)c.keys.pad+5;
            c.tick();
            assert(c.keys.pending);
            failure=EAGAIN;
            before=writes;
            c.tick();c.tick();
            assert(writes==before+2); // one attempt per tick, no spin
            failure=0;
        }
        c.tick();
        assert(!c.keys.pending && !c.guest.presses);
        c.fresh();
    }
    Channel c;
    c.edge(125,true);
    failure=ENOSPC;
    c.disconnect();
    assert(c.keys.pending);
    c.edge(30,true);c.edge(30,false);
    failure=0;c.tick();c.fresh();
    assert(c.guest.presses==1);
}
static void failedHid()
{
    for (int mode=0;mode<2;++mode) {
        Channel c;
        c.edge(125,true);
        Receiver &g=c.guest;
        bool &fail=mode ? g.reject : g.noMemory;
        fail=true;
        c.edge(125,false);
        assert(g.hid.pendingRelease && g.sent[0]==8 && g.observed[0]==8);
        c.edge(30,true);c.edge(30,false);
        assert(!g.presses && g.hid.pendingRelease);
        assert(mode ? g.submissions>1 : g.submissions==1);
        fail=false;
        c.tick(); // no further input needed
        assert(g.neutral() && !g.presses);
        fail=true;
        c.edge(30,true);
        assert(g.hid.pendingRelease && !g.keys[0]);
        fail=false;
        c.tick();c.edge(30,false);
        assert(g.neutral() && !g.presses);
        c.fresh();
        c.edge(125,true);g.report(true); // guest input source gone
        assert(g.neutral());
    }
}
int main()
{
    lifecycle();shortWrites();failedHid();
    puts("WAKE-2 OK: disconnect, restart, held idle, 48 short-write cases, stalled writer, HID failures, no replay");
}
