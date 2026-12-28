# SPDX-License-Identifier: MIT
"""One offline WCL -> foreground -> host completion -> Skywalk -> leave replay."""
from pathlib import Path
import os
import subprocess as sp
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT/'tools/boot-menu/wifi'
TESTS = ROOT/'tests'


def edit(path, old, new):
    s = path.read_text()
    if s.count(old) != 1:
        raise ValueError('unexpected test fixture: '+old)
    path.write_text(s.replace(old,new))


def stage(root):
    w = runpy.run_path(str(WIFI/'queue/segments/stage.py'))['stage'](root)
    stub = runpy.run_path(str(WIFI/'switch/guest/stage.py'))['stage'](root.parent/'fixture')
    # As in test_fox_wifi_queue_publish, the mock has no controller reporter.
    def match(path):
        t = path.read_text()
        return t[t.index('    // Both starts have succeeded.'):t.index('void YudiWifiAbi::stop(')]
    ctrl = w/'controller-probe.cpp'
    fixture = stub/ctrl.name
    if match(fixture) != match(ctrl):
        raise ValueError('controller match changed')
    ctrl.write_bytes(fixture.read_bytes())
    # Expose the real address setter under the mocked IO80211 superclass.
    edit(w/'station-probe.cpp', '#include "station-decline.inc"', '''#include "station-decline.inc"
#else
    IOReturn setMacAddress(mloAddrArray &) override;
#endif
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY''')
    unit = root/'tests/fox_wifi_lifecycle.cpp'
    edit(unit,'size==YW_BEACON_BYTES+3','size==YW_BEACON_BYTES+6')
    edit(unit, 'struct IO80211Controller : IOService {', '''
enum { kIOMediumEthernetNone=34, kIOMediumEthernetAuto=32,
       kIOMediumIEEE80211Auto=128, kIOMediumIEEE80211None=130 };
struct mloAddrArray { unsigned char primary[6]; };
struct IONetworkMedium : OSObject {
    static IONetworkMedium *medium(unsigned k,unsigned speed) {
        assert(k==128 && !speed); return new IONetworkMedium;
    }
    static bool addMedium(OSDictionary *d,IONetworkMedium *m) { return d && m; }
};
struct IO80211Controller : IOService {
    bool publishMediumDictionary(OSDictionary *d) { return d; }
    bool setSelectedMedium(IONetworkMedium *m) { return m; }''')
    edit(unit,'struct IO80211InfraProtocol : IOService {','''struct IO80211InfraProtocol : IOService {
    virtual IOReturn setMacAddress(mloAddrArray &)=0;''')
    edit(unit,'memset(d,0,len);','''memset(d,0,len);
        auto *p=static_cast<unsigned char *>(d);
        p[8]=2; p[36]=34; p[40]=32;''')
    edit(unit,'extern "C" long linux64_net_send(const void *,unsigned long n) {','''
static const unsigned char *expectTx;
static unsigned txLength=64,rxLength=64;
extern "C" long linux64_net_send(const void *p,unsigned long n) {
    if (expectTx) {
        assert(registeredBSD && txLength==n && !memcmp(p,expectTx,n));
        ++sent; return n;
    }''')
    edit(unit,'    return receiveCount;', '    long once=receiveCount; receiveCount=0; return once;')
    sky=root/'tests/fox_wifi_skywalk.inc'
    for a,b in [('n==64);','n==rxLength);'),('getDataLength()==64);','getDataLength()==txLength);'),
                ('getDataLength()==64 &&','getDataLength()==rxLength &&'),
                ('getDataVirtualAddress(),64));','getDataVirtualAddress(),rxLength));')]:
        edit(sky,a,b)
    for src in (WIFI/'desktop/quick/window.h', WIFI/'desktop/ui/session.h'):
        (w/src.name).write_bytes(src.read_bytes())
    return w


class Connection(unittest.TestCase):
    def test_connection(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as tmp:
            view=Path(tmp)
            tests=view/'tests'
            tests.mkdir()
            for src in TESTS.glob('fox_wifi*'):
                if src.is_file():
                    (tests/src.name).symlink_to(src)
            desk=view/'tools/boot-menu/wifi/desktop'
            desk.mkdir(parents=True)
            (desk/'candidate.h').symlink_to(WIFI/'desktop/candidate.h')
            (desk/'stage.py').write_text(f"import runpy\nstage=runpy.run_path({str(Path(__file__).resolve())!r})['stage']\n")
            # Model the OS container allocation in the older setter harness.
            fixture=tests/'test_fox_desktop_wifi.py'
            fixture.write_bytes((TESTS/fixture.name).read_bytes())
            edit(fixture,'struct OSDictionary : OSObject {','''struct OSDictionary : OSObject {
    static OSDictionary *withCapacity(unsigned n) { assert(n==1); return new OSDictionary(nullptr); }''')
            (tests/'test_fox_desktop_wifi.inc').write_bytes(Path(__file__).with_suffix('.inc').read_bytes())
            # Use the deployed workday projection, not the older installer
            # input. The test scaffolding comes from the drain harness.
            fixture_code=runpy.run_path(str(TESTS/'test_fox_wifi_switch_drain.py'))['fixture']
            base=runpy.run_path(str(WIFI/'switch/drain/stage.py'))['stage'](view/'fixture-tree')
            fixture_code(view,base)
            rec=runpy.run_path(str(WIFI/'workday/stage.py'))['stage'](view/'rec-tree')
            inc=view/'session.inc'
            model=inc.read_text().split('static void scan(void)')[0]
            for x in ('struct yw_client client','struct yd_ticket firstTicket','struct yw_key initialJoin'):
                model=model.replace('static '+x+';', '')
            inc.write_text(model)
            # No scan socket in this replay. Use only the octet parser.
            scan=(rec/'scan.c').read_text()
            (view/'octets.inc').write_text(scan[scan.index('static int hex('):scan.index('static int info(')])
            flags=['-Wall','-Wextra','-Werror','-O1','-fsanitize=address,undefined',
                   '-fno-sanitize-recover=all','-I',rec,'-I',view,'-I',WIFI/'desktop',
                   '-I',WIFI/'desktop/ui','-I',WIFI]
            sp.run(['cc','-std=c11',*flags,'-c',TESTS/'test_rec_wifi_connection.c',
                    '-o',view/'host.o'],check=True)
            sp.run(['c++','-std=c++17',*flags,'-no-pie',TESTS/'test_fox_wifi_switch_writer.cpp',
                    '-o',view/'writer'],check=True)
            edit(fixture,"test,work/'client.o',","test,work/'client.o',ROOT/'host.o',")
            edit(fixture,"[work/'test'],env=", "[work/'test'],cwd=ROOT/'state',env=")
            runner=runpy.run_path(str(fixture))['DesktopWireless']
            with sp.Popen([view/'writer','switch'],cwd=view,text=True,
                          stdin=sp.PIPE,stdout=sp.PIPE) as menu:
                try:
                    self.assertEqual(menu.stdout.readline(),'READY\n')
                    with patch.dict(os.environ,{'YUDI_DESKTOP_SANITIZE':'1'}):
                        runner('test_menu_choice').test_menu_choice()
                finally:
                    menu.communicate('\n',timeout=5)
                self.assertEqual(menu.returncode,0)


if __name__=='__main__':
    unittest.main()
