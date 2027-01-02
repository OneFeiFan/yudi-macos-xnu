// SPDX-License-Identifier: BSD-2-Clause-Patent
// XnuUsb.cpp is written for the byte channels of a newer xnulinux kernel. These
// are the same functions over the USB wire of xnu.ko, so that neither XNU nor
// that file has to change. REC cannot interrupt XNU here: a thread looks.
#include <IOKit/IOLib.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include <linux64/linux64.h>
#include <sys/errno.h>
#include <wire-abi.h>

extern "C" {
typedef void (*linux64_chan_handler_t)(void *arg);
int linux64_chan_open(unsigned int chan, linux64_chan_handler_t handler, void *arg);
void linux64_chan_close(unsigned int chan);
long linux64_chan_read(unsigned int chan, void *buffer, unsigned long size);
long linux64_chan_write(unsigned int chan, const void *bytes, unsigned long length);
unsigned int linux64_chan_state(unsigned int chan, unsigned long *in, unsigned long *out);
}

namespace {
enum { kOpen = 1, kHup = 2 };   // LINUX64_CHAN_*
struct {
    linux64_chan_handler_t handler;
    void *arg;
    uint32_t session;           // the one that this end is in, 0: none yet
    bool open, over, full, thread;
} link_;

uint32_t wire(uint32_t op, void *data, unsigned long size, uint32_t *session)
{
    wire_call c{WIRE_ABI, op, data, static_cast<uint32_t>(size > 0x80000000u ? 0x80000000u : size), 0, 0, {}, WIRE_USB, 0};
    linux64_buf_req q = {&c, sizeof c, 0};
    *session = 0;
    if (!linux64_hook) return 0;
    linux64_call2(static_cast<enum linux64_call>(YUDI_LINUX64_WIRE), reinterpret_cast<unsigned long>(&q), WIRE_ABI);
    if (q.result != WIRE_ABI) return 0;
    *session = c.session;
    return c.done;
}

// Once in a session, its end is the end of the stream: kHup until it is closed.
bool same(uint32_t session)
{
    if (!link_.open || link_.over) return false;
    if (!link_.session) link_.session = session;
    if (session && session == link_.session) return true;
    if (link_.session) link_.over = true;
    return false;
}

void look(void *, wait_result_t)
{
    unsigned quiet = 0;
    for (;;) {
        uint32_t session = 0, before = link_.session;
        const bool over = link_.over;
        const uint32_t waiting = wire(WIRE_STATUS, nullptr, 0, &session);
        const bool live = same(session);
        if (link_.open && link_.handler && ((live && (waiting || link_.full || before != link_.session)) || over != link_.over)) {
            link_.full = false;
            link_.handler(link_.arg);
            quiet = 0;
        } else {
            ++quiet;
        }
        // A disk asks for its next piece only after the last one.
        uint64_t until = 0;
        clock_interval_to_deadline(!live ? 100000 : quiet < 400 ? 100 : quiet < 2000 ? 1000 : 5000, kMicrosecondScale, &until);
        static int nobody;
        assert_wait_deadline(&nobody, THREAD_UNINT, until);
        thread_block(THREAD_CONTINUE_NULL);
    }
}
}

int linux64_chan_open(unsigned int, linux64_chan_handler_t handler, void *arg)
{
    if (link_.open) return -EBUSY;
    link_.handler = handler;
    link_.arg = arg;
    link_.session = 0;
    link_.over = link_.full = false;
    link_.open = true;
    thread_t t = nullptr;
    if (!link_.thread && kernel_thread_start(look, nullptr, &t) == KERN_SUCCESS) {
        link_.thread = true;
        thread_deallocate(t);
    }
    return 0;
}

void linux64_chan_close(unsigned int) { link_.open = false; }

long linux64_chan_read(unsigned int, void *buffer, unsigned long size)
{
    uint32_t session = 0;
    const uint32_t n = size ? wire(WIRE_RECEIVE, buffer, size, &session) : wire(WIRE_STATUS, nullptr, 0, &session);
    return same(session) && size ? n : 0;
}

long linux64_chan_write(unsigned int, const void *bytes, unsigned long length)
{
    uint32_t session = 0;
    if (!length) return 0;
    const uint32_t n = wire(WIRE_SEND_SOME, const_cast<void *>(bytes), length, &session);
    if (!same(session)) return -EPIPE;
    if (n < length) link_.full = true;
    return n;
}

unsigned int linux64_chan_state(unsigned int, unsigned long *in, unsigned long *out)
{
    uint32_t session = 0;
    const uint32_t waiting = wire(WIRE_STATUS, nullptr, 0, &session);
    const bool live = same(session);
    if (in) *in = live ? waiting : 0;
    if (out) *out = 0;
    return (live ? kOpen : 0) | (link_.over ? kHup : 0);
}
