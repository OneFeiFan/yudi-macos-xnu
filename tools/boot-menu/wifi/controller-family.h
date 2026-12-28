// SPDX-License-Identifier: MIT
#pragma once
#include <IOKit/IOLib.h>
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-anon-enum-enum-conversion"
#define __PRIVATE_SPI__
#include <IOKit/network/IOEthernetController.h>
#pragma clang diagnostic pop

class IO80211SkywalkInterface;
class CCLogStream;
class CommonFaultReporter;
struct apple80211_version_data;
struct apple80211_capability_data;
struct apple80211_power_data;
struct apple80211_country_code_data;
struct apple80211_debug_command;

class IO80211Controller : public IOEthernetController {
    OSDeclareAbstractStructors(IO80211Controller)
public:
    using IOEthernetController::attachInterface;
    using IOEthernetController::detachInterface;
    void free() override;
    bool init(OSDictionary *) override;
    IOReturn configureReport(IOReportChannelList *, unsigned int, void *, void *) override;
    IOReturn updateReport(IOReportChannelList *, unsigned int, void *, void *) override;
    bool start(IOService *) override;
    void stop(IOService *) override;
    IOWorkLoop *getWorkLoop() const override;
    const char *stringFromReturn(IOReturn) override;
    int errnoFromReturn(IOReturn) override;
    UInt32 getFeatures() const override;
    const OSString *newVendorString() const override;
    const OSString *newModelString() const override;
    bool createWorkLoop() override;
    IOReturn getHardwareAddress(IOEthernetAddress *) override;
    IOReturn setMulticastMode(bool) override;
    IOReturn setPromiscuousMode(bool) override;
    // Generated from the stock collection. Methods without a known return
    // type are private address references only, never callable prototypes.
#include "family-tail.inc"
private:
    // 26B123 arm64e, getClassSize() from the live family on yudi.
    unsigned char reservedController[296 - sizeof(IOEthernetController)];
};
static_assert(sizeof(IO80211Controller) == 296, "26B123 controller ABI");
