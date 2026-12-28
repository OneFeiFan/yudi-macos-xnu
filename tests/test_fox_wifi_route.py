# SPDX-License-Identifier: MIT
"""Offline projection and link and DHCP replay, leaving WIFI-9 unchanged."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
WIFI=ROOT/'tools/boot-menu/wifi'


class Route(unittest.TestCase):
    def test_route(self):
        (ROOT/'out/rec-wifi-route').mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out/rec-wifi-route',prefix='test-') as d:
            out=Path(d)
            src=out/'tree'
            w=runpy.run_path(str(WIFI/'route-stage.py'))['stage'](src)
            test=src/'tests/fox_wifi_lifecycle.cpp'
            data=test.read_text()
            # Simulate one transport delivery per receive. Preserve real
            # queue, data-path, IOLock and ownership transition logic.
            data=data.replace('    bool initBSDInfo(','''    bool stackEnabled() {
        assert(registeredBSD && !zeroBSD);
        return true;
    }
    bool initBSDInfo(''')
            data=data.replace('extern "C" long linux64_net_send(const void *,unsigned long n) {',
                              '''static const unsigned char *expectTx;
static unsigned txLength, rxLength;
extern "C" long linux64_net_send(const void *ptr,unsigned long n) {
    if (expectTx) {
        assert(registeredBSD && n==txLength && !memcmp(ptr,expectTx,n));
        ++sent;
        return n;
    }''').replace('    return receiveCount;',
                   '    long once=receiveCount; receiveCount=0; return once;')
            packet=src/'tests/fox_wifi_skywalk.inc'
            model=packet.read_text().replace('assert(!offset && n==64);',
                                             'assert(!offset && n==rxLength);')
            model=model.replace('getDataLength()==64);','getDataLength()==txLength);')
            model=model.replace('getDataLength()==64 &&','getDataLength()==rxLength &&')
            packet.write_text(model.replace('getDataVirtualAddress(),64));',
                                            'getDataVirtualAddress(),rxLength));'))
            data=data.replace('int main() {','''#include "fox_wifi_leave.inc"
#include "fox_wifi_route.inc"
int main() {
    if (std::getenv("YUDI_ROUTE_REPLAY")) {
        IOService endpoint;
        (void)&replay_depart;
        replay_route(endpoint);
        clean();
        return 0;
    }''')
            test.write_text(data)
            opts=['-Wall','-Wextra','-Werror','-I',str(w)]
            if os.environ.get('YUDI_ROUTE_SANITIZE')=='1':
                opts+=['-O1','-fno-sanitize-recover=all','-fsanitize=address,undefined',
                       '-fno-omit-frame-pointer','-no-pie']
            subprocess.run(['cc','-std=c11',*opts,'-c',w/'scan-client.c','-o',out/'client.o'],
                           check=True,timeout=30)
            subprocess.run(['c++','-std=c++17',*opts,'-pthread','-DYUDI_WIFI_INTERFACE=1',
                           '-DYUDI_WIFI_HANDOFF=1','-DYUDI_WIFI_SKYWALK=1',test,out/'client.o',
                           '-o',out/'replay'],check=True,timeout=60)
            result=subprocess.run([out/'replay'],env=dict(os.environ,YUDI_ROUTE_REPLAY='1'),
                                  check=True,timeout=5,text=True,stdout=subprocess.PIPE)
            self.assertIn('WIFI-10 PASS:', result.stdout)
            print(result.stdout.rstrip())


if __name__=='__main__':
    unittest.main()
