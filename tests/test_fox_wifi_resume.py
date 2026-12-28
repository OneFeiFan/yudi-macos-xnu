# SPDX-License-Identifier: MIT
"""Replay the real controller matching boundary without IOKit, devices or radios."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class MatchAfterReport(unittest.TestCase):
    def test_delayed(self):
        out=ROOT/'out/rec-wifi-resume'
        out.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            work=Path(tmp)
            stage=runpy.run_path(str(ROOT/'tools/boot-menu/wifi/resume/stage.py'))['stage']
            wifi=stage(work/'tree')
            test=work/'tree/tests/fox_wifi_lifecycle.cpp'
            source=test.read_text().replace('struct IOService : OSObject {','''
static UInt64 mach_continuous_time();
static void clock_interval_to_absolutetime_interval(unsigned,unsigned,UInt64 *);
static OSObject *gateOwner;
static unsigned offers;
#define OSDynamicCast(cls,obj) dynamic_cast<cls *>(obj)
struct OSSymbol : OSObject {
    static OSSymbol *withCString(const char *key) {
        assert(!strcmp(key,"YudiWifiAbi"));
        return new OSSymbol;
    }
};
struct IOService : OSObject {
    IOService *copyClientWithCategory(const OSSymbol *) {
        if (child) child->retain();
        return child;
    }
    void removeProperty(const char *key) {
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
#include "fox_wifi_resume.inc"
int main() {
    if (std::getenv("YUDI_RESUME_REPLAY")) {
        IOService provider;
        (void)&replay_depart;
        replay_resume(provider);
        clean();
        return 0;
    }''')
            test.write_text(source)
            opts=['-Wall','-Wextra','-Werror','-I',str(wifi)]
            if os.environ.get('YUDI_RESUME_SANITIZE')=='1':
                opts+=['-O1','-fno-sanitize-recover=all','-fsanitize=address,undefined',
                       '-fno-omit-frame-pointer','-no-pie']
            subprocess.run(['cc','-std=c11',*opts,'-c',wifi/'scan-client.c','-o',work/'client.o'],
                           check=True,timeout=30)
            subprocess.run(['c++','-std=c++17',*opts,'-pthread','-DYUDI_WIFI_INTERFACE=1',
                            '-DYUDI_WIFI_HANDOFF=1','-DYUDI_WIFI_SKYWALK=1',test,work/'client.o',
                            '-o',work/'test'],check=True,timeout=60)
            result=subprocess.run([work/'test'],env=dict(os.environ,YUDI_RESUME_REPLAY='1'),
                                  check=True,timeout=5,text=True,stdout=subprocess.PIPE)
            self.assertIn('WIFI-13 PASS:',result.stdout)
            print(result.stdout.rstrip())


if __name__=='__main__':
    unittest.main()
