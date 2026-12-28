# SPDX-License-Identifier: MIT
"""Replay real WCL requests and the IOKit confirmation setter without IOKit, devices or radios."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class DesktopWireless(unittest.TestCase):
    def test_menu_choice(self):
        out=ROOT/'out/rec-desktop-wifi'
        out.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            work=Path(tmp)
            stage=runpy.run_path(str(ROOT/'tools/boot-menu/wifi/desktop/stage.py'))['stage']
            wifi=stage(work/'tree')
            (wifi/"candidate.h").write_bytes((ROOT/"tools/boot-menu/wifi/desktop/candidate.h").read_bytes())
            # Exercise production setProperties as well as the loop. Enable
            # just these two declarations in the isolated IOKit replay.
            for filename in ('station-probe.cpp','decision.inc'):
                header=wifi/filename
                before=header.read_text()
                marker='#ifndef YUDI_WIFI_LIFECYCLE_REPLAY\n'
                target=marker+('    IOReturn setProperties(' if filename.endswith('.cpp')
                               else 'IOReturn YudiStationProbe::setProperties(')
                self.assertEqual(before.count(target),1)
                header.write_text(before.replace(target,target.replace(marker,'#if 1\n')))
            test=work/'tree/tests/fox_wifi_lifecycle.cpp'
            source=test.read_text().replace('struct IOService : OSObject {','''
static UInt64 mach_continuous_time();
static void clock_interval_to_absolutetime_interval(unsigned,unsigned,UInt64 *);
#include "decision.h"
static yd_ticket pending;
static bool failPublish;
static OSObject *gateOwner;
static unsigned offers;
#define OSDynamicCast(cls,obj) dynamic_cast<cls *>(obj)
struct OSSymbol : OSObject {
    static OSSymbol *withCString(const char *key) {
        assert(!strcmp(key,"YudiWifiAbi"));
        return new OSSymbol;
    }
};
struct OSData : OSObject {
    void *data;
    unsigned n=sizeof(yd_reply);
    explicit OSData(void *p):data(p){}
    void *getBytesNoCopy() { return data; }
    unsigned getLength() { return n; }
};
struct OSDictionary : OSObject {
    OSObject *value;
    unsigned count=1;
    explicit OSDictionary(OSObject *v):value(v){}
    unsigned getCount() { return count; }
    OSObject *getObject(const char *key) { assert(!strcmp(key,YD_WRITE)); return value; }
};
using task_t=void *;
static const char *deny;
static task_t current_task() { return &pending; }
static constexpr unsigned kIOReturnNotPrivileged=99;
static constexpr auto kIOClientPrivilegeForeground="foreground";
struct IOUserClient {
    static IOReturn clientHasPrivilege(task_t caller,const char *key) {
        assert(caller==current_task());
        return deny && !strcmp(key,deny) ? kIOReturnNotPrivileged : kIOReturnSuccess;
    }
};
struct IOService : OSObject {
    virtual IOReturn setProperties(OSObject *) { return kIOReturnUnsupported; }
    IOService *copyClientWithCategory(const OSSymbol *) {
        if (child) child->retain();
        return child;
    }
    bool setProperty(const char *key,void *p,unsigned n) {
        assert(!strcmp(key,YD_WAIT) && n==sizeof pending && p && !yd_live(pending));
        if (failPublish) return false;
        memcpy(&pending,p,n);
        return true;
    }
    void removeProperty(const char *key) {
        if (!strcmp(key,YD_WAIT)) { pending={};return; }
        assert(!strcmp(key,"YudiXnu0Gate")); gateOwner=nullptr;
    }
    static void publishResource(const char *key,OSObject *owner) {
        assert(!strcmp(key,"YudiXnu0Gate") && owner);
        gateOwner=owner; ++offers;
    }''')
            source=source.replace('bool getProperty(const char *);','OSObject *getProperty(const char *);')
            source=source.replace('bool IOService::getProperty(const char *key) {',
                                  '''OSObject *IOService::getProperty(const char *key) {
    if (!strcmp(key,"YudiXnu0Gate")) return gateOwner;''')
            source=source.replace('return ethernet;', 'return ethernet ? this : nullptr;')
            source=source.replace('    bool initBSDInfo(', '''    bool stackEnabled() {
        assert(registeredBSD && !zeroBSD); return true;
    }
    bool initBSDInfo(''')
            source=source.replace('int main() {','''#include "fox_wifi_leave.inc"
#include "test_fox_desktop_wifi.inc"
int main() {
    if (std::getenv("YUDI_DESKTOP_REPLAY")) {
        IOService provider;
        (void)&replay_depart;
        replay_desktop(provider);
        clean();
        return 0;
    }''')
            test.write_text(source)
            opts=['-I',str(ROOT/'tests'),'-Wall','-Wextra','-Werror','-I',str(wifi)]
            if os.environ.get('YUDI_DESKTOP_SANITIZE')=='1':
                opts+=['-O1','-fno-sanitize-recover=all','-fsanitize=address,undefined',
                       '-fno-omit-frame-pointer','-no-pie']
            subprocess.run(['cc','-std=c11',*opts,'-c',wifi/'scan-client.c','-o',work/'client.o'],
                           check=True,timeout=30)
            subprocess.run(['c++','-std=c++17',*opts,'-pthread','-DYUDI_WIFI_INTERFACE=1',
                            '-DYUDI_WIFI_HANDOFF=1','-DYUDI_WIFI_SKYWALK=1',test,work/'client.o',
                            '-o',work/'test'],check=True,timeout=60)
            result=subprocess.run([work/'test'],env=dict(os.environ,YUDI_DESKTOP_REPLAY='1'),
                                  check=True,timeout=5,text=True,stdout=subprocess.PIPE)
            self.assertIn('Desktop Wi-Fi PASS:',result.stdout)
            print(result.stdout.rstrip())


if __name__=='__main__':
    unittest.main()
