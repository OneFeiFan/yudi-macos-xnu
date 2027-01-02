// SPDX-License-Identifier: BSD-2-Clause-Patent
// XnuInput: a keyboard and an absolute pointer (a tablet) for the hosted macOS, as IOHIDDevices whose reports IOHIDFamily's
// event drivers turn into keyboard and pointer events. It follows DroidVMInput of Droid-VM/macOS-DroidVM
// (overlay/kext/DroidVMInput/DroidVMInput.cpp, BSD-2-Clause-Patent): the same report descriptors (QEMU's USB keyboard and tablet),
// the same evdev-to-report translation. Its events come from the host instead of virtio-input: Linux evdev records
// {u16 type, u16 code, s32 value} that tools/hosted/xnu-input.py appends to xnu.ko's input_in file, read through the hosted
// kernel's upcall (linux64_input_read, bsd/kern/linux64_host.c). Keys (EV_KEY codes below 0x100) go to the keyboard; buttons,
// absolute X/Y (0..32767 across the screen) and the wheel to the tablet; SYN_REPORT ends a frame. Without input_in the host
// says so (-ENODEV) and the polling thread ends: the devices stay registered, idle. Another read error is retried.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/hid/IOHIDDevice.h>
#include <IOKit/hid/IOHIDEventServiceKeys.h>
#include <IOKit/hidevent/IOHIDEventService.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <IOKit/pwr_mgt/RootDomain.h>
#include "YudiPower.h"
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
#include "YudiPenHID.h"
#include "YudiPenEvent.h"
#include "YudiKeyboardHID.h"
#endif
#include <kern/thread.h>

extern "C" long linux64_input_read(void *buffer, unsigned long size);

namespace {

enum : uint16_t { evSyn = 0, evKey = 1, evRel = 2, evAbs = 3, synReport = 0 };
enum : uint16_t { absX = 0x00, absY = 0x01, relHWheel = 0x06, relWheel = 0x08, relWheelHiRes = 0x0b, relHWheelHiRes = 0x0c,
                  btnLeft = 0x110, btnRight = 0x111, btnMiddle = 0x112, btnTouch = 0x14a };
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
enum class Kind : uint8_t { keyboard, tablet, buttons, pen };
#else
enum class Kind : uint8_t { keyboard, tablet, buttons };
#endif
constexpr unsigned pollMs = 4;
constexpr long noInputSource = -19;   // Linux's -ENODEV (linux64_input_read): the host has no input source

// usb_kbd_keycode of Linux (drivers/hid/usbhid/usbkbd.c): HID usage -> Linux key code; inverted at start (DroidVMInput's table).
const uint8_t hidToLinux[256] = {
    0,  0,  0,  0, 30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38,
   50, 49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44,  2,  3,
    4,  5,  6,  7,  8,  9, 10, 11, 28,  1, 14, 15, 57, 12, 13, 26,
   27, 43, 43, 39, 40, 41, 51, 52, 53, 58, 59, 60, 61, 62, 63, 64,
   65, 66, 67, 68, 87, 88, 99, 70,119,110,102,104,111,107,109,106,
  105,108,103, 69, 98, 55, 74, 78, 96, 79, 80, 81, 75, 76, 77, 71,
   72, 73, 82, 83, 86,127,116,117,183,184,185,186,187,188,189,190,
  191,192,193,194,134,138,130,132,128,129,131,137,133,135,136,113,
  115,114,  0,  0,  0,121,  0, 89, 93,124, 92, 94, 95,  0,  0,  0,
  122,123, 90, 91, 85,  0,  0,  0,  0,  0,  0,  0,111,  0,  0,  0,
    0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,
    0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,
    0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,
    0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,
   29, 42, 56,125, 97, 54,100,126,164,166,165,163,161,115,114,113,
  150,158,159,128,136,177,178,176,142,152,173,140,
};
uint8_t linuxToHid[256];

// QEMU hw/input/hid.c / dev-hid.c report descriptors (as DroidVMInput).
const uint8_t keyboardDescriptor[] = {
  0x05, 0x01, 0x09, 0x06, 0xa1, 0x01,
  0x75, 0x01, 0x95, 0x08, 0x05, 0x07, 0x19, 0xe0, 0x29, 0xe7, 0x15, 0x00, 0x25, 0x01, 0x81, 0x02,
  0x95, 0x01, 0x75, 0x08, 0x81, 0x01,
  0x95, 0x05, 0x75, 0x01, 0x05, 0x08, 0x19, 0x01, 0x29, 0x05, 0x91, 0x02,
  0x95, 0x01, 0x75, 0x03, 0x91, 0x01,
  0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x26, 0xff, 0x00, 0x05, 0x07, 0x19, 0x00, 0x2a, 0xff, 0x00, 0x81, 0x00,
  0xc0,
};
const uint8_t tabletDescriptor[] = {
  0x05, 0x01, 0x09, 0x02, 0xa1, 0x01, 0x09, 0x01, 0xa1, 0x00,
  0x05, 0x09, 0x19, 0x01, 0x29, 0x03, 0x15, 0x00, 0x25, 0x01, 0x95, 0x03, 0x75, 0x01, 0x81, 0x02,
  0x95, 0x01, 0x75, 0x05, 0x81, 0x01,
  0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x15, 0x00, 0x26, 0xff, 0x7f, 0x35, 0x00, 0x46, 0xff, 0x7f, 0x75, 0x10, 0x95, 0x02,
  0x81, 0x02,
  0x05, 0x01, 0x09, 0x38, 0x15, 0x81, 0x25, 0x7f, 0x35, 0x00, 0x45, 0x00, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06,
  0x05, 0x0c, 0x0a, 0x38, 0x02, 0x15, 0x81, 0x25, 0x7f, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06,   // Consumer: AC Pan, the wheel sideways
  0xc0, 0xc0,
};

// Volume and playback, as the same keys of Apple's keyboards report them. Linux key code of each bit.
const uint8_t buttonsDescriptor[] = {
  0x05, 0x0c, 0x09, 0x01, 0xa1, 0x01, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x06,
  0x09, 0xe9, 0x09, 0xea, 0x09, 0xe2, 0x09, 0xcd, 0x09, 0xb5, 0x09, 0xb6, 0x81, 0x02,
  0x95, 0x02, 0x81, 0x01, 0xc0,
};
const uint16_t buttonKeys[6] = {115, 114, 113, 164, 163, 165};   // up, down, mute, play, next, previous

struct Event { uint16_t type, code; int32_t value; };
static_assert(sizeof(Event) == 8, "evdev record");

int8_t clamp8(int32_t v) { return static_cast<int8_t>(v < -127 ? -127 : v > 127 ? 127 : v); }
uint16_t clamp15(int32_t v) { return static_cast<uint16_t>(v < 0 ? 0 : v > 0x7fff ? 0x7fff : v); }
IOFixed clampFixed(int64_t v)
{
  return static_cast<IOFixed>(v < -0x7fffffffLL ? -0x7fffffffLL : v > 0x7fffffffLL ? 0x7fffffffLL : v);
}

}  // namespace

class XnuHIDDevice : public IOHIDDevice {
  OSDeclareDefaultStructors(XnuHIDDevice)

public:
  Kind fKind = Kind::keyboard;

  IOReturn newReportDescriptor(IOMemoryDescriptor **descriptor) const override;
  OSString *newTransportString() const override { return OSString::withCString("Virtual"); }
  OSString *newManufacturerString() const override { return OSString::withCString("xnulinux"); }
  OSString *newProductString() const override
  {
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
    if (fKind == Kind::pen) return OSString::withCString("xnulinux Pen");
#endif
    return OSString::withCString(fKind == Kind::buttons ? "xnulinux Buttons" : fKind == Kind::keyboard ? "xnulinux Keyboard" : "xnulinux Tablet");
  }
  OSNumber *newVendorIDNumber() const override { return OSNumber::withNumber(0x1209, 32); }   // pid.codes' open-source vendor ID
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  OSNumber *newProductIDNumber() const override
  {
    if (fKind == Kind::pen) return OSNumber::withNumber(0x5804, 32);
    return OSNumber::withNumber(fKind == Kind::buttons ? 0x5805 : fKind == Kind::keyboard ? 0x5801 : 0x5802, 32);
  }
  OSNumber *newLocationIDNumber() const override
  {
    if (fKind == Kind::pen) return OSNumber::withNumber(0x58550004, 32);
    return OSNumber::withNumber(fKind == Kind::buttons ? 0x58550005 : fKind == Kind::keyboard ? 0x58550001 : 0x58550002, 32);
  }
  OSNumber *newPrimaryUsagePageNumber() const override
  {
    if (fKind == Kind::pen) return OSNumber::withNumber(0x0d, 32);
    return OSNumber::withNumber(fKind == Kind::buttons ? kHIDPage_Consumer : kHIDPage_GenericDesktop, 32);
  }
#else
  OSNumber *newProductIDNumber() const override { return OSNumber::withNumber(fKind == Kind::buttons ? 0x5805 : fKind == Kind::keyboard ? 0x5801 : 0x5802, 32); }
  OSNumber *newLocationIDNumber() const override { return OSNumber::withNumber(fKind == Kind::buttons ? 0x58550005 : fKind == Kind::keyboard ? 0x58550001 : 0x58550002, 32); }
  OSNumber *newPrimaryUsagePageNumber() const override { return OSNumber::withNumber(fKind == Kind::buttons ? kHIDPage_Consumer : kHIDPage_GenericDesktop, 32); }
#endif
  OSNumber *newPrimaryUsageNumber() const override
  {
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
    if (fKind == Kind::pen) return OSNumber::withNumber(0x02, 32);
#endif
    if (fKind == Kind::buttons) return OSNumber::withNumber(kHIDUsage_Csmr_ConsumerControl, 32);
    return OSNumber::withNumber(fKind == Kind::keyboard ? kHIDUsage_GD_Keyboard : kHIDUsage_GD_Mouse, 32);
  }
};

OSDefineMetaClassAndStructors(XnuHIDDevice, IOHIDDevice)

IOReturn XnuHIDDevice::newReportDescriptor(IOMemoryDescriptor **descriptor) const
{
  const uint8_t *bytes = fKind == Kind::keyboard ? keyboardDescriptor : tabletDescriptor;
  size_t length = fKind == Kind::keyboard ? sizeof(keyboardDescriptor) : sizeof(tabletDescriptor);
  if (fKind == Kind::buttons) {
    bytes = buttonsDescriptor;
    length = sizeof(buttonsDescriptor);
  }
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  if (fKind == Kind::pen) {
    bytes = yudiPenDescriptor;
    length = sizeof(yudiPenDescriptor);
  }
#endif
  *descriptor = IOBufferMemoryDescriptor::withBytes(bytes, length, kIODirectionNone);
  return *descriptor ? kIOReturnSuccess : kIOReturnNoMemory;
}

// Pixel-precise scrolling as a trackpad gives it. A HID wheel is no use for a viewer's two fingers: the event system
// scales a wheel by how fast its reports come, not by what they say (one report 4 pixels, twenty in a third of a second
// 2400, whatever the value in them), and the settings that turn that off did nothing here. This service dispatches
// unaccelerated fixed-point scroll events directly, publishing HIDScrollResolution = 20<<16 so
// IOHIDPointerEventTranslator marks them continuous (hasPreciseScrollingDeltas == YES, pointDeltaAxis = ceil(|delta| * 10)
// in every app) while staying below 50<<16 so its scroll-consume accumulator stays off (clearThreshold == 0). Linux
// REL_WHEEL_HI_RES and REL_HWHEEL_HI_RES carry 3 units per pixel (120 units = 40 px); BTN_TOUCH brackets the gesture
// phases (began, changed, ended). WindowServer applies the guest's natural-scrolling setting
// (com.apple.swipescrolldirection, on by default) after HID translation, so positive deltas scroll down/right with
// natural scrolling on and invert if the guest disables it.
class XnuScroll : public IOHIDEventService {
  OSDeclareDefaultStructors(XnuScroll)

  OSString *fTransport = nullptr, *fManufacturer = nullptr, *fProduct = nullptr;
  OSArray *fElements = nullptr;

public:
  bool handleStart(IOService *provider) override
  {
    if (!IOHIDEventService::handleStart(provider))
      return false;
    fTransport = OSString::withCString("Virtual");
    fManufacturer = OSString::withCString("xnulinux");
    fProduct = OSString::withCString("xnulinux Scroll");
    fElements = OSArray::withCapacity(1);
    if (!fTransport || !fManufacturer || !fProduct || !fElements)
      return false;
    // > 18<<16 sets isContinuousScroll (pixel-precise deltas in every app); < 50<<16 keeps scrollConsume threshold 0.
    setProperty(kIOHIDScrollResolutionKey, 20 << 16, 32);
    setProperty(kIOHIDScrollAccelerationSupportKey, kOSBooleanFalse);
    return true;
  }
  void free() override
  {
    OSSafeReleaseNULL(fTransport);
    OSSafeReleaseNULL(fManufacturer);
    OSSafeReleaseNULL(fProduct);
    OSSafeReleaseNULL(fElements);
    IOHIDEventService::free();
  }
  OSString *getTransport() override { return fTransport; }
  OSString *getManufacturer() override { return fManufacturer; }
  OSString *getProduct() override { return fProduct; }
  UInt32 getVendorID() override { return 0x1209; }
  UInt32 getProductID() override { return 0x5803; }
  UInt32 getLocationID() override { return 0x58550003; }
  UInt32 getPrimaryUsagePage() override { return kHIDPage_GenericDesktop; }
  UInt32 getPrimaryUsage() override { return kHIDUsage_GD_Mouse; }
  OSArray *getReportElements() override { return fElements; }

  void scroll(int32_t x, int32_t y, IOOptionBits options)   // 3 units per pixel (120 units = 40 px)
  {
    AbsoluteTime now;
    clock_get_uptime(&now);
    // IOHIDPointerEventTranslator computes pointDelta = copysign(ceil(|delta| * 10), delta); truncating
    // (units * 65536 / 30) toward zero lands in (px - 10/65536, px] so ceil recovers exact integer pixels.
    IOFixed fy = clampFixed(static_cast<int64_t>(y) * 65536 / 30);
    IOFixed fx = clampFixed(static_cast<int64_t>(x) * 65536 / 30);
    dispatchScrollWheelEventWithFixed(now, fy, fx, 0, options | kHIDDispatchOptionScrollNoAcceleration);
  }
};

OSDefineMetaClassAndStructors(XnuScroll, IOHIDEventService)

#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
// IOHIDEvent.h is not in the SDK. These are exported by IOHIDFamily.
extern "C" OSObject *yudiPenEvent(uint64_t time, uint32_t transducer, uint32_t type, bool inRange, uint32_t buttons, IOFixed x, IOFixed y, IOFixed z,
                                  IOFixed pressure, IOFixed barrel, IOFixed twist, IOFixed tiltX, IOFixed tiltY, IOOptionBits options)
    __asm("__ZN10IOHIDEvent33digitizerEventWithTiltOrientationEyjjbjiiiiiiiij");
extern "C" void yudiEventSet(OSObject *event, uint32_t field, int32_t value, IOOptionBits options) __asm("__ZN10IOHIDEvent15setIntegerValueEjij");

// The pen, with events of its own for the pressure and tilt that a HID pen loses (YudiPenEvent.h).
class XnuPen : public IOHIDEventService {
  OSDeclareDefaultStructors(XnuPen)

  OSString *fTransport = nullptr, *fManufacturer = nullptr, *fProduct = nullptr;
  OSArray *fElements = nullptr;
  YudiPenEvent fLast{};

public:
  bool handleStart(IOService *provider) override
  {
    if (!IOHIDEventService::handleStart(provider))
      return false;
    fTransport = OSString::withCString("Virtual");
    fManufacturer = OSString::withCString("xnulinux");
    fProduct = OSString::withCString("xnulinux Pen");
    fElements = OSArray::withCapacity(1);
    return fTransport && fManufacturer && fProduct && fElements;
  }
  void free() override
  {
    OSSafeReleaseNULL(fTransport);
    OSSafeReleaseNULL(fManufacturer);
    OSSafeReleaseNULL(fProduct);
    OSSafeReleaseNULL(fElements);
    IOHIDEventService::free();
  }
  OSString *getTransport() override { return fTransport; }
  OSString *getManufacturer() override { return fManufacturer; }
  OSString *getProduct() override { return fProduct; }
  UInt32 getVendorID() override { return 0x1209; }
  UInt32 getProductID() override { return 0x5804; }
  UInt32 getLocationID() override { return 0x58550004; }
  UInt32 getPrimaryUsagePage() override { return kHIDPage_Digitizer; }
  UInt32 getPrimaryUsage() override { return kHIDUsage_Dig_Pen; }
  OSArray *getReportElements() override { return fElements; }

  bool pen(const uint8_t (&report)[10])
  {
    enum : uint32_t { base = 11u << 16, eventMask = base | 7, touch = base | 9, pressure = base | 10, tiltX = base | 13, tiltY = base | 14 };
    enum : int32_t { range = 1, touched = 2, position = 4, attribute = 0x40 };
    const YudiPenEvent e = YudiPenEvent::from(report);
    int32_t mask = 0;
    if (e.inRange != fLast.inRange) mask |= range;
    if (e.touch != fLast.touch) mask |= touched;
    if (e.x != fLast.x || e.y != fLast.y) mask |= position;
    if (e.pressure != fLast.pressure || e.tiltX != fLast.tiltX || e.tiltY != fLast.tiltY || e.buttons != fLast.buttons) mask |= attribute;
    AbsoluteTime now;
    clock_get_uptime(&now);
    OSObject *event = yudiPenEvent(now, 1, kDigitizerTransducerTypeStylus, e.inRange, e.buttons, e.x, e.y, 0, 0, 0, 0, 0, 0, 0);
    if (!event)
      return false;
    yudiEventSet(event, eventMask, mask, 0);
    yudiEventSet(event, touch, e.touch, 0);
    yudiEventSet(event, pressure, e.pressure, 0);
    yudiEventSet(event, tiltX, e.tiltX, 0);
    yudiEventSet(event, tiltY, e.tiltY, 0);
    dispatchEvent(reinterpret_cast<IOHIDEvent *>(event));
    event->release();
    fLast = e;
    return true;
  }
};

OSDefineMetaClassAndStructors(XnuPen, IOHIDEventService)
#endif

// The battery, as powerd and the menu bar look for one. It never says that the
// charge is critical: macOS would sleep for that, and the tablet run empty all the
// same, since Linux stays awake. macOS warns by the percentage.
class XnuBattery : public IOPMPowerSource {
  OSDeclareDefaultStructors(XnuBattery)

  void number(const char *name, int value)
  {
    const OSSymbol *key = OSSymbol::withCString(name);
    OSNumber *n = OSNumber::withNumber(static_cast<unsigned long long>(static_cast<long long>(value)), 32);
    if (key && n)
      setPSProperty(key, n);
    OSSafeReleaseNULL(key);
    OSSafeReleaseNULL(n);
  }

public:
  void update(const YudiPower &p)
  {
    const bool online = p.value[YUDI_POWER_ONLINE], charging = online && p.value[YUDI_POWER_CHARGING];
    setBatteryInstalled(true);
    setLocation(0);
    setExternalConnected(online);
    setExternalChargeCapable(online);
    setIsCharging(charging);
    setMaxCapacity(100);
    setCurrentCapacity(p.value[YUDI_POWER_PERCENT]);
    // 0xffff: still working it out
    setTimeRemaining(p.value[YUDI_POWER_MINUTES] ? p.value[YUDI_POWER_MINUTES] : 0xffff);
    setVoltage(p.value[YUDI_POWER_MILLIVOLT]);
    setAmperage(p.value[YUDI_POWER_MILLIAMP]);
    setCycleCount(p.value[YUDI_POWER_CYCLES]);
    setAtWarnLevel(false);
    setAtCriticalLevel(false);
    setPSProperty(gFully ? gFully : (gFully = OSSymbol::withCString("FullyCharged")),
                  online && !charging && p.value[YUDI_POWER_PERCENT] == 100 ? kOSBooleanTrue : kOSBooleanFalse);
    number("AppleRawMaxCapacity", p.value[YUDI_POWER_FULL_MAH]);
    number("DesignCapacity", p.value[YUDI_POWER_DESIGN_MAH]);
    number("Temperature", p.value[YUDI_POWER_DECIKELVIN]);
    updateStatus();
    if (!fTold || online != fOnline) {
      if (IOPMrootDomain *root = getPMRootDomain())
        root->receivePowerNotification(kIOPMSetACAdaptorConnected | (online ? kIOPMSetValue : 0));
      fTold = true;
      fOnline = online;
    }
  }

private:
  const OSSymbol *gFully = nullptr;
  bool fTold = false, fOnline = false;
};

OSDefineMetaClassAndStructors(XnuBattery, IOPMPowerSource)

#include "XnuTrackpad.h"

class XnuInput : public IOService {
  OSDeclareDefaultStructors(XnuInput)

  XnuHIDDevice *fKeyboard = nullptr, *fTablet = nullptr;
  XnuHIDDevice *fMedia = nullptr;   // volume and playback
  uint8_t fPressed = 0, fReported = 0;
  void buttonsReport();
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  XnuHIDDevice *fPen = nullptr;     // yudi_pen_hid=1: a plain HID pen, a pointer without pressure
  XnuPen *fPenEvents = nullptr;
  YudiPenHID fPenState{};
  bool fPenPending = false;
  void penReport();
  YudiPenPointer fPenPointer{};
  uint32_t fPenCursor = 1;
  bool fRetryLift = false;
  YudiKeyboardHID fKeyboardDelivery{};
  void keyboardReport(bool reset);
#endif
  uint8_t fModifiers = 0, fKeys[6] = {}, fLastKeyboard[8] = {};
  XnuScroll *fScroll = nullptr;
  int32_t fScrollX = 0, fScrollY = 0;
  bool fTouchDown = false, fTouchUp = false, fGesture = false, fGestureBegan = false;
  int32_t fX = 0, fY = 0, fWheel = 0, fPan = 0;
  uint8_t fButtons = 0, fLastTablet[7] = {};
  bool fFirstTablet = true;
  XnuTrackpad *fPad = nullptr;      // from the first word of a touchpad on
  YudiPad fPadFrame;
  void padEvent(const Event &e);
  Event fEvents[64];

  XnuHIDDevice *makeDevice(Kind kind);
  template <class T> T *makeService();
  XnuBattery *makeBattery();
  XnuBattery *fBattery = nullptr;
  YudiPower fPower{};
  void event(const Event &e);
  void report();
  bool tabletReport(int32_t px, int32_t py, uint8_t buttons, int8_t wheel, int8_t pan);
  void scrollReport();
  static void pollThread(void *self, wait_result_t);

public:
  bool start(IOService *provider) override;
};

OSDefineMetaClassAndStructors(XnuInput, IOService)

XnuHIDDevice *XnuInput::makeDevice(Kind kind)
{
  XnuHIDDevice *device = OSTypeAlloc(XnuHIDDevice);
  if (!device)
    return nullptr;
  device->fKind = kind;
  if (!device->init(nullptr) || !device->attach(this)) {
    device->release();
    return nullptr;
  }
  if (!device->start(this)) {
    device->detach(this);
    device->release();
    return nullptr;
  }
  return device;
}

XnuBattery *XnuInput::makeBattery()
{
  XnuBattery *battery = OSTypeAlloc(XnuBattery);
  if (battery && battery->init() && battery->attach(this)) {
    if (battery->start(this)) {
      battery->registerService();
      return battery;
    }
    battery->detach(this);
  }
  OSSafeReleaseNULL(battery);
  return nullptr;
}

template <class T> T *XnuInput::makeService()
{
  T *scroll = OSTypeAlloc(T);
  if (!scroll)
    return nullptr;
  if (!scroll->init(nullptr) || !scroll->attach(this)) {
    scroll->release();
    return nullptr;
  }
  if (!scroll->start(this)) {
    scroll->detach(this);
    scroll->release();
    return nullptr;
  }
  return scroll;
}

bool XnuInput::start(IOService *provider)
{
  if (!IOService::start(provider))
    return false;
  for (unsigned usage = 0; usage < 256; usage++)
    if (hidToLinux[usage] && !linuxToHid[hidToLinux[usage]])
      linuxToHid[hidToLinux[usage]] = static_cast<uint8_t>(usage);
  fKeyboard = makeDevice(Kind::keyboard);
  fTablet = makeDevice(Kind::tablet);
  fMedia = makeDevice(Kind::buttons);
  if (!fMedia)
    IOLog("XnuInput: no volume keys\n");
  fScroll = makeService<XnuScroll>();
  if (!fKeyboard || !fTablet || !fScroll) {
    IOLog("XnuInput: cannot start the HID devices (keyboard %p, tablet %p, scroll %p)\n", fKeyboard, fTablet, fScroll);
    return false;
  }
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  uint32_t plain = 0;
  PE_parse_boot_argn("yudi_pen_hid", &plain, sizeof(plain));
  PE_parse_boot_argn("yudi_pen_pointer", &fPenCursor, sizeof(fPenCursor));
  if (plain)
    fPen = makeDevice(Kind::pen);
  else
    fPenEvents = makeService<XnuPen>();
  IOLog("XnuInput: independent pen %s\n", fPenEvents ? "started with pressure" : fPen ? "started" : "unavailable");
#endif
  registerService();
  thread_t thread;
  if (kernel_thread_start(pollThread, this, &thread) != KERN_SUCCESS)
    return false;
  thread_deallocate(thread);
  IOLog("XnuInput: keyboard and tablet, events from the host's input_in\n");
  return true;
}

#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
void XnuInput::keyboardReport(bool reset)
{
  fKeyboardDelivery.report(fModifiers, fKeys, fLastKeyboard, reset, [this](uint8_t *bytes) {
    auto *r = IOBufferMemoryDescriptor::withBytes(bytes, sizeof(fLastKeyboard), kIODirectionNone);
    if (!r) return false;
    bool ok = fKeyboard->handleReport(r) == kIOReturnSuccess;
    r->release();
    return ok;
  });
}

void XnuInput::penReport()
{
  if (!fPen && !fPenEvents) return;
  // Keep the latest state pending on transient allocation/report failures.
  // In particular, don't strand a pressed tip after a failed release.
  fPenPending = true;
  if (fPenEvents) {
    fPenPending = !fPenEvents->pen(fPenState.report);
    // 26B123 consumes our digitizer stream without moving the desktop
    // pointer. Only the direct service needs companion tablet reports.
    if (fPenCursor && !fRetryLift && fPenPointer.update(fPenState.report, fButtons != 0, fX, fY)) {
      const bool sent = tabletReport(fX, fY, fPenPointer.down ? 1 : 0, 0, 0);
      fRetryLift = !sent && !fPenPointer.down;
    }
    return;
  }
  if (IOBufferMemoryDescriptor *r = IOBufferMemoryDescriptor::withBytes(
        fPenState.report, sizeof(fPenState.report), kIODirectionNone)) {
    fPenPending = fPen->handleReport(r) != kIOReturnSuccess;
    r->release();
  }
}
#endif
void XnuInput::buttonsReport()
{
  if (!fMedia || fPressed == fReported)
    return;
  if (IOBufferMemoryDescriptor *r = IOBufferMemoryDescriptor::withBytes(&fPressed, 1, kIODirectionNone)) {
    if (fMedia->handleReport(r) == kIOReturnSuccess)
      fReported = fPressed;
    r->release();
  }
}

void XnuInput::event(const Event &e)
{
  if (e.type == YUDI_POWER_TYPE && e.code == YUDI_POWER_SLEEP) {
    // A short press of the tablet's power key. Waking is an ordinary key.
    IOPMrootDomain *root = e.value == 1 ? getPMRootDomain() : nullptr;
    if (root) {
      IOLog("XnuInput: power key, going to sleep\n");
      root->receivePowerNotification(kIOPMSleepNow);
    }
    return;
  }
  if (e.type == evKey)
    for (unsigned i = 0; i < sizeof(buttonKeys) / sizeof(buttonKeys[0]); i++)
      if (e.code == buttonKeys[i]) {
        if (e.value != 2)
          fPressed = static_cast<uint8_t>(e.value ? fPressed | 1u << i : fPressed & ~(1u << i));
        return;
      }
  if (e.type == YUDI_POWER_TYPE) {
    YudiPower now;
    if (!fPower.feed(e.code, e.value, now))
      return;
    // Only once there is something to show. Without it macOS is a desktop.
    if (!fBattery && (fBattery = makeBattery()))
      IOLog("XnuInput: battery %d %%\n", now.value[YUDI_POWER_PERCENT]);
    if (fBattery)
      fBattery->update(now);
    return;
  }
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  if ((fPen || fPenEvents) && fPenState.feed(e.type, e.code, static_cast<uint32_t>(e.value))) penReport();
  if (e.type == YUDI_PEN_TYPE) return;
  if (e.type == YUDI_PAD_TYPE) return padEvent(e);
  // Do not replace the last stroke position with an overlapping finger.
  if (e.type == evAbs && (fPenPointer.down || fPenPointer.suppressOther)) return;
  if (e.type == evSyn && YudiKeyboardHID::resetRecord(e.code, e.value)) {
    fPressed = 0;
    buttonsReport();
    keyboardReport(true);
    return;
  }
  if (e.type == evKey && e.code < 0x100 && fKeyboardDelivery.pendingRelease) return;
#endif
  if (e.type == evSyn) {
    if (e.code == synReport)
      report();
    return;
  }
  if (e.type == evKey && e.code < 0x100) {
    if (e.value == 2)   // autorepeat: the event system repeats on its own
      return;
    uint8_t usage = linuxToHid[e.code];
    if (usage >= 0xe0) {
      uint8_t mask = static_cast<uint8_t>(1 << (usage - 0xe0));
      fModifiers = e.value ? fModifiers | mask : fModifiers & ~mask;
    } else if (usage) {
      for (auto &key : fKeys)
        if (key == usage)
          key = 0;
      for (auto &key : fKeys)
        if (e.value && !key) {
          key = usage;
          break;
        }
    }
  } else if (e.type == evKey && e.code == btnTouch) {
    (e.value ? fTouchDown : fTouchUp) = true;
  } else if (e.type == evKey) {
    uint8_t mask = e.code == btnLeft ? 1 : e.code == btnRight ? 2 : e.code == btnMiddle ? 4 : 0;
    fButtons = e.value ? fButtons | mask : fButtons & ~mask;
  } else if (e.type == evAbs) {
    if (e.code == absX)
      fX = e.value;
    else if (e.code == absY)
      fY = e.value;
  } else if (e.type == evRel && e.code == relWheel) {
    fWheel += e.value;
  } else if (e.type == evRel && e.code == relHWheel) {
    fPan += e.value;
  } else if (e.type == evRel && e.code == relWheelHiRes) {
    fScrollY += e.value;
  } else if (e.type == evRel && e.code == relHWheelHiRes) {
    fScrollX += e.value;
  }
}

// At the end of a frame: a report from each device whose state changed.
void XnuInput::padEvent(const Event &e)
{
  if (e.code & YUDI_PAD_END) {
    fPadFrame.end(fPad, e.code & 1, static_cast<uint32_t>(e.value));
  } else if (!(e.code & YUDI_PAD_HELLO)) {
    fPadFrame.finger(e.code, static_cast<uint32_t>(e.value));
  } else if (!fPad) {
    fPad = makeService<XnuTrackpad>();
    if (fPad)
      fPad->registerService();
    IOLog("XnuInput: trackpad %s\n", fPad ? "started" : "unavailable");
  }
}

void XnuInput::report()
{
  buttonsReport();
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  keyboardReport(false);
#else
  uint8_t keyboard[8] = {fModifiers, 0};
  memcpy(keyboard + 2, fKeys, sizeof(fKeys));
  if (memcmp(keyboard, fLastKeyboard, sizeof(keyboard))) {
    memcpy(fLastKeyboard, keyboard, sizeof(keyboard));
    if (IOBufferMemoryDescriptor *r = IOBufferMemoryDescriptor::withBytes(keyboard, sizeof(keyboard), kIODirectionNone)) {
      fKeyboard->handleReport(r);
      r->release();
    }
  }
#endif
  int8_t wheel = clamp8(fWheel), pan = clamp8(fPan);
  fWheel = fPan = 0;
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
  if (fPenPointer.allowOther(fButtons != 0) && !fRetryLift)
#endif
    tabletReport(fX, fY, fButtons, wheel, pan);
  scrollReport();
}

bool XnuInput::tabletReport(int32_t px, int32_t py, uint8_t buttons, int8_t wheel, int8_t pan)
{
  uint16_t x = clamp15(px), y = clamp15(py);
  uint8_t tablet[7] = {buttons, static_cast<uint8_t>(x), static_cast<uint8_t>(x >> 8), static_cast<uint8_t>(y),
                       static_cast<uint8_t>(y >> 8), static_cast<uint8_t>(wheel), static_cast<uint8_t>(pan)};
  if (fFirstTablet || wheel || pan || memcmp(tablet, fLastTablet, sizeof(tablet))) {
    auto *r = IOBufferMemoryDescriptor::withBytes(tablet, sizeof(tablet), kIODirectionNone);
    if (!r) return false;
    bool sent = fTablet->handleReport(r) == kIOReturnSuccess;
    r->release();
    if (!sent) return false;
    fFirstTablet = false;
    memcpy(fLastTablet, tablet, sizeof(tablet));
  }
  return true;
}

// The frame's scrolling, with its place in the gesture.
void XnuInput::scrollReport()
{
  if (fTouchDown) {
    fTouchDown = false;
    fGesture = true;
    fGestureBegan = false;
  }
  if (fScrollX || fScrollY) {
    IOOptionBits phase = !fGesture ? 0 : fGestureBegan ? kHIDDispatchOptionPhaseChanged : kHIDDispatchOptionPhaseBegan;
    fGestureBegan = fGesture;
    fScroll->scroll(fScrollX, fScrollY, phase);
    fScrollX = fScrollY = 0;
  }
  if (fTouchUp) {
    fTouchUp = false;
    if (fGesture && fGestureBegan)
      fScroll->scroll(0, 0, kHIDDispatchOptionPhaseEnded);
    fGesture = fGestureBegan = false;
  }
}

void XnuInput::pollThread(void *self, wait_result_t)
{
  XnuInput *input = static_cast<XnuInput *>(self);
  bool failing = false;
  for (;;) {
    long bytes = linux64_input_read(input->fEvents, sizeof(input->fEvents));
    if (bytes == noInputSource) {
      input->fPressed = 0;
      input->buttonsReport();
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
      if (input->fPenState.release() || input->fPenPending) input->penReport();
      input->keyboardReport(true);
      if (input->fKeyboardDelivery.pendingRelease) {
        IOSleep(pollMs);
        continue;
      }
#endif
      // no input_in: no event will come. The polling ends here; the devices stay, so the system still sees a keyboard
      // (no Keyboard Setup Assistant).
      IOLog("XnuInput: the host has no input source: polling stops\n");
      break;
    }
    // another error is the source's (a failed allocation for the read, say): said once, and the next poll reads the
    // same records again (the host's offset did not move)
    if (bytes < 0 && !failing)
      IOLog("XnuInput: reading the host's input failed (%ld): trying again\n", bytes);
    failing = bytes < 0;
    for (long i = 0; i + 8 <= bytes; i += 8)
      input->event(input->fEvents[i / 8]);
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
    // Retry a neutral report on the existing input thread. Never send a
    // delayed DOWN or wait for another frame before clearing a modifier.
    if (input->fRetryLift) {
      auto *t = input->fLastTablet;
      input->fRetryLift = !input->tabletReport(t[1] | t[2] << 8, t[3] | t[4] << 8, 0, 0, 0);
    }
    if (input->fKeyboardDelivery.pendingRelease) input->keyboardReport(true);
    if (bytes < static_cast<long>(sizeof(input->fEvents))) {
      IOSleep(pollMs);
      if (input->fPenState.idle(pollMs) || input->fPenPending) input->penReport();
    }
#else
    if (bytes < static_cast<long>(sizeof(input->fEvents)))
      IOSleep(pollMs);
#endif
  }
  thread_terminate(current_thread());
}

// Module start/stop for the collection's kext entry; the driver starts through IOKit matching.
#include <mach/kmod.h>
extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
