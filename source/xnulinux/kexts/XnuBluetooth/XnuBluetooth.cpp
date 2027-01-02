// SPDX-License-Identifier: BSD-2-Clause-Patent
// The tablet's Bluetooth controller for macOS's own bluetoothd. REC keeps the
// chip running and hands over its H4 packets (wire-abi.h). QbtTty.c shows them as
// the serial controller /dev/cu.BLTH, and ErhaiBtHciShim.h answers what
// bluetoothd asks only Broadcom chips. Nothing here knows more of Bluetooth.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOService.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include <linux64/linux64.h>
#include <sys/errno.h>
#include <wire-abi.h>
#include "qbt_transport.h"
#include "HciH4.h"
// The kernel has no <new>.
void *operator new(size_t, void *) noexcept;
#include "ErhaiBtHciShim.h"

using sm8750bt::ErhaiBtHciShim;

namespace {
constexpr uint32_t kBaud = 3200000;     // for the record: there is no line here
constexpr uint32_t kPiece = 4096;

uint32_t wire(uint32_t op, void *data, uint32_t size, uint32_t *session, uint8_t *address = nullptr)
{
    wire_call c{WIRE_ABI, op, data, size, 0, 0, {}, WIRE_BLUETOOTH, 0};
    linux64_buf_req q = {&c, sizeof c, 0};
    *session = 0;
    if (!linux64_hook) return 0;
    linux64_call2(static_cast<enum linux64_call>(YUDI_LINUX64_WIRE), reinterpret_cast<unsigned long>(&q), WIRE_ABI);
    if (q.result != WIRE_ABI) return 0;
    *session = c.session;
    if (address) __builtin_memcpy(address, c.address, 6);
    return c.done;
}
}

class XnuBluetooth final : public IOService {
    OSDeclareDefaultStructors(XnuBluetooth)
    ErhaiBtHciShim *shim = nullptr;
    IOLock *lock = nullptr;
    IOService *radio = nullptr;
    uint8_t *held = nullptr;            // from the chip, until the serial device has room
    uint32_t have = 0, session = 0;
    bool kicked = false, attached = false, published = false;
    uint64_t sent = 0, received = 0;

    static void wake(void *self)
    {
        auto *b = static_cast<XnuBluetooth *>(self);
        IOLockLock(b->lock);
        b->kicked = true;
        IOLockWakeup(b->lock, &b->kicked, true);
        IOLockUnlock(b->lock);
    }
    // The chip stays up, whatever macOS thinks of its switch: bluetoothd resets
    // it each time it opens the device.
    static int power(void *self, bool on)
    {
        if (!on) return ENOTSUP;
        static_cast<XnuBluetooth *>(self)->answer = true;
        wake(self);
        return 0;
    }
    bool answer = false;

    bool publish(const uint8_t address[6]);
    bool pump();
    void run();
    static void thread(void *self, wait_result_t) { static_cast<XnuBluetooth *>(self)->run(); }

public:
    bool start(IOService *provider) override;
};
OSDefineMetaClassAndStructors(XnuBluetooth, IOService)

bool XnuBluetooth::start(IOService *provider)
{
    if (!IOService::start(provider)) return false;
    lock = IOLockAlloc();
    held = static_cast<uint8_t *>(IOMallocZeroData(kPiece));
    void *memory = IOMallocZeroData(sizeof(ErhaiBtHciShim));
    if (!lock || !held || !memory) return false;
    shim = ::new (memory) ErhaiBtHciShim();
    thread_t t = nullptr;
    if (kernel_thread_start(&XnuBluetooth::thread, this, &t) != KERN_SUCCESS) return false;
    thread_deallocate(t);
    return true;        // never unloaded
}

// What bluetoothd and BlueTool look for: a service and a device tree node named
// bluetooth, a serial transport (3) and the address.
bool XnuBluetooth::publish(const uint8_t address[6])
{
    const uint32_t encoding = 3;
    auto fill = [&](IORegistryEntry *e) {
        return e->setProperty("device_type", const_cast<char *>("bluetooth"), 10) &&
               e->setProperty("transport-encoding", const_cast<uint32_t *>(&encoding), sizeof encoding) &&
               e->setProperty("transport-speed", const_cast<uint32_t *>(&kBaud), sizeof kBaud) &&
               e->setProperty("local-mac-address", const_cast<uint8_t *>(address), 6);
    };
    if (IORegistryEntry *node = IORegistryEntry::fromPath("/arm-io/bluetooth", gIODTPlane)) {
        fill(node);
        node->release();
    } else {
        IORegistryEntry *parent = IORegistryEntry::fromPath("/arm-io", gIODTPlane);
        if (!parent) parent = IORegistryEntry::fromPath("/", gIODTPlane);
        auto *made = new IOService;
        if (parent && made && made->init()) {
            made->setName("bluetooth", gIODTPlane);
            if (!fill(made) || !made->attachToParent(parent, gIODTPlane)) IOLog("XnuBluetooth: no device tree node\n");
        }
        OSSafeReleaseNULL(made);        // the plane keeps it
        OSSafeReleaseNULL(parent);
    }
    if (IORegistryEntry *chosen = IORegistryEntry::fromPath("/chosen", gIODTPlane)) {
        chosen->setProperty("mac-address-bluetooth0", const_cast<uint8_t *>(address), 6);
        chosen->release();
    }
    radio = new IOService;
    if (!radio || !radio->init()) return false;
    radio->setName("bluetooth");
    if (!fill(radio) || !radio->setProperty("device_type", "bluetooth") || !radio->attach(IOService::getPlatform())) return false;
    radio->registerService();
    return true;
}

// Returns whether anything moved.
bool XnuBluetooth::pump()
{
    const auto give = [this](const uint8_t *p, size_t n) -> size_t {
        const size_t taken = qbt_transport_receive(p, static_cast<uint32_t>(n));
        received += taken;
        return taken;
    };
    const auto own = [&] { // the shim's answers go between two packets of the chip
        if (shim->rxFramer.pos == 0 && shim->rxAvailable()) (void)shim->drainRx(give);
    };
    const bool now = qbt_transport_active();
    if (now != attached) {
        if (!now) shim->resetSession();
        attached = now;
    }
    bool moved = false;
    uint32_t seen = 0;
    (void)shim->drainHeldRx(give);
    own();
    if (have < kPiece) {
        const uint32_t n = wire(WIRE_RECEIVE, held + have, kPiece - have, &seen);
        have += n;
        moved |= n != 0;
        if (!seen || seen != session) return moved;  // run() sees to it
    }
    while (have && !(shim->rxFramer.pos == 0 && shim->rxAvailable())) {
        const size_t taken = attached ? shim->forwardRealRx(held, have, give) : have;
        if (!taken) break;
        have -= static_cast<uint32_t>(taken);
        __builtin_memmove(held, held + taken, have);
        moved = true;
        own();
    }
    if (!attached) {
        qbt_transport_finish_close();
        return moved;
    }
    for (unsigned n = 0; n < 64; ++n) {
        own();
        const int action = shim->pullFrame([](uint8_t *to, uint32_t max) { return qbt_transport_tx_take(to, max); });
        if (!action) break;
        moved = true;
        if (action == 2) continue;      // answered here
        const uint32_t size = static_cast<uint32_t>(shim->txHave);
        if (wire(WIRE_SEND, shim->txBuf, size, &seen) != size) break;     // full, or the chip is gone: the frame stays
        ++sent;
        shim->consumeForwarded();
    }
    if (__atomic_load_n(&qbt_transport_drain_waiters, __ATOMIC_ACQUIRE) && !shim->txPending()) (void)qbt_transport_wire_idle();
    return moved;
}

void XnuBluetooth::run()
{
    thread_set_thread_name(current_thread(), "xnu-bluetooth");
    unsigned idle = 0;
    for (;;) {
        uint32_t seen = 0;
        uint8_t address[6] = {};
        (void)wire(WIRE_STATUS, nullptr, 0, &seen, address);
        if (seen != session) {
            if (seen && !published) {
                shim->resetController();
                const qbt_transport_ops ops = {this, wake, power};
                if (!publish(address) || qbt_transport_init(&ops)) {
                    IOLog("XnuBluetooth: cannot be published\n");
                    return;
                }
                published = true;
                publishResource("XnuBluetoothStack", this);
            } else if (published) {
                qbt_transport_boot_pending();
            }
            session = seen;
            have = 0;
            if (session) shim->resetController();
            if (published) qbt_transport_boot_result(session ? 0 : EIO, "REC", kBaud);
            IOLog("XnuBluetooth: controller %s\n", session ? "ready" : "gone");
        }
        if (answer) {
            answer = false;
            qbt_transport_power_result(true, session ? 0 : EIO, "REC", kBaud);
        }
        idle = session && published && pump() ? 0 : idle + 1;
        // REC has no way to call, so look often while something happens. A
        // millisecond is less than any connection interval.
        const unsigned ms = !session ? 250 : idle < 100 ? 1 : attached ? 4 : 50;
        uint64_t until = 0;
        clock_interval_to_deadline(ms, kMillisecondScale, &until);
        IOLockLock(lock);
        if (!kicked) (void)IOLockSleepDeadline(lock, &kicked, *reinterpret_cast<AbsoluteTime *>(&until), THREAD_UNINT);
        kicked = false;
        IOLockUnlock(lock);
    }
}

extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
