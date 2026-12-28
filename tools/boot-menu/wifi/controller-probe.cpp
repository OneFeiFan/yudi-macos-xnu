// SPDX-License-Identifier: MIT
// Disposable offline KC only. Only --interface adds an IOResources match.
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
#include <net/ethernet.h>
#include "controller-family.h"
#endif
#ifdef YUDI_WIFI_INTERFACE
#include "wifi-interface.h"
IOReturn yudi_wifi_station_io(IOService *, yw_transfer *);
#endif
#include "wifi-lifecycle.h"
#include "wcl-scan.h"

IOService *yudi_create_station(IO80211Controller *, const yw_station &);

class YudiWifiAbi final : public IO80211Controller {
    OSDeclareDefaultStructors(YudiWifiAbi)
    IOService *station = nullptr;
    yw_station identity{};
    bool configured = false;

public:
#ifdef YUDI_WIFI_INTERFACE
    friend IOReturn yudi_wifi_transfer(YudiWifiAbi *, yw_transfer *);
#endif
    bool prepareRadio();
    bool start(IOService *provider) override;
    void stop(IOService *provider) override;
    void free() override;
    IOReturn getHardwareAddress(IOEthernetAddress *out) override;
    bool isCommandProhibited(int) override { return !configured; }
    SInt32 handleCardSpecific(IO80211SkywalkInterface *, unsigned long, void *, bool) override
        { return kIOReturnUnsupported; }
    IOReturn getDRIVER_VERSION(IO80211SkywalkInterface *, apple80211_version_data *) override;
    IOReturn getHARDWARE_VERSION(IO80211SkywalkInterface *, apple80211_version_data *) override;
    IOReturn getCARD_CAPABILITIES(IO80211SkywalkInterface *, apple80211_capability_data *) override
        { return kIOReturnUnsupported; }
    IOReturn getPOWER(IO80211SkywalkInterface *, apple80211_power_data *) override;
    IOReturn setPOWER(IO80211SkywalkInterface *, apple80211_power_data *) override
        { return kIOReturnUnsupported; }
    IOReturn getCOUNTRY_CODE(IO80211SkywalkInterface *, apple80211_country_code_data *) override
        { return kIOReturnNotReady; }
    IOReturn setCOUNTRY_CODE(IO80211SkywalkInterface *, apple80211_country_code_data *) override
        { return kIOReturnUnsupported; }
    IOReturn setGET_DEBUG_INFO(IO80211SkywalkInterface *, apple80211_debug_command *) override
        { return kIOReturnUnsupported; }
    CCLogStream *getLogger() const override { return nullptr; }
    CommonFaultReporter *getFaultReporterFromDriver() override { return nullptr; }
};
static_assert(!__is_abstract(YudiWifiAbi), "missing controller operation");
OSDefineMetaClassAndStructors(YudiWifiAbi, IO80211Controller)

#ifdef YUDI_WIFI_INTERFACE
IOReturn yudi_wifi_transfer(YudiWifiAbi *controller, yw_transfer *r)
{
    if (!r) return kIOReturnBadArgument;
    if (r->op == yw_io::bind) r->serial = 0;
    IOReturn status = controller && !controller->isInactive() && controller->station
        ? yudi_wifi_station_io(controller->station, r) : kIOReturnNotReady;
    if (status && r->op == yw_io::receive) r->count = 0;
    return status;
}
#endif

YudiWifiAbi *yudi_wifi_start_radio(IOService *provider)
{
    if (!provider || provider->isInactive()) return nullptr;
    auto *controller = new YudiWifiAbi;
    if (!controller) return nullptr;
    if (!controller->init(nullptr) || !controller->prepareRadio() ||
        !controller->attach(provider)) {
        controller->release();
        return nullptr;
    }
    if (!controller->start(provider)) {
        controller->detach(provider);
        controller->release();
        return nullptr;
    }
    return controller;
}

bool yudi_wifi_terminate_radio(YudiWifiAbi *&controller)
{
    if (!controller) return true;
    if (!controller->isInactive() && !controller->terminate()) return false;
    OSSafeReleaseNULL(controller);
    return true;
}

bool YudiWifiAbi::prepareRadio()
{
    yw_radio radio{};
    if (configured || yudi_wifi_station(&identity, &radio) != YW_READY) return false;
    configured = true;
    return true;
}

bool YudiWifiAbi::start(IOService *provider)
{
    yw_radio radio{};
#ifdef YUDI_WIFI_INTERFACE
    // An IOResources match calls start directly, without the manual factory.
    if (!provider || provider->isInactive() || provider != getProvider()) return false;
#ifdef YUDI_WIFI_SKYWALK
    const bool matched = !configured; // manual factory prepares the radio before start
#endif
    if (!configured && !prepareRadio()) return false;
#endif
    if (!provider || provider != getProvider() || !configured || station ||
        yw_bound_radio(&identity, &radio) != YW_READY || !IO80211Controller::start(provider))
        return false;
    if (getWorkLoop()) station = yudi_create_station(this, identity);
    if (!station) {
        IO80211Controller::stop(provider);
        return false;
    }
    // Both starts have succeeded. Registration only requests matching.
    registerService();
    station->registerService();
#ifdef YUDI_WIFI_SKYWALK
    if (matched) {
        yw_transfer port{};
        port.op = yw_io::match;
        IOReturn rc = yudi_wifi_transfer(this, &port);
        // Starting the station still permits scanning. Never interpret
        // controller start as registration or permission to own xnu0.
        if (rc) IOLog("YudiWifi: native queue registration unavailable (%x)\n", (unsigned)rc);
    }
#endif
    return true;
}

void YudiWifiAbi::stop(IOService *provider)
{
    // IOService termination recursively stops and detaches our sole child
    // before stopping this service. Drop our ownership, never detach twice.
    configured = false;
    OSSafeReleaseNULL(station);
    IO80211Controller::stop(provider);
    identity = {};
}

void YudiWifiAbi::free()
{
    OSSafeReleaseNULL(station);
    IO80211Controller::free();
}

IOReturn YudiWifiAbi::getHardwareAddress(IOEthernetAddress *out)
{
    static_assert(sizeof(*out) == sizeof(identity.addr), "ethernet address size");
    if (!out) return kIOReturnBadArgument;
    *out = {};
    yw_radio radio{};
    if (!configured || yw_bound_radio(&identity, &radio) != YW_READY) return kIOReturnNotReady;
    __builtin_memcpy(out, identity.addr, sizeof(*out));
    return kIOReturnSuccess;
}

IOReturn YudiWifiAbi::getPOWER(IO80211SkywalkInterface *, apple80211_power_data *out)
{
    if (!out) return kIOReturnBadArgument;
    yw_radio radio{};
    unsigned state = configured ? yw_bound_radio(&identity, &radio) : static_cast<unsigned>(YW_STALE);
    unsigned r = yw_power_reply(state, &radio, out, YW_POWER_BYTES);
    if (r == YW_READY) return kIOReturnSuccess;
    return r == YW_BUSY ? kIOReturnBusy : kIOReturnNotReady;
}

template <size_t N>
static IOReturn radioVersion(apple80211_version_data *out, const char (&label)[N])
{
    static_assert(N <= 384, "version length");
    if (!out) return kIOReturnBadArgument;
    unsigned char *p = reinterpret_cast<unsigned char *>(out);
    __builtin_memset(p, 0, 0x188);
    p[0] = 1;
    const UInt16 length = N - 1;
    __builtin_memcpy(p + 4, &length, sizeof(length));
    __builtin_memcpy(p + 6, label, N);
    return kIOReturnSuccess;
}

IOReturn YudiWifiAbi::getDRIVER_VERSION(IO80211SkywalkInterface *, apple80211_version_data *out)
{
    return radioVersion(out, "yudi REC Wi-Fi ABI 2");
}

IOReturn YudiWifiAbi::getHARDWARE_VERSION(IO80211SkywalkInterface *, apple80211_version_data *out)
{
    return radioVersion(out, "yudi QCA6490");
}
