// SPDX-License-Identifier: MIT
// Optional one-shot bring-up check for the real hostcall. Runs after en0
// registration. No new interface, private driver objects or network changes.
#include <IOKit/IOLib.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOWorkLoop.h>
#include <kern/clock.h>
#include <libkern/c++/OSSymbol.h>
#include "wcl-scan.h"

namespace {
struct Check {
    yw_client client;
    yw_filter filter;
    yw_message message;
    IOWorkLoop *loop;
    UInt64 limit;
    unsigned samples, formatted, finalStatus;
    bool ending;
};
Check *check;

unsigned int classSize(const char *name)
{
    const OSSymbol *symbol = OSSymbol::withCString(name);
    if (!symbol) return 0;
    const OSMetaClass *meta = OSMetaClass::getMetaClassWithName(symbol);
    unsigned size = meta ? meta->getClassSize() : 0;
    symbol->release();
    return size;
}

void advance(OSObject *, IOTimerEventSource *timer)
{
    Check *s = check;
    if (!s) return;
    UInt64 now;
    clock_get_uptime(&now);
    if (!s->ending && !s->client.active) {
        IOLog("YUDI_WLAN_SIZES controller=%u station=%u protocol=%u skywalk=%u\n",
              classSize("IO80211Controller"), classSize("IO80211InfraInterface"),
              classSize("IO80211InfraProtocol"), classSize("IO80211SkywalkInterface"));
        unsigned result = yudi_wifi_begin(&s->client);
        if (result != YW_PENDING) {
            s->ending = true;
            s->finalStatus = result;
        }
    }
    if (now >= s->limit) {
        s->ending = true;
        s->finalStatus = YW_ERROR;
    }
    unsigned delay = 5;
    for (unsigned i = 0; !s->ending && i != 4; ++i) {
        unsigned result = yudi_wifi_next(&s->client);
        if (result == YW_PENDING || result == YW_BUSY) { delay = 100; break; }
        if (result == YW_READY && s->client.total) {
            ++s->samples;
            if (yw_beacon(&s->filter, &s->client.request.record, &s->message)) ++s->formatted;
            if (s->client.next < s->client.total) continue;
        }
        s->finalStatus = result;
        s->ending = true;
    }
    if (!s->ending && timer->setTimeoutMS(delay) == kIOReturnSuccess) return;
    unsigned end = s->client.active ? yudi_wifi_stop(&s->client) : YW_STALE;
    if (end == YW_BUSY && now < s->limit && timer->setTimeoutMS(5) == kIOReturnSuccess) return;
    yw_radio radio{};
    const unsigned state = yudi_wifi_radio(&radio);
    unsigned char power[YW_POWER_BYTES], channel[YW_CHANNEL_BYTES];
    IOLog("YUDI_WLAN_RADIO status=%u flags=%u power_reply=%u channel_reply=%u\n",
          state, radio.flags, yw_power_reply(state, &radio, power, sizeof(power)),
          yw_channel_reply(state, &radio, channel, sizeof(channel)));
    // Do not print, persist or substitute the address, even in a diagnostic.
    yw_station identity{};
    IOLog("YUDI_WLAN_ADDRESS status=%u\n", yudi_wifi_station(&identity, &radio));
    IOLog("YUDI_WLAN_SCAN status=%u count=%u packed=%u end=%u\n",
          s->finalStatus, s->samples, s->formatted, end);
    check = nullptr;
    s->loop->removeEventSource(timer);
    timer->release();
    IOFree(s, sizeof(Check));
}
} // namespace

void yudi_wifi_once(OSObject *owner, IOWorkLoop *loop)
{
    if (check || !loop) return;
    auto *state = static_cast<Check *>(IOMallocZero(sizeof(Check)));
    if (!state) return;
    auto *timer = IOTimerEventSource::timerEventSource(owner, &advance);
    if (timer && loop->addEventSource(timer) == kIOReturnSuccess) {
        state->loop = loop;
        clock_interval_to_deadline(33, kSecondScale, &state->limit);
        check = state;
        if (timer->setTimeoutMS(8000) == kIOReturnSuccess) return;
        check = nullptr;
        loop->removeEventSource(timer);
    }
    OSSafeReleaseNULL(timer);
    IOFree(state, sizeof(Check));
}
