// SPDX-License-Identifier: APSL-2.0
// XnuUsb: a transport under Apple's AppleUSBVHCI host controller (macOS 27.3). The controller speaks its 16-byte
// messages to a device side: a Linux process at the other end of byte channel 2 that holds the real USB device
// (tools/hosted/xnu-usb). Boot-arg xnuusb=1 turns it on; the controller is made when the process says hello.
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOInterruptEventSource.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#include <kern/thread.h>
#include <string.h>

extern "C" {
typedef void (*linux64_chan_handler_t)(void *arg);
int linux64_chan_open(unsigned int chan, linux64_chan_handler_t handler, void *arg);
void linux64_chan_close(unsigned int chan);
long linux64_chan_read(unsigned int chan, void *buffer, unsigned long size);
long linux64_chan_write(unsigned int chan, const void *bytes, unsigned long length);
unsigned int linux64_chan_state(unsigned int chan, unsigned long *in, unsigned long *out);
}

#include "USBVHCIABI.h"

namespace StandardUSBVHCI { struct VHCIMessage { uint16_t op, status; uint32_t arg; uint64_t payload; }; }
// enums of the kernelcache passed by value: a struct of one word has the same mangling and the same register
struct AppleUSBVHCI::tQueueIndex { uint32_t v; };
struct AppleUSBVHCI::tInterruptMask { uint32_t v; };
using StandardUSBVHCI::VHCIMessage;
static_assert(sizeof(VHCIMessage) == 16, "VHCIMessage");

#define XU_LOG(...) IOLog("XnuUsb: " __VA_ARGS__)
static uint32_t gLevel;
#define XU_DBG(...) do { if (gLevel > 1) IOLog("XnuUsb: " __VA_ARGS__); } while (0)

enum { kChan = 2, kChanOpen = 1, kChanHup = 2, kMagic = 0x5855, kRxBytes = 17 << 20, kTxBytes = 2 << 20 };
enum { kMsg = 1, kOutData = 2, kInWant = 3, kInData = 4, kOutDone = 5, kCancel = 6, kHello = 7 };
struct Frame { uint16_t magic; uint8_t kind, queue; uint32_t length; };
struct Xfer { uint32_t sel, seq, a, b; };   // kOutData/kInWant: a = length; kInData/kOutDone: a = status, b = bytes

class XnuUsb;
class XnuUsbHC;
class XnuUsbBufferQueue;

static struct {
    IOLock *txLock, *wakeLock, *tableLock, *replyLock;
    uint32_t replies;
    uint8_t *tx, *rx;
    size_t txLength, rxLength;
    bool open, peer;
    int wake;
    XnuUsb *nub;
    XnuUsbHC *hc;
    XnuUsbBufferQueue *buffers[64];
} gLink;

static void linkFlush()
{
    while (gLink.txLength) {
        long n = linux64_chan_write(kChan, gLink.tx, gLink.txLength);
        if (n <= 0)
            break;
        gLink.txLength -= n;
        memmove(gLink.tx, gLink.tx + n, gLink.txLength);
    }
}

// one frame: header, a fixed part, and length bytes of md from offset (or of data)
static bool linkSend(uint8_t kind, uint8_t queue, const void *fixed, size_t fixedLength, IOMemoryDescriptor *md = nullptr,
    uint64_t offset = 0, size_t length = 0)
{
    bool ok = false;
    IOLockLock(gLink.txLock);
    if (gLink.peer && gLink.txLength + sizeof(Frame) + fixedLength + length <= kTxBytes) {
        Frame f = { kMagic, kind, queue, static_cast<uint32_t>(fixedLength + length) };
        uint8_t *p = gLink.tx + gLink.txLength;
        memcpy(p, &f, sizeof(f));
        memcpy(p + sizeof(f), fixed, fixedLength);
        ok = !length || md->readBytes(offset, p + sizeof(f) + fixedLength, length) == length;
        if (ok) {
            gLink.txLength += sizeof(f) + fixedLength + length;
            linkFlush();
        }
    }
    IOLockUnlock(gLink.txLock);
    return ok;
}

class XnuUsbMessageQueue : public AppleUSBVHCIMessageQueue {
    OSDeclareDefaultStructors(XnuUsbMessageQueue)
public:
    uint32_t fIndex;
    IOReturn sendMessage(StandardUSBVHCI::VHCIMessage const*, unsigned int) override;
};

class XnuUsbEventQueue : public AppleUSBVHCIEventQueue {
    OSDeclareDefaultStructors(XnuUsbEventQueue)
public:
    enum { kRing = 256 };
    IOLock *fLock;
    VHCIMessage fRing[kRing];
    uint32_t fHead, fTail;
    bool init() override;
    void free() override;
    void receive(const VHCIMessage *message);
    const StandardUSBVHCI::VHCIMessage* getNextEvent() override;
};

class XnuUsbBufferQueue : public AppleUSBVHCIBufferQueue {
    OSDeclareDefaultStructors(XnuUsbBufferQueue)
public:
    enum { kRing = 64 };
    struct Pend { uint32_t seq; IOMemoryDescriptor *md; uint64_t offset, length; };
    IOLock *fLock;
    uint32_t fSel, fSeq;
    bool fCopying;
    Pend fIn[kRing], fOut[kRing];
    uint32_t fInHead, fInTail, fOutHead, fOutTail;
    VHCIMessage fEvents[kRing], fCurrent;
    uint32_t fEventHead, fEventTail;
    void (*fAction)(OSObject *, void *);
    OSObject *fOwner;
    void *fContext;
    bool init() override;
    void free() override;
    void close() override;
    void registerCompletionAction(void (*)(OSObject *, void *), OSObject *, void *) override;
    void done(bool in, const Xfer *x, const uint8_t *data, size_t length);
    void pump();
    void drop();
    IOReturn transferBuffer(IOMemoryDescriptor*, unsigned long long, unsigned long long, unsigned int) override;
    IOReturn cancelBuffers() override;
    uint32_t getPendingBufferCount(unsigned int) override;
    const StandardUSBVHCI::VHCIMessage* getNextEvent() override;
    void checkForEvents() override;
};

class XnuUsbHC : public AppleUSBVHCI {
    OSDeclareDefaultStructors(XnuUsbHC)
public:
    XnuUsbEventQueue *fEvents[5];
    bool start(IOService *provider) override;
    void free() override;
    void processInterrupts(AppleUSBVHCI::tInterruptMask, bool) override;
    void fire();
    AppleUSBVHCIMessageQueue* createMessageQueue(AppleUSBVHCI::tQueueIndex) override;
    AppleUSBVHCIEventQueue* createEventQueue(AppleUSBVHCI::tQueueIndex) override;
    AppleUSBVHCIBufferQueue* createBufferQueue(StandardUSBVHCI::VHCIMessage const*) override;
};

class XnuUsb : public IOService {
    OSDeclareDefaultStructors(XnuUsb)
public:
    bool start(IOService *provider) override;
    static void chanEvent(void *);
    static void linkThread(void *, wait_result_t);
    void frame(const Frame *f, const uint8_t *body);
};

OSDefineMetaClassAndStructors(XnuUsb, IOService)
OSDefineMetaClassAndStructors(XnuUsbHC, AppleUSBVHCI)
OSDefineMetaClassAndStructors(XnuUsbMessageQueue, AppleUSBVHCIMessageQueue)
OSDefineMetaClassAndStructors(XnuUsbEventQueue, AppleUSBVHCIEventQueue)
OSDefineMetaClassAndStructors(XnuUsbBufferQueue, AppleUSBVHCIBufferQueue)

// messages to the device side
IOReturn XnuUsbMessageQueue::sendMessage(VHCIMessage const *message, unsigned int)
{
    if (!message)
        return kIOReturnBadArgument;
    XU_DBG("send q%u %04x arg %#x payload %#llx\n", fIndex, message->op, message->arg, message->payload);
    bool command = fIndex == 0 && !(message->op & 0x4000);
    IOLockLock(gLink.replyLock);
    uint32_t before = gLink.replies;
    IOLockUnlock(gLink.replyLock);
    if (!linkSend(kMsg, fIndex, message, sizeof(*message)))
        return kIOReturnNotReady;
    if (command) {   // the sender looks for the reply once, then every 10 ms: let it be there the first time
        AbsoluteTime deadline;
        clock_interval_to_deadline(20, kMillisecondScale, &deadline);
        IOLockLock(gLink.replyLock);
        if (gLink.replies == before)
            IOLockSleepDeadline(gLink.replyLock, &gLink.replies, deadline, THREAD_UNINT);
        IOLockUnlock(gLink.replyLock);
    }
    return kIOReturnSuccess;
}

// messages from the device side
bool XnuUsbEventQueue::init()
{
    if (!AppleUSBVHCIEventQueue::init())
        return false;
    fLock = IOLockAlloc();
    fHead = fTail = 0;
    return fLock != nullptr;
}

void XnuUsbEventQueue::free()
{
    if (fLock)
        IOLockFree(fLock);
    AppleUSBVHCIEventQueue::free();
}

void XnuUsbEventQueue::receive(const VHCIMessage *message)
{
    IOLockLock(fLock);
    if (fTail - fHead < kRing - 2)
        fRing[fTail++ % kRing] = *message;
    else
        XU_LOG("event queue full, %#x dropped\n", message->op);
    IOLockUnlock(fLock);
}

const VHCIMessage *XnuUsbEventQueue::getNextEvent()
{
    const VHCIMessage *m = nullptr;
    IOLockLock(fLock);
    if (fHead != fTail)
        m = &fRing[fHead++ % kRing];
    IOLockUnlock(fLock);
    return m;
}

// an endpoint's data
bool XnuUsbBufferQueue::init()
{
    if (!AppleUSBVHCIBufferQueue::init())
        return false;
    fLock = IOLockAlloc();
    fSeq = fInHead = fInTail = fOutHead = fOutTail = fEventHead = fEventTail = 0;
    fCopying = false;
    fAction = nullptr;
    fOwner = nullptr;
    fContext = nullptr;
    return fLock != nullptr;
}

void XnuUsbBufferQueue::free()
{
    if (fLock) {
        drop();
        IOLockFree(fLock);
    }
    AppleUSBVHCIBufferQueue::free();
}

void XnuUsbBufferQueue::registerCompletionAction(void (*action)(OSObject *, void *), OSObject *owner, void *context)
{
    IOLockLock(fLock);
    fAction = action;
    fOwner = owner;
    fContext = context;
    IOLockUnlock(fLock);
    AppleUSBVHCIBufferQueue::registerCompletionAction(action, owner, context);
}

void XnuUsbBufferQueue::close()
{
    bool listed = false;
    IOLockLock(gLink.tableLock);
    for (auto &b : gLink.buffers)
        if (b == this) {
            b = nullptr;
            listed = true;
        }
    IOLockUnlock(gLink.tableLock);
    drop();
    AppleUSBVHCIBufferQueue::close();
    if (listed)
        release();   // the table's
}

void XnuUsbBufferQueue::drop()
{
    IOMemoryDescriptor *mds[kRing];
    unsigned n = 0;
    IOLockLock(fLock);
    while (fCopying)   // done() is writing into a buffer its owner takes back when this returns
        IOLockSleep(fLock, &fCopying, THREAD_UNINT);
    while (fInHead != fInTail)
        mds[n++] = fIn[fInHead++ % kRing].md;
    fOutHead = fOutTail;
    fEventHead = fEventTail;
    IOLockUnlock(fLock);
    while (n)
        if (mds[--n])
            mds[n]->release();
}

IOReturn XnuUsbBufferQueue::transferBuffer(IOMemoryDescriptor *md, unsigned long long offset, unsigned long long length, unsigned int direction)
{
    bool out = direction == 2;
    IOLockLock(fLock);
    uint32_t &head = out ? fOutHead : fInHead, &tail = out ? fOutTail : fInTail;
    if (tail - head >= kRing) {
        IOLockUnlock(fLock);
        return kIOReturnNoSpace;
    }
    Xfer x = { fSel, ++fSeq, static_cast<uint32_t>(length), 0 };
    XU_DBG("%#x: %s %llu seq %u\n", fSel, out ? "out" : "in", length, x.seq);
    bool sent = out ? linkSend(kOutData, 0, &x, sizeof(x), md, offset, md ? length : 0) : linkSend(kInWant, 0, &x, sizeof(x));
    if (sent) {
        (out ? fOut : fIn)[tail++ % kRing] = { x.seq, out ? nullptr : md, offset, length };
        if (!out && md)
            md->retain();
    }
    IOLockUnlock(fLock);
    if (sent)
        return kIOReturnSuccess;
    XU_LOG("%#x: no room or no peer for %s %llu\n", fSel, out ? "out" : "in", length);
    return kIOReturnNoResources;
}

void XnuUsbBufferQueue::done(bool in, const Xfer *x, const uint8_t *data, size_t length)
{
    IOMemoryDescriptor *md = nullptr;
    uint64_t offset = 0, bytes = in ? length : x->b;
    bool found = false;
    IOLockLock(fLock);
    uint32_t &head = in ? fInHead : fOutHead, tail = in ? fInTail : fOutTail;
    Pend *p = head != tail ? &(in ? fIn : fOut)[head % kRing] : nullptr;
    if (p && p->seq == x->seq) {
        found = true;
        md = p->md;
        offset = p->offset;
        if (bytes > p->length)
            bytes = p->length;
        head++;
        fCopying = true;
    }
    IOLockUnlock(fLock);
    XU_DBG("%#x: %s done seq %u status %u bytes %llu%s\n", fSel, in ? "in" : "out", x->seq, x->a, bytes, found ? "" : " (not pending)");
    if (!found)
        return;   // cancelled meanwhile
    if (md) {
        if (bytes && md->writeBytes(offset, data, bytes) != bytes)
            XU_LOG("%#x: writeBytes %llu failed\n", fSel, bytes);
        md->release();
    }
    IOLockLock(fLock);
    if (fEventTail - fEventHead < kRing)
        fEvents[fEventTail++ % kRing] = { 0x1006, static_cast<uint16_t>(x->a), fSel, bytes };
    fCopying = false;
    IOLockWakeup(fLock, &fCopying, false);
    IOLockUnlock(fLock);
}

IOReturn XnuUsbBufferQueue::cancelBuffers()
{
    Xfer x = { fSel, 0, 0, 0 };
    XU_DBG("%#x: cancel\n", fSel);
    drop();
    linkSend(kCancel, 0, &x, sizeof(x));
    return kIOReturnSuccess;
}

uint32_t XnuUsbBufferQueue::getPendingBufferCount(unsigned int mask)
{
    IOLockLock(fLock);
    uint32_t n = ((mask & 1) ? fInTail - fInHead : 0) + ((mask & 2) ? fOutTail - fOutHead : 0);
    IOLockUnlock(fLock);
    return n;
}

const VHCIMessage *XnuUsbBufferQueue::getNextEvent()
{
    const VHCIMessage *m = nullptr;
    IOLockLock(fLock);
    if (fEventHead != fEventTail) {
        fCurrent = fEvents[fEventHead++ % kRing];
        m = &fCurrent;
    }
    IOLockUnlock(fLock);
    return m;
}

void XnuUsbBufferQueue::checkForEvents() { pump(); }

// on the work loop: the owner takes the events that came
void XnuUsbBufferQueue::pump()
{
    IOLockLock(fLock);
    uint32_t n = fEventTail - fEventHead;
    auto action = fAction;
    OSObject *owner = fOwner;
    void *context = fContext;
    if (owner)
        owner->retain();
    IOLockUnlock(fLock);
    while (action && owner && n--) {
        IOLockLock(fLock);
        bool more = fEventHead != fEventTail && fAction == action;
        IOLockUnlock(fLock);
        if (!more)
            break;
        action(owner, context);
    }
    if (owner)
        owner->release();
}

// the controller; gLink.hc is read and retained under the table's lock
static void linkSetHC(XnuUsbHC *hc)
{
    IOLockLock(gLink.tableLock);
    gLink.hc = hc;
    IOLockUnlock(gLink.tableLock);
}

static XnuUsbHC *linkCopyHC(bool take = false)
{
    IOLockLock(gLink.tableLock);
    XnuUsbHC *hc = gLink.hc;
    if (hc)
        hc->retain();
    if (take)
        gLink.hc = nullptr;
    IOLockUnlock(gLink.tableLock);
    return hc;
}

bool XnuUsbHC::start(IOService *provider)
{
    *reinterpret_cast<uint32_t *>(reinterpret_cast<uint8_t *>(this) + 0x504) |= 5;   // as AppleUSBVHCIRSM::start
    linkSetHC(this);   // the replies to what start() sends come through it
    if (!AppleUSBVHCI::start(provider)) {
        XU_LOG("the controller did not start\n");
        linkSetHC(nullptr);
        return false;
    }
    registerService(0);
    XU_LOG("controller started\n");
    return true;
}

void XnuUsbHC::free()
{
    for (auto &e : fEvents)
        OSSafeReleaseNULL(e);
    AppleUSBVHCI::free();
}

void XnuUsbHC::fire()
{
    uint8_t *me = reinterpret_cast<uint8_t *>(this);
    IOInterruptEventSource *source = *reinterpret_cast<IOInterruptEventSource **>(me + 0x600);
    if (source && me[0x608])
        source->interruptOccurred(nullptr, nullptr, 0);
}

void XnuUsbHC::processInterrupts(AppleUSBVHCI::tInterruptMask mask, bool one)
{
    XnuUsbBufferQueue *queues[64];
    unsigned n = 0;
    IOLockLock(gLink.tableLock);
    for (auto b : gLink.buffers)
        if (b) {
            b->retain();
            queues[n++] = b;
        }
    IOLockUnlock(gLink.tableLock);
    for (unsigned i = 0; i < n; i++) {
        queues[i]->pump();
        queues[i]->release();
    }
    AppleUSBVHCI::processInterrupts(mask, one);
}

AppleUSBVHCIMessageQueue *XnuUsbHC::createMessageQueue(AppleUSBVHCI::tQueueIndex index)
{
    XnuUsbMessageQueue *q = OSTypeAlloc(XnuUsbMessageQueue);
    if (q && !q->init()) {
        q->release();
        q = nullptr;
    }
    if (q)
        q->fIndex = index.v;
    return q;
}

AppleUSBVHCIEventQueue *XnuUsbHC::createEventQueue(AppleUSBVHCI::tQueueIndex index)
{
    XnuUsbEventQueue *q = OSTypeAlloc(XnuUsbEventQueue);
    if (q && !q->init()) {
        q->release();
        q = nullptr;
    }
    if (q && index.v < 5) {
        q->retain();
        fEvents[index.v] = q;
    }
    return q;
}

AppleUSBVHCIBufferQueue *XnuUsbHC::createBufferQueue(VHCIMessage const *open)
{
    XnuUsbBufferQueue *q = OSTypeAlloc(XnuUsbBufferQueue);
    if (q && !q->init()) {
        q->release();
        q = nullptr;
    }
    if (!q)
        return nullptr;
    q->fSel = open->arg;
    bool placed = false;
    XnuUsbBufferQueue *stale = nullptr;
    IOLockLock(gLink.tableLock);
    for (auto &b : gLink.buffers)
        if (b && b->fSel == q->fSel) {
            stale = b;
            b = nullptr;
        }
    for (auto &b : gLink.buffers)
        if (!b && !placed) {
            q->retain();
            b = q;
            placed = true;
        }
    IOLockUnlock(gLink.tableLock);
    if (stale)
        stale->release();
    XU_LOG("endpoint %#x opened (%#llx)\n", q->fSel, open->payload);
    if (!placed) {
        q->release();
        return nullptr;
    }
    return q;
}

// the link
void XnuUsb::chanEvent(void *)
{
    IOLockLock(gLink.wakeLock);
    gLink.wake = 1;
    IOLockWakeup(gLink.wakeLock, &gLink.wake, true);
    IOLockUnlock(gLink.wakeLock);
}

void XnuUsb::frame(const Frame *f, const uint8_t *body)
{
    XnuUsbHC *hc = linkCopyHC();
    if (f->kind == kHello) {
        XU_LOG("the device side says hello\n");
        IOLockLock(gLink.txLock);
        gLink.peer = true;
        IOLockUnlock(gLink.txLock);
        if (!hc)
            registerService(0);
    } else if (f->kind == kMsg && f->length == sizeof(VHCIMessage) && f->queue < 5 && hc && hc->fEvents[f->queue]) {
        VHCIMessage m;
        memcpy(&m, body, sizeof(m));
        XU_DBG("recv q%u %04x st %u arg %#x payload %#llx\n", f->queue, m.op, m.status, m.arg, m.payload);
        hc->fEvents[f->queue]->receive(&m);
        if (m.op & 0x8000) {
            IOLockLock(gLink.replyLock);
            gLink.replies++;
            IOLockWakeup(gLink.replyLock, &gLink.replies, false);
            IOLockUnlock(gLink.replyLock);
        }
        hc->fire();
    } else if ((f->kind == kInData || f->kind == kOutDone) && f->length >= sizeof(Xfer) && hc) {
        Xfer x;
        memcpy(&x, body, sizeof(x));
        XnuUsbBufferQueue *q = nullptr;
        IOLockLock(gLink.tableLock);
        for (auto b : gLink.buffers)
            if (b && b->fSel == x.sel) {
                q = b;
                q->retain();
                break;
            }
        IOLockUnlock(gLink.tableLock);
        if (q) {
            q->done(f->kind == kInData, &x, body + sizeof(x), f->length - sizeof(x));
            q->release();
            hc->fire();
        }
    } else {
        XU_LOG("frame kind %u queue %u length %u not taken\n", f->kind, f->queue, f->length);
    }
    OSSafeReleaseNULL(hc);
}

void XnuUsb::linkThread(void *arg, wait_result_t)
{
    XnuUsb *me = static_cast<XnuUsb *>(arg);
    for (;;) {
        unsigned long in = 0, out = 0;
        unsigned int state = 0;
        long n = 0;
        IOLockLock(gLink.txLock);
        if (!gLink.open && linux64_chan_open(kChan, chanEvent, nullptr) == 0)
            gLink.open = true;
        if (gLink.open) {
            n = linux64_chan_read(kChan, gLink.rx + gLink.rxLength, kRxBytes - gLink.rxLength);
            state = linux64_chan_state(kChan, &in, &out);
            linkFlush();
        }
        IOLockUnlock(gLink.txLock);
        if (n > 0) {
            gLink.rxLength += n;
            size_t at = 0;
            while (gLink.rxLength - at >= sizeof(Frame)) {
                Frame f;
                memcpy(&f, gLink.rx + at, sizeof(f));
                if (f.magic != kMagic || f.length > kRxBytes - sizeof(f)) {
                    XU_LOG("bad frame %#x %u: input dropped\n", f.magic, f.length);
                    at = gLink.rxLength;
                    break;
                }
                if (gLink.rxLength - at < sizeof(f) + f.length)
                    break;
                me->frame(&f, gLink.rx + at + sizeof(f));
                at += sizeof(f) + f.length;
            }
            gLink.rxLength -= at;
            memmove(gLink.rx, gLink.rx + at, gLink.rxLength);
            continue;
        }
        if (gLink.open && (state & kChanHup)) {
            XU_LOG("the device side left\n");
            IOLockLock(gLink.txLock);
            gLink.peer = false;
            gLink.txLength = 0;
            gLink.open = false;
            IOLockUnlock(gLink.txLock);
            gLink.rxLength = 0;
            linux64_chan_close(kChan);
            if (XnuUsbHC *hc = linkCopyHC(true)) {   // its commands fail from here on: a new one comes with the next hello
                hc->terminate(kIOServiceRequired | kIOServiceSynchronous);
                hc->release();
                XnuUsbBufferQueue *left[64];
                unsigned n = 0;
                IOLockLock(gLink.tableLock);
                for (auto &b : gLink.buffers)
                    if (b) {
                        left[n++] = b;
                        b = nullptr;
                    }
                IOLockUnlock(gLink.tableLock);
                while (n)
                    left[--n]->release();
                XU_LOG("controller terminated\n");
            }
            IOSleep(200);
            continue;
        }
        IOLockLock(gLink.wakeLock);
        if (!gLink.wake) {
            AbsoluteTime deadline;
            clock_interval_to_deadline(gLink.open ? 1000 : 200, kMillisecondScale, &deadline);
            IOLockSleepDeadline(gLink.wakeLock, &gLink.wake, deadline, THREAD_UNINT);
        }
        gLink.wake = 0;
        IOLockUnlock(gLink.wakeLock);
    }
}

bool XnuUsb::start(IOService *provider)
{
    PE_parse_boot_argn("xnuusb", &gLevel, sizeof(gLevel));
    if (!gLevel || !IOService::start(provider))
        return false;
    gLink.txLock = IOLockAlloc();
    gLink.wakeLock = IOLockAlloc();
    gLink.tableLock = IOLockAlloc();
    gLink.replyLock = IOLockAlloc();
    gLink.tx = static_cast<uint8_t *>(IOMalloc(kTxBytes));
    gLink.rx = static_cast<uint8_t *>(IOMalloc(kRxBytes));
    gLink.nub = this;
    thread_t thread;
    if (!gLink.tx || !gLink.rx || kernel_thread_start(linkThread, this, &thread) != KERN_SUCCESS)
        return false;
    thread_deallocate(thread);
    XU_LOG("waiting for the device side on channel %u\n", kChan);
    return true;
}

#include <mach/kmod.h>
extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
