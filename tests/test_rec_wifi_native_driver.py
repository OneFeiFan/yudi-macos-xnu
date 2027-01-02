# SPDX-License-Identifier: MIT
"""Run the projected station driver against the real slot in a mocked IOKit.

Requests use the 26B123 layout that WCLJoinRequest::fillAssocCandidatesList
writes. Covers the driver's half only, see test_rec_wifi_native.py for the rest.
"""
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT/'tests'
NATIVE = ROOT/'tools/boot-menu/wifi/native/stage.py'


def swap(text, *pairs):
    for old, new in pairs:
        if text.count(old) != 1:
            raise ValueError('mock changed: '+old)
        text = text.replace(old, new)
    return text


def mock_controller(ctrl, fixture):
    # The legacy scaffold drops the IOKit reporter. Keep the real projected
    # card query when replacing the rest of the controller with that fixture.
    decl = 'IOReturn getCARD_CAPABILITIES(IO80211SkywalkInterface *, apple80211_capability_data *) override'
    real = ctrl.read_text()
    start = real.index('IOReturn YudiWifiAbi::getCARD_CAPABILITIES(')
    body = real[start:real.index('\n}', start)+2]
    mock = swap(fixture.read_text(), (decl+'\n        { return kIOReturnUnsupported; }', decl+';'))
    ctrl.write_text(mock+'\n'+body+'\n')


def stage(root):
    """The deployed-kit scaffold of test_rec_wifi_connection, on the native sources."""
    source = (TESTS/'test_rec_wifi_connection.py').read_text()
    source = swap(source, ("runpy.run_path(str(WIFI/'queue/segments/stage.py'))['stage'](root)",
                           f"runpy.run_path({str(NATIVE)!r})['guest'](root)"),
                  ("ctrl.write_bytes(fixture.read_bytes())", "mock_controller(ctrl, fixture)"))
    scope = {'__name__': 'scaffold', '__file__': str(TESTS/'test_rec_wifi_connection.py'),
             'mock_controller': mock_controller}
    exec(compile(source, 'scaffold', 'exec'), scope)
    return scope['stage'](root)


def check_rx_source(kit, collection):
    """Check the actual stripped station call site in the 26B123 product.

    A mock cannot prove which queue is registered with the stock kernel.
    Fail closed if the compiler changes this short argument setup sequence.
    """
    import capstone as cs
    parser = runpy.run_path(str(kit/'kernel/scripts/fileset_kc.py'))['Kernelcache']
    image = parser(collection.read_bytes())
    sky = image.macho('com.apple.iokit.IOSkywalkFamily')
    prepare, = (addr for name, kind, _, _, addr in image.symbols(sky)
                if name == '__ZN15IOSkywalkPacket7prepareEP20IOSkywalkPacketQueueyj'
                and (kind & 14) == 14 and addr)
    net = image.macho('org.xnulinux.driver.XnuEthernet')
    text, = (seg for seg in net['segments'] if seg['name'] == '__TEXT_EXEC')
    va, size = text['va'], text['filesize']
    offset = image.file_offset(va, size)
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    md.skipdata = True
    ops = list(md.disasm_lite(image.data[offset:offset+size], va))
    calls = [i for i, (_, _, op, arg) in enumerate(ops)
             if op == 'bl' and int(arg.lstrip('#'), 0) == prepare]
    if len(calls) != 1 or calls[0] < 3:
        raise ValueError('review the station prepare call count')
    i = calls[0]
    pc = ops[i][0]
    for n, reg in enumerate(('x1', 'x2', 'w3')):
        addr, length, op, arg = ops[i-3+n]
        if (addr, length, op, arg) != (pc-12+4*n, 4, 'mov', reg+', #0'):
            raise ValueError(f'review prepare argument {reg} at {addr:#x}: {op} {arg}')
    print(f'RX_SOURCE_OK call={pc:#x} prepare(nullptr, 0, 0)')


class Driver(unittest.TestCase):
    def test_driver(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            work = Path(d)
            wifi = stage(work/'tree')
            unit = work/'tree/tests/fox_wifi_lifecycle.cpp'
            # A new packet owns a handle. Skywalk only attaches its
            # fragments on prepare. Both successful enqueue and release of
            # a prepared packet can dispatch to its source queue (26B123).
            # A pool allocation here has no submitting queue.
            model = unit.parent/'fox_wifi_skywalk.inc'
            model.write_text(swap(model.read_text(),
                ('return const_cast<unsigned char *>(FIELD->bytes);',
                 '''lastPacketBase=reinterpret_cast<uintptr_t>(FIELD->bytes);
    return const_cast<unsigned char *>(FIELD->bytes);'''),
                ('unsigned fragments=1,', '''IOSkywalkPacketQueue *source=nullptr;
    unsigned fragments=1,'''),
                ('delete static_cast<ModelPacket *>(p); ++rxReturned;',
                 '''assert(!static_cast<ModelPacket *>(p)->source && "unexpected pool packetCompletion");
    delete static_cast<ModelPacket *>(p); ++rxReturned;'''),
                ('delete static_cast<ModelPacket *>(*p); ++rxDone;',
                 '''assert(!static_cast<ModelPacket *>(*p)->source && "unexpected RX packetCompletion");
    delete static_cast<ModelPacket *>(*p); ++rxDone;'''),
                ('*out=new ModelPacket(this); ++rxAllocated;', '''auto *rx=new ModelPacket(this);
    rx->fragments=0;
    *out=rx; ++rxAllocated;'''),
                ('static unsigned factoryStep,', '''static unsigned prepareCalls, prepareFragments=1;
static bool failPrepare;
IOReturn IOSkywalkPacket::prepare(IOSkywalkPacketQueue *queue, unsigned long long cookie, unsigned options)
{
    auto *rx=static_cast<ModelPacket *>(this);
    assert(!cookie && !options && !rx->fragments && !rx->source);
    ++prepareCalls;
    if (failPrepare) return kIOReturnError;
    rx->source=queue;
    rx->fragments=prepareFragments;
    return kIOReturnSuccess;
}
static unsigned factoryStep,''')))
            # The FKI copy is performed by the host. A packet's virtual
            # address is guest-only, including the offset within a TX buflet.
            text = swap(unit.read_text(),
                ('extern "C" long linux64_net_send(const void *p,unsigned long n) {',
                 '''static uintptr_t lastPacketBase;
static const void *rxStaging;
static unsigned hostRx,hostTx;
static void hostBuffer(const void *ptr) {
    assert(ptr && (!lastPacketBase || reinterpret_cast<uintptr_t>(ptr)-lastPacketBase>=2048)
           && "Skywalk address reached the host copy");
}
extern "C" long linux64_net_send(const void *p,unsigned long n) {
    const void *ptr=p;
    hostBuffer(ptr);
    assert(rxStaging && ptr==rxStaging && n==64);
    assert(!memcmp(static_cast<const unsigned char *>(ptr)+6,"\\x02\\0\\0\\0\\0\\x09",6));
    ++hostTx;'''),
                ('extern "C" long linux64_net_recv(void *ptr,unsigned long n) {',
                 '''extern "C" long linux64_net_recv(void *ptr,unsigned long n) {
    hostBuffer(ptr);
    if (receiveCount>0) { rxStaging=ptr; ++hostRx; }'''),
                ('struct IOService : OSObject {', '''
static UInt64 mach_continuous_time();
static void clock_interval_to_absolutetime_interval(unsigned,unsigned,UInt64 *);
static OSObject *gateOwner;
static unsigned busyReads;
static void IODelay(unsigned) { now=now; if (busyReads && !--busyReads) radioStatus=YW_READY; }
#define OSDynamicCast(cls,obj) dynamic_cast<cls *>(obj)
struct OSSymbol : OSObject { static OSSymbol *withCString(const char *) { return new OSSymbol; } };
struct OSDictionary : OSObject { static OSDictionary *withCapacity(unsigned) { return new OSDictionary; } };
struct IOService : OSObject {
    IOService *copyClientWithCategory(const OSSymbol *) { if (child) child->retain(); return child; }
    void removeProperty(const char *key) { assert(!strcmp(key,"YudiXnu0Gate")); gateOwner=nullptr; }
    static void publishResource(const char *key,OSObject *owner) {
        assert(!strcmp(key,"YudiXnu0Gate") && owner); gateOwner=owner;
    }'''),
                ('size==YW_BEACON_BYTES+6', 'size==YW_BEACON_BYTES+14'),
                ('struct apple80211_leave_network {};', '''struct apple80211_leave_network {};
struct apple80211_beacon_msg { unsigned char data[0x844]; };
struct apple80211_extended_bss_info { unsigned char data[0x224]; };
struct apple80211_fastlane { unsigned char enabled, overrideACM; };
struct apple80211_rssi_data { int v[13]; };
struct apple80211_rate_data { int v[6]; };
static int radioDbm;
static unsigned bssDuringAssoc;'''),
                ('virtual IOReturn setWCL_LEAVE_NETWORK(', '''virtual IOReturn getWCL_BSS_INFO(apple80211_beacon_msg *) = 0;
    virtual IOReturn getRSSI(apple80211_rssi_data *) = 0;
    virtual IOReturn getRATE(apple80211_rate_data *) = 0;
    virtual IOReturn getWCL_EXTENDED_BSS_INFO(apple80211_extended_bss_info *) = 0;
    virtual IOReturn setWCL_UPDATE_FAST_LANE(apple80211_fastlane *) = 0;
    virtual IOReturn setWCL_LEAVE_NETWORK('''),
                ('events.push_back(event);', '''events.push_back(event);
        if (event == YW_ASSOC_DONE && !static_cast<unsigned char *>(data)[0]) {
            // WCLNetManager queries the BSS before it will keep the link.
            apple80211_beacon_msg b{};
            assert(!getWCL_BSS_INFO(&b));
            assert(!memcmp(b.data+41, static_cast<unsigned char *>(data)+5, 6));
            apple80211_extended_bss_info ext{};
            assert(!getWCL_EXTENDED_BSS_INFO(&ext) && ext.data[4]==3);
            apple80211_fastlane off{};
            assert(!setWCL_UPDATE_FAST_LANE(&off));
            ++bssDuringAssoc;
        }'''),
                ('bool getProperty(const char *);', 'OSObject *getProperty(const char *);'),
                ('bool IOService::getProperty(const char *key) {', '''OSObject *IOService::getProperty(const char *key) {
    if (!strcmp(key,"YudiXnu0Gate")) return gateOwner;'''),
                ('state->flags=radioFlags;', 'state->flags=radioFlags; state->dbm=radioDbm;'),
                ('return ethernet;', 'return ethernet ? this : nullptr;'),
                ('static bool registeredBSD, lastLink;', 'static bool registeredBSD, lastLink, lingeringBSD;'),
                ('return registeredBSD && !zeroBSD ? resources : nullptr;',
                 'return (registeredBSD && !zeroBSD) || lingeringBSD ? resources : nullptr;'),
                ('    bool initBSDInfo(', '''    bool stackEnabled() { assert(registeredBSD && !zeroBSD); return true; }
    bool initBSDInfo('''),
                ('int main() {', '''#include "fox_wifi_leave.inc"
#include "test_rec_wifi_native_driver.inc"
int main() {
    if (std::getenv("YUDI_NATIVE")) { IOService provider; (void)&replay_depart; native(provider); clean(); return 0; }'''))
            unit.write_text(text)
            flags = ['-I', TESTS, '-I', wifi, '-Wall', '-Wextra', '-Werror', '-O1', '-g',
                     '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']
            sp.run(['cc', '-std=c11', *flags, '-c', wifi/'scan-client.c', '-o', work/'client.o'], check=True)
            sp.run(['c++', '-std=c++17', *flags, '-pthread', '-DYUDI_WIFI_INTERFACE=1', '-DYUDI_WIFI_HANDOFF=1',
                    '-DYUDI_WIFI_SKYWALK=1', unit, work/'client.o', '-o', work/'test'], check=True)
            out = sp.run([work/'test'], env={'YUDI_NATIVE': '1'}, check=True, timeout=20, text=True, stdout=sp.PIPE).stdout
            self.assertIn('NATIVE-DRIVER OK', out)
            self.assertIn('SAME_INTERFACE binds=0 queues_created=0 held_join=1', out)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--check-kc']:
        if len(sys.argv) != 4:
            raise SystemExit('usage: --check-kc KIT KC_BIN')
        check_rx_source(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        unittest.main()
