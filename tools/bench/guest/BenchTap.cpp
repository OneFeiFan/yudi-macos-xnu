// SPDX-License-Identifier: MIT
// Listens to every HID event service as WindowServer's event system would and prints what Apple's drivers made of a report.
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/hidevent/IOHIDEventService.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <IOKit/pwr_mgt/RootDomain.h>
#include <mach/kmod.h>
extern "C" uint32_t evType(OSObject *) __asm("__ZN10IOHIDEvent7getTypeEv");
extern "C" int64_t evInt(OSObject *, uint32_t, uint32_t) __asm("__ZN10IOHIDEvent15getIntegerValueEjj");
extern "C" int32_t evFixed(OSObject *, uint32_t, uint32_t) __asm("__ZN10IOHIDEvent13getFixedValueEjj");
extern "C" OSArray *evChildren(OSObject *) __asm("__ZN10IOHIDEvent11getChildrenEv");
extern "C" uint8_t evPhase(OSObject *) __asm("__ZN10IOHIDEvent8getPhaseEv");

class BenchTap : public IOService {
    OSDeclareDefaultStructors(BenchTap)
    static int k(int32_t fixed) { return (int)((int64_t)fixed * 1000 / 65536); }
    static void show(OSObject *e, const char *who, int depth)
    {
        if (!e) return;
        const uint32_t t = evType(e), f = t << 16;
        switch (t) {
        case 3: IOLog("BENCHTAP %s key page=%lld usage=%#llx %s\n", who, evInt(e, f, 0), evInt(e, f | 1, 0), evInt(e, f | 2, 0) ? "down" : "up"); break;
        case 2: IOLog("BENCHTAP %s button mask=%#llx number=%lld state=%lld pressure=%d (1/1000)\n", who, evInt(e, f, 0), evInt(e, f | 1, 0), evInt(e, f | 4, 0), k(evFixed(e, f | 3, 0))); break;
        case 6: IOLog("BENCHTAP %s scroll x=%d y=%d (1/1000) phase=%#x\n", who, k(evFixed(e, f, 0)), k(evFixed(e, f | 1, 0)), evPhase(e)); break;
        case 17: IOLog("BENCHTAP %s pointer x=%d y=%d buttons=%#llx\n", who, k(evFixed(e, f, 0)), k(evFixed(e, f | 1, 0)), evInt(e, f | 3, 0)); break;
        case 11: IOLog("BENCHTAP %s digitizer x=%d y=%d range=%lld touch=%lld buttons=%#llx mask=%#llx; as read by WindowServer: pressure=%lld/65535 tilt=%lld,%lld\n", who, k(evFixed(e, f, 0)), k(evFixed(e, f | 1, 0)),
                       evInt(e, f | 8, 0), evInt(e, f | 9, 0), evInt(e, f | 3, 0), evInt(e, f | 7, 0), evInt(e, f | 10, 0), evInt(e, f | 13, 0), evInt(e, f | 14, 0)); break;
        default: IOLog("BENCHTAP %s event type=%u\n", who, t);
        }
        if (OSArray *c = depth < 2 ? evChildren(e) : nullptr) for (unsigned i = 0; i < c->getCount(); i++) show(c->getObject(i), who, depth + 1);
    }
    static void event(OSObject *me, OSObject *, void *, OSObject *e, IOOptionBits) { show(e, static_cast<BenchTap *>(me)->fName, 0); }
    char fName[48];
public:
    bool start(IOService *p) override
    {
        auto *s = OSDynamicCast(IOHIDEventService, p);
        if (!s || !IOService::start(p)) return false;
        OSString *n = OSDynamicCast(OSString, p->getProperty("Product")); auto num = [&](const char *k) { auto *v = OSDynamicCast(OSNumber, p->getProperty(k)); return v ? v->unsigned32BitValue() : 0; };
        strlcpy(fName, n ? n->getCStringNoCopy() : p->getMetaClass()->getClassName(), sizeof fName);
        const bool ok = s->open(this, 0, nullptr, &BenchTap::event);
        IOLog("BENCHTAP listening to %s (%s) usage %u/%u: %d\n", fName, p->getMetaClass()->getClassName(), num("PrimaryUsagePage"), num("PrimaryUsage"), ok);
        return ok;
    }
};
OSDefineMetaClassAndStructors(BenchTap, IOService)

// The battery as powerd would read it, each time the power system is told.
class BenchPower : public IOService {
    OSDeclareDefaultStructors(BenchPower)
    static int get(IOService *p, const char *key)
    {
        OSObject *o = p->getProperty(key);
        if (o == kOSBooleanTrue) return 1;
        if (o == kOSBooleanFalse) return 0;
        auto *n = OSDynamicCast(OSNumber, o);
        return n ? (int)n->unsigned32BitValue() : -99999;
    }
    void show(const char *when)
    {
        IOService *p = getProvider();
        IOLog("BENCHTAP battery %s installed=%d %d/%d external=%d charging=%d full=%d minutes=%d mV=%d mA=%d cycles=%d critical=%d\n", when, get(p, "BatteryInstalled"),
              get(p, "CurrentCapacity"), get(p, "MaxCapacity"), get(p, "ExternalConnected"), get(p, "IsCharging"), get(p, "FullyCharged"), get(p, "TimeRemaining"),
              get(p, "Voltage"), get(p, "Amperage"), get(p, "CycleCount"), get(p, "AtCriticalLevel"));
    }
public:
    bool start(IOService *p) override
    {
        if (!IOService::start(p)) return false;
        show("found");
        return true;
    }
    IOReturn message(UInt32 type, IOService *p, void *arg) override
    {
        if (type == kIOPMMessageBatteryStatusHasChanged) show("changed");
        return IOService::message(type, p, arg);
    }
};
OSDefineMetaClassAndStructors(BenchPower, IOService)

// What loginwindow and the Apple menu do: the system has started, and sleep now.
class BenchSleep : public IOService {
    OSDeclareDefaultStructors(BenchSleep)
public:
    bool start(IOService *p) override { if (!IOService::start(p)) return false; registerService(); return true; }
    IOReturn setProperties(OSObject *) override
    {
        IOPMrootDomain *root = getPMRootDomain();
        if (OSDictionary *d = OSDictionary::withCapacity(1)) {
            d->setObject("System Boot Complete", kOSBooleanTrue);
            root->setProperties(d);
            d->release();
        }
        IOSleep(500);
        return root->sleepSystem();
    }
};
OSDefineMetaClassAndStructors(BenchSleep, IOService)
extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
