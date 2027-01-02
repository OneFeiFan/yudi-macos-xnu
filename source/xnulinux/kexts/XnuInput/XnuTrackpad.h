// SPDX-License-Identifier: BSD-2-Clause-Patent
// The keyboard cover's touchpad as the trackpad built into a Mac. Apple's
// AppleTopCaseHIDEventDriver matches it ("Mac MTP MT - TopCase - MTP": FIFO
// transport, a mouse's usage), and macOS recognises every gesture itself.
// Origin: package/YudiKeyboardCover.cpp of a414339491-source/
// xiaomi-pad6max-macos, see trackpad/UPSTREAM. Changed: names, counters, and
// that the fingers come from REC (YudiPad.h) and not from the I2C controller.
#pragma once
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOCommandGate.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/hid/IOHIDDevice.h>
#include "YudiPad.h"
extern "C" {
#include "trackpad/YudiTrackpadMtFrame.c"
}

namespace {
// Apple FIFO Multitouch trackpad descriptor: Mouse (0x01:0x02, matching Mac MTP MT's DeviceUsagePairs), Touch Pad (0x0d:0x05), and
// Apple Vendor Multitouch (0xff00:0x0c) carrying MTCompactV7 input report 0x31 (up to 144 bytes) and the 6 static device-property
// Feature Reports read by AppleMultitouchDevice::_cacheDeviceProperties.
const uint8_t kTrackpadDescriptor[] = {
    0x05, 0x01, 0x09, 0x02, 0xa1, 0x01,
    0x85, 0x02, 0x09, 0x01, 0xa1, 0x00,
    0x05, 0x09, 0x19, 0x01, 0x29, 0x01, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,
    0x95, 0x07, 0x81, 0x03,
    0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x15, 0x81, 0x25, 0x7f, 0x75, 0x08, 0x95, 0x02, 0x81, 0x06,
    0xc0, 0xc0,

    0x05, 0x0d, 0x09, 0x05, 0xa1, 0x01,
    0x85, 0x3f, 0x09, 0x54, 0x15, 0x00, 0x25, 0x0f, 0x75, 0x08, 0x95, 0x01, 0x81, 0x02,
    0xc0,

    0x06, 0x00, 0xff, 0x09, 0x0c, 0xa1, 0x01,
    0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08,
    0x85, 0x31, 0x09, 0x01, 0x95, 0x8f, 0x81, 0x02,
    0x85, 0xd1, 0x09, 0x01, 0x95, 0x01, 0xb1, 0x02,
    0x85, 0xd3, 0x09, 0x01, 0x95, 0x0e, 0xb1, 0x02,
    0x85, 0xd9, 0x09, 0x01, 0x95, 0x10, 0xb1, 0x02,
    0x85, 0xd0, 0x09, 0x01, 0x95, 0x0f, 0xb1, 0x02,
    0x85, 0xa1, 0x09, 0x01, 0x95, 0x06, 0xb1, 0x02,
    0x85, 0x7f, 0x09, 0x01, 0x95, 0x02, 0xb1, 0x02,
    0xc0,
};

// Static Feature Reports (report ID byte + payload bytes).
const uint8_t kFeatureD1[] = {0xd1, 0x6e};
const uint8_t kFeatureD3[] = {
    0xd3, 0x01, 18, 26, 0x07, 0x95, 0x00, 0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00, 0x00
};
// Width = 10400 (104.00 mm), Height = 6500 (65.00 mm), minX = -5200, minY = 0, maxX = +5200, maxY = +6500
// (matches yudi Nanosic 803 raw 2880 x 1800 counts mapped isotropically to 16:10 104.00 x 65.00 mm).
const uint8_t kFeatureD9[] = {
    0xd9,
    0xa0, 0x28, 0x00, 0x00,
    0x64, 0x19, 0x00, 0x00,
    0xb0, 0xeb,
    0x00, 0x00,
    0x50, 0x14,
    0x64, 0x19
};
const uint8_t kFeatureD0[] = {
    0xd0, 0x02, 0x01, 0x00, 0x10, 0x01, 0x00, 0x1a, 0x00, 0x02, 0x10, 0x02, 0x01, 0x0c, 0x02, 0x00
};
const uint8_t kFeatureA1[] = {0xa1, 0x00, 0x00, 0x04, 0x00, 0x00, 0x02};
const uint8_t kFeature7F[] = {0x7f, 0x00, 0x00};
constexpr uint32_t kLongestTrackpadReport = YUDI_MT_MAX_REPORT;
}  // namespace

class XnuTrackpad : public IOHIDDevice {
    OSDeclareDefaultStructors(XnuTrackpad)
    IOWorkLoop *inputLoop = nullptr;
    IOCommandGate *gate = nullptr;
    IOBufferMemoryDescriptor *inputReport = nullptr;
    bool gateAdded = false, stopping = false, reporting = false;
    uint32_t delivered = 0, failed = 0, asked = 0;

    static IOReturn submitAction(OSObject *owner, void *bytes, void *length, void *, void *) {
        XnuTrackpad *self = OSDynamicCast(XnuTrackpad, owner);
        if (!self) return kIOReturnBadArgument;
        const uintptr_t count = reinterpret_cast<uintptr_t>(length);
        if (self->stopping || self->reporting) return kIOReturnNotReady;
        if (!self->inputReport || !count || count > kLongestTrackpadReport) return kIOReturnBadArgument;
        self->reporting = true;
        self->inputReport->setLength(count);
        const IOReturn result = self->inputReport->writeBytes(0, bytes, count) == count
            ? self->handleReport(self->inputReport, kIOHIDReportTypeInput, 0) : kIOReturnNoSpace;
        self->reporting = false;
        if (result) ++self->failed;
        else ++self->delivered;
        return result;
    }

public:
    using IOHIDDevice::getReport;
    using IOHIDDevice::setReport;
    void deliver(const uint8_t *bytes, uint32_t length) {
        if (!gate || !bytes || !length || length > kLongestTrackpadReport) return;
        uint8_t copy[kLongestTrackpadReport];
        memcpy(copy, bytes, length);
        gate->runAction(&XnuTrackpad::submitAction, copy, reinterpret_cast<void *>(uintptr_t(length)));
        if ((delivered + failed) % 32 == 1) {   // for ioreg
            setProperty("YudiFrames", delivered, 32);
            setProperty("YudiFramesRefused", failed, 32);
            setProperty("YudiFeatureReads", asked, 32);
        }
    }

    IOWorkLoop *getWorkLoop() const override {return inputLoop;}
    OSString *newTransportString() const override {return OSString::withCString("FIFO");}
    OSString *newProductString() const override {return OSString::withCString("Apple Internal Keyboard / Trackpad");}
    OSNumber *newVendorIDNumber() const override {return OSNumber::withNumber(0ULL, 32);}
    OSNumber *newProductIDNumber() const override {return OSNumber::withNumber(0ULL, 32);}
    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override {
        if (!out) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(kTrackpadDescriptor, sizeof kTrackpadDescriptor, kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }
    IOReturn getReport(IOMemoryDescriptor *report, IOHIDReportType type, IOOptionBits options) override {
        if (!report || type != kIOHIDReportTypeFeature) return kIOReturnUnsupported;
        const uint8_t *bytes = nullptr;
        IOByteCount total = 0;
        switch (static_cast<uint8_t>(options & 0xff)) {
        case 0xd1: bytes = kFeatureD1; total = sizeof kFeatureD1; break;
        case 0xd3: bytes = kFeatureD3; total = sizeof kFeatureD3; break;
        case 0xd9: bytes = kFeatureD9; total = sizeof kFeatureD9; break;
        case 0xd0: bytes = kFeatureD0; total = sizeof kFeatureD0; break;
        case 0xa1: bytes = kFeatureA1; total = sizeof kFeatureA1; break;
        case 0x7f: bytes = kFeature7F; total = sizeof kFeature7F; break;
        default: return kIOReturnUnsupported;
        }
        if (IOBufferMemoryDescriptor *buf = OSDynamicCast(IOBufferMemoryDescriptor, report)) {
            if (buf->getCapacity() < total) return kIOReturnNoSpace;
            buf->setLength(total);
        } else if (report->getLength() < total) {
            return kIOReturnNoSpace;
        }
        ++asked;
        return report->writeBytes(0, bytes, total) == total ? kIOReturnSuccess : kIOReturnNoSpace;
    }
    IOReturn setReport(IOMemoryDescriptor *report, IOHIDReportType type, IOOptionBits) override {
        if (!report || (type != kIOHIDReportTypeOutput && type != kIOHIDReportTypeFeature)) return kIOReturnUnsupported;
        return kIOReturnSuccess;
    }
    bool start(IOService *provider) override {
        inputLoop = IOWorkLoop::workLoop();
        if (!inputLoop) return false;
        gate = IOCommandGate::commandGate(this);
        if (!gate || inputLoop->addEventSource(gate) != kIOReturnSuccess) return false;
        gateAdded = true;
        inputReport = IOBufferMemoryDescriptor::withCapacity(kLongestTrackpadReport, kIODirectionNone);
        if (!inputReport) return false;
        if (!setProperty("Built-In", true)) return false;
        if (!IOHIDDevice::start(provider)) return false;
        return true;
    }
    void stop(IOService *provider) override {
        if (gateAdded) gate->runAction([](OSObject *owner, void *, void *, void *, void *) -> IOReturn {
            static_cast<XnuTrackpad *>(owner)->stopping = true;
            return kIOReturnSuccess;
        });
        IOHIDDevice::stop(provider);
    }
    void free() override {
        if (gateAdded) inputLoop->removeEventSource(gate);
        OSSafeReleaseNULL(inputReport);
        OSSafeReleaseNULL(gate);
        OSSafeReleaseNULL(inputLoop);
        IOHIDDevice::free();
    }
};
OSDefineMetaClassAndStructors(XnuTrackpad, IOHIDDevice)

// Puts the fingers of one frame into the report that the cover's controller
// would send, and what the encoder makes of it into the trackpad.
class YudiPad {
    yudi_mt state{};
    uint8_t report[3 + 6 * YUDI_PAD_FINGERS] = {};
    unsigned fingers = 0;

public:
    void finger(uint16_t id, uint32_t at)
    {
        if (fingers == YUDI_PAD_FINGERS) return;
        uint8_t *p = report + 2 + 6 * fingers++;
        p[0] = 7;       // tip, in range, no palm
        p[1] = static_cast<uint8_t>(id);
        for (int i = 0; i < 4; i++) p[2 + i] = static_cast<uint8_t>(at >> 8 * i);
    }
    void end(XnuTrackpad *pad, uint16_t button, uint32_t ms)
    {
        const unsigned slots = fingers > WN8030_TOUCHPAD_FINGERS ? fingers : WN8030_TOUCHPAD_FINGERS;
        __builtin_memset(report + 2 + 6 * fingers, 0, 6 * (slots - fingers));
        report[0] = WN8030_TOUCHPAD_ID;
        report[1] = button & 1;
        report[2 + 6 * slots] = static_cast<uint8_t>(fingers);
        fingers = 0;
        yudi_mt_batch out{};
        const unsigned n = yudi_mt_report_len(&state, report, 3 + 6 * slots, ms, &out);
        for (unsigned i = 0; i < n && pad; i++) pad->deliver(out.data[i], out.length[i]);
    }
};
