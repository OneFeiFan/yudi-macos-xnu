// SPDX-License-Identifier: MIT
// Real REC sampler, wire codec and guest publisher. Synthetic supply nodes,
// clocks and IOKit objects only. No hardware or wall clock calls.
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <fstream>
#include <string>
#include <map>
#define YP_REPLAY 1
#define YP_SUPPLY "supply/"
#include "host.h"

using clock_sec_t=uint64_t;
using clock_usec_t=uint32_t;
static uint64_t tick,rtc;
static const unsigned kSecondScale=1;
static uint64_t mach_continuous_time() { return tick; }
static void clock_interval_to_absolutetime_interval(unsigned v,unsigned,uint64_t *dst) { *dst=v; }
static void clock_get_calendar_microtime(clock_sec_t *sec,clock_usec_t *us) { *sec=rtc; *us=0; }
#define OSDeclareDefaultStructors(c)
#define OSDefineMetaClassAndStructors(c,base)
#define OSTypeAlloc(c) new c
struct IOService {
    std::map<std::string,uint64_t> num;
    std::map<std::string,std::string> text;
    void setProperty(const char *s,uint64_t n,unsigned) { num[s]=n; }
    void setProperty(const char *s,bool b) { num[s]=b; }
    void setProperty(const char *s,const char *v) { text[s]=v; }
    void removeProperty(const char *s) { num.erase(s); text.erase(s); }
};
static unsigned registrations,updates,live;
static bool busy;
struct IOPMPowerSource {
    virtual ~IOPMPowerSource()=default;
    bool charging,external,installed;
    unsigned now,max;
    void setBatteryInstalled(bool b) { installed=b; }
    void setExternalConnected(bool b) { external=b; }
    void setIsCharging(bool b) { charging=b; }
    void setCurrentCapacity(unsigned n) { now=n; }
    void setMaxCapacity(unsigned n) { max=n; }
    void updateStatus() { ++updates; }
    bool init() { ++live; return true; }
    bool attach(IOService *) { return true; }
    void registerService() { assert(installed && max && now<=max); ++registrations; }
    bool isInactive() { return false; }
    bool terminate() { return !busy; }
    void release() { --live; delete this; }
};
#include "guest.h"

static void put(const char *file,const char *value)
{
    std::ofstream f(std::string("supply/")+file); f<<value<<"\n"; assert(f);
}
static IOService registry;
static YudiPower power;
static uint64_t gap=UINT64_MAX;
static unsigned seq=0;
static yp_sample sample(unsigned boot=0,unsigned mono=0,unsigned spent=1)
{
    auto s=yp_measure();
    if (!boot) boot=tick;
    if (!mono) mono=tick;
    assert(yp_stamp(&s,(uint64_t)boot*1000,(uint64_t)mono*1000,1000000+boot,spent,&gap));
    return s;
}
static void send(yp_sample s)
{
    yp_record r[4];
    yp_encode(r,++seq,s);
    bridge_keyboard keys{};
    int fd=open("input_in",O_RDWR|O_TRUNC|O_CREAT,0600);
    assert(fd>=0 && bridge_keyboard_append(&keys,fd,r,sizeof r) && lseek(fd,0,SEEK_SET)==0);
    for (unsigned i=0;i!=4;i++) {
        yp_record record;
        assert(read(fd,&record,8)==8);
        assert(power.event(&registry,record.type,record.code,record.value));
    }
    close(fd);
}
int main()
{
    tick=100; rtc=1000100;
    send(sample());
    assert(!live && !registry.num.count("YudiBatteryPercent"));
    put("battery/status","Charging"); put("battery/present","1");
    put("usb/online","1"); put("battery/capacity","40");
    put("battery/charge_counter","2000000"); put("battery/charge_full","5000000");
    ++tick; ++rtc; send(sample());
    assert(!live && registry.num.at("YudiBatteryPercent")==40);
    assert(registry.text.at("YudiBatteryStatus")=="Charging");
    put("battery/charge_now","2000000");
    ++tick; ++rtc; send(sample());
    assert(live==1 && registrations==1 && power.battery->now==2000 && power.battery->max==5000);
    assert(power.battery->external && power.battery->charging);
    put("battery/status","Discharging"); put("usb/online","0");
    auto old=sample();
    ++tick; ++rtc; send(sample());
    assert(registrations==1 && !power.battery->external && !power.battery->charging);
    unsigned n=updates;
    send(old);
    assert(updates==n);
    yp_record records[4];
    ++tick; ++rtc;
    yp_encode(records,++seq,sample());
    for (unsigned i=0;i<4;i++) {
        if (i==2) assert(!power.event(&registry,1,40,1));
        power.event(&registry,records[i].type,records[i].code,records[i].value);
    }
    assert(updates==n);
    records[3].value|=0xff000000u;
    for (const auto &r:records) power.event(&registry,r.type,r.code,r.value);
    assert(updates==n);
    busy=true; tick+=YP_TTL;
    for (int i=0;i<250;i++) power.tick(&registry);
    assert(live==1 && registry.num.empty() && registry.text.empty());
    busy=false;
    for (int i=0;i<250;i++) power.tick(&registry);
    assert(!live);
    tick+=8*3600; rtc=1000000+tick;
    send(sample(tick,tick-8*3600));
    assert(registry.num.at("YudiPowerSuspendGap")==1 && live==1);
    tick+=15; rtc+=15;
    send(sample(tick,tick-8*3600));
    assert(!registry.num.at("YudiPowerSuspendGap"));
    tick+=15; rtc-=200;
    send(sample(tick,tick-8*3600));
    assert(!live && !registry.num.count("YudiBatteryPercent"));
    assert(registry.num.at("YudiPowerHostUTC")!=registry.num.at("YudiPowerGuestUTC"));
    ++tick; rtc=tick+1000000;
    put("battery/charge_now","-1"); send(sample());
    assert(!live && registry.num.at("YudiBatteryPercent")==40);
    put("battery/charge_now","1000000"); ++tick; ++rtc; send(sample());
    assert(!live);
    put("battery/charge_now","2000000"); put("battery/capacity","101"); ++tick; ++rtc; send(sample());
    assert(!live && !registry.num.count("YudiBatteryPercent"));
    put("battery/capacity","40"); ++tick; ++rtc; send(sample(tick,tick,1600));
    assert(!live && !registry.num.count("YudiBatteryPercent"));
    put("battery/status","Charging"); ++tick; ++rtc; send(sample());
    assert(!live);
    put("usb/online","1"); ++tick; ++rtc; send(sample());
    assert(live==1); power.clear(&registry); assert(!live && registry.text.empty() && registry.num.empty());
    puts("PASS host -> 4x8 input_in -> guest, charging, missing mAh, malformed data, HID, expiry, 8h suspend, clock skew");
}
