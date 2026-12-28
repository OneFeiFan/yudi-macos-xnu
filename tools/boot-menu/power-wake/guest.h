// SPDX-License-Identifier: MIT
#pragma once
#include "wire.h"
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <kern/clock.h>
#include <mach/mach_time.h>

// No new provider personality. Create a real power source only when both
// physical capacities in mAh and the charging state are available.
class YudiBattery : public IOPMPowerSource {
    OSDeclareDefaultStructors(YudiBattery)
public:
    void publish(yp_sample s) {
        setBatteryInstalled(true);
        setExternalConnected(((s.flags>>12)&3)==YP_YES);
        setIsCharging(((s.flags>>7)&7)==YP_CHARGING);
        setMaxCapacity(s.mah>>16);
        setCurrentCapacity(s.mah&65535);
        updateStatus();
    }
};
OSDefineMetaClassAndStructors(YudiBattery, IOPMPowerSource)

struct YudiPower {
    YudiPowerReceive rx{};
    YudiBattery *battery=nullptr;
    uint64_t deadline=0;
    unsigned checks=0;
    bool removing=false;

    void unplug() {
        if (!battery) return;
        removing=true;
        if (battery->isInactive() || battery->terminate()) {
            battery->release();
            battery=nullptr;
            removing=false;
        }
    }
    void clear(IOService *owner) {
        if (deadline) {
            owner->removeProperty("YudiBatteryPercent");
            owner->removeProperty("YudiBatteryStatus");
            owner->removeProperty("YudiUsbOnline");
            owner->removeProperty("YudiPowerHostUTC");
            owner->removeProperty("YudiPowerGuestUTC");
            owner->removeProperty("YudiPowerUptime");
            owner->removeProperty("YudiPowerSuspendGap");
            deadline=0;
        }
        unplug();
    }
    void tick(IOService *owner) {
        if (++checks<250) return;
        checks=0;
        if (deadline && mach_continuous_time()>=deadline) clear(owner);
        else if (removing) unplug();
    }
    bool event(IOService *owner,unsigned type,unsigned code,uint32_t value) {
        if (!rx.feed(type,code,value)) return type==YP_TYPE;
        yp_sample s=rx.pending;
        uint64_t delta=0;
        clock_interval_to_absolutetime_interval(YP_TTL,kSecondScale,&delta);
        if (!delta) { clear(owner); return true; }
        deadline=mach_continuous_time()+delta;
        clock_sec_t utc=0;
        clock_usec_t us=0;
        clock_get_calendar_microtime(&utc,&us);
        owner->setProperty("YudiPowerHostUTC",s.utc_s,64);
        owner->setProperty("YudiPowerGuestUTC",utc,64);
        owner->setProperty("YudiPowerUptime",s.boot_s,64);
        owner->setProperty("YudiPowerSuspendGap",!!(s.flags&YP_WAKE));
        // No attempt to change either system's time. A delayed packet and
        // skewed calendars are indistinguishable. Suppress both as stale.
        uint64_t a=s.utc_s,b=utc;
        bool current=(a>b?a-b:b-a)<=10;
        unsigned pct=s.flags&127, status=(s.flags>>7)&7, online=(s.flags>>12)&3;
        const char *const names[]={"","Charging","Discharging","Full","Not charging"};
        if (current && pct<=100) owner->setProperty("YudiBatteryPercent",pct,32);
        else owner->removeProperty("YudiBatteryPercent");
        if (current && status) owner->setProperty("YudiBatteryStatus",names[status]);
        else owner->removeProperty("YudiBatteryStatus");
        if (current && online) owner->setProperty("YudiUsbOnline",online==YP_YES);
        else owner->removeProperty("YudiUsbOnline");
        if (!current || !yp_native(s)) { unplug(); return true; }
        if (removing) return true;
        if (battery) { battery->publish(s); return true; }
        auto *ps=OSTypeAlloc(YudiBattery);
        if (!ps) return true;
        if (!ps->init() || !ps->attach(owner)) { ps->release(); return true; }
        ps->publish(s);
        ps->registerService();
        battery=ps;
        return true;
    }
};
