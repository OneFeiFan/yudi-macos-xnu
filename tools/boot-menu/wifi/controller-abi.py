#!/usr/bin/env python3
"""Inspect & compile the 26B123 arm64e controller contract, without loading a service.

Uses the same SDK and XNU compilation database as the hosted kernel. The
probes are link-only. Never ship them in a bootable KC.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import re
import subprocess
import sys
import tempfile

WLAN = "com.apple.iokit.IO80211Family"
NET = "com.apple.iokit.IONetworkingFamily"
BCM = "com.apple.driver.AppleBCMWLANCore"
CONTROLLER = "IO80211Controller"
INTERFACE = "IO80211InfraInterface"
PROTOCOL = "IO80211InfraProtocol"
PROVIDER = "AppleBCMWLANInfraProtocol"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def names(mangled):
    text = '\n'.join(name[1:] for name in mangled)
    out = subprocess.check_output(['c++filt'], input=text, text=True).splitlines()
    require(len(out) == len(mangled), 'demangler output truncated')
    return out


def station_projection(out, protocol, impl_names, getters, skywalk=False):
    """Offline only: bind inherited slots by name and declare the typed station tail."""
    inherited = {
        21: 'bool init()', 22: 'void free()', 77: 'bool init(OSDictionary*)',
        132: 'bool willTerminate(IOService*, IOOptionBits)',
        133: 'bool didTerminate(IOService*, IOOptionBits, bool*)',
        137: 'IOReturn configureReport(IOReportChannelList*, unsigned int, void*, void*)',
        138: 'IOReturn updateReport(IOReportChannelList*, unsigned int, void*, void*)',
        190: 'bool start(IOService*)', 191: 'void stop(IOService*)',
        195: 'bool handleOpen(IOService*, IOOptionBits, void*)',
        196: 'void handleClose(IOService*, IOOptionBits)',
        197: 'bool handleIsOpen(const IOService*) const',
        244: 'IOReturn newUserClient(task_t, void*, UInt32, OSDictionary*, IOUserClient**)',
        246: 'const char *stringFromReturn(IOReturn)', 247: 'int errnoFromReturn(IOReturn)',
        250: 'void joinPMtree(IOService*)',
        254: 'IOReturn setAggressiveness(unsigned long, unsigned long)',
        259: 'IOReturn setPowerState(unsigned long, IOService*)',
        260: 'unsigned long maxCapabilityForDomainState(IOPMPowerFlags)',
        261: 'unsigned long initialPowerStateForDomainState(IOPMPowerFlags)',
    }
    declarations = ['public:']
    types = {'mloAddrArray'}
    # Never report a capability we don't provide. These are typed declines
    # in the offline pair only. The vendor names are read from this KC,
    # not copied from a neighbouring OS version.
    handled = {484: 'getCHANNEL', 524: 'getHW_ADDR', 609: 'setWCL_SCAN_ABORT', 614: 'setWCL_SCAN_REQ',
               615: 'setWCL_ASSOCIATE'}
    if skywalk:
        handled.update({603:'setWCL_LEAVE_NETWORK', 612:'setWCL_JOIN_ABORT'})
    declined = ['IOReturn setMacAddress(mloAddrArray&) override { return kIOReturnUnsupported; }']
    require(names([protocol[366]]) == [
        'IO80211InfraInterface::postMessage(unsigned int, void*, unsigned long, bool)'],
        'unreviewed event ABI')
    for i in [*inherited, *range(272,483)]:
        sym = protocol[i]
        require(re.fullmatch(r'__Z[NK][A-Za-z0-9_]+', sym), f'unresolved station slot {i}')
        if i in inherited:
            declarations.append(f'{inherited[i]} override __asm__("{sym}");')
        elif i in getters:
            declarations.append(getters[i])
        elif i == 425:
            require(names([sym]) == ['IO80211SkywalkInterface::init(IOService*, ether_addr*)'],
                    'unexpected Skywalk initializer')
            declarations.append('public: virtual bool initRadio(IOService*, ether_addr*)'
                                f' __asm__("{sym}");')
        elif i == 366:
            declarations.append('public: virtual void postMessage(unsigned int, void*, unsigned long, bool)'
                                f' __asm__("{sym}");')
        else:
            declarations.append(f'private: virtual void link_{i}() __asm__("{sym}");')
    declarations.append('public: virtual IOReturn setMacAddress(mloAddrArray&) = 0;')
    require(all(x == '___cxa_pure_virtual' for x in protocol[483:]), 'unexpected station tail')
    for i in range(484,len(protocol)):
        match = re.fullmatch(r'AppleBCMWLANInfraProtocol::(\w+)\((\w+|unsigned int)\*\)', impl_names[i])
        require(match, f'unreviewed protocol slot {i}')
        name, kind = match.groups()
        if kind not in ('void', 'unsigned int'):
            types.add(kind)
        declarations.append(f'virtual IOReturn {name}({kind}*) = 0;')
        if i in handled:
            require(handled[i] == name, f'unreviewed station operation {i}')
        else:
            declined.append(f'IOReturn {name}({kind}*) override {{ return kIOReturnUnsupported; }}')
    require(len(declined) == (194 if skywalk else 196), 'unreviewed station coverage')
    (out/'station-decline.inc').write_text('\n'.join(declined)+'\n')
    (out/'station-abi.inc').write_text('\n'.join(declarations)+'\n')
    (out/'station-types.inc').write_text(''.join(f'struct {t};\n' for t in sorted(types)))


def catalog(kernel, stock, include, interface=False, header=None):
    metadata = json.loads((kernel/'kernel.json').read_text())
    require(digest(stock) == metadata['stock_sha256'], 'stock KC mismatch')
    parse = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    kc = parse(stock.read_bytes())
    symbols, addresses = {}, {}
    for bundle in ('com.apple.kernel', NET, 'com.apple.iokit.IOSkywalkFamily', WLAN, BCM):
        for name, kind, _, _, value in kc.symbols(kc.macho(bundle)):
            if kind & 14 == 14 and value:
                symbols[value] = name
                addresses[bundle, name] = value

    def bounds(bundle, cls):
        start = addresses[bundle, '__ZTV' + str(len(cls)) + cls] + 16
        end = min(addr for addr in symbols if addr > start)
        require(0 < end - start < 8192 and (end - start) % 8 == 0, 'invalid table extent')
        return start, end

    regions = [bounds(*pair) for pair in ((NET, 'IOEthernetController'), (WLAN, CONTROLLER),
                                          (BCM, 'AppleBCMWLANCore'), (WLAN, INTERFACE),
                                          (WLAN, PROTOCOL), (BCM, PROVIDER))]
    wanted = {pos for a, b in regions for pos in range(a, b, 8)}
    refs = {site: target for site, _, target, *_ in kc.chained_sites() if site in wanted}

    def table(bundle, cls):
        start, end = bounds(bundle, cls)
        targets = {k: v for k, v in refs.items() if start <= k < end}
        slots = []
        for pos in range(start, end, 8):
            if pos not in targets:
                require(not any(x >= pos for x in targets), 'hole in slot table')
                break
            slots.append(symbols.get(targets[pos], '?'))
        return slots

    ethernet = table(NET, 'IOEthernetController')
    wlan = table(WLAN, CONTROLLER)
    vendor = table(BCM, 'AppleBCMWLANCore')
    sta = table(WLAN, INTERFACE)
    protocol = table(WLAN, PROTOCOL)
    implementation = table(BCM, PROVIDER)
    # Match the exact inherited entry points before allowing a disposable
    # controller/station pair to link. This is evidence of compatibility, not
    # of successful registration, a radio address or a working data plane.
    lifecycle = {}
    for cls, table_slots, typed in (
        (CONTROLLER, wlan, {77: 'IO80211Controller::init(OSDictionary*)',
                            190: 'IO80211Controller::start(IOService*)',
                            191: 'IO80211Controller::stop(IOService*)',
                            313: 'IONetworkController::prepare()'}),
        (PROTOCOL, protocol, {21: 'IO80211InfraInterface::init()',
                              22: 'IO80211InfraInterface::free()',
                              190: 'IO80211InfraInterface::start(IOService*)',
                              191: 'IO80211InfraInterface::stop(IOService*)'})):
        expected = {188: 'IOService::registerService(unsigned int)',
                    198: 'IOService::terminate(unsigned int)',
                    212: 'IOService::attach(IOService*)', 213: 'IOService::detach(IOService*)', **typed}
        require(names([table_slots[i] for i in expected]) == list(expected.values()),
                f'{cls}: unreviewed service lifecycle')
        lifecycle[cls] = expected
    required_ops = [i for i, sym in enumerate(protocol) if sym == '___cxa_pure_virtual']
    require(len(implementation) >= len(protocol), 'short reference protocol')
    impl_names = names(implementation)
    service = {i: impl_names[i].split('::', 1)[-1] for i in required_ops
               if any(token in impl_names[i] for token in
                      ('SCAN_REQ(', 'SCAN_ABORT(', 'ASSOCIATE(', 'REASSOC(', 'JOIN_ABORT(', 'LEAVE_NETWORK(', 'DISASSOC('))}
    require((len(sta), len(protocol), len(required_ops)) == (484, 684, 201),
            'unreviewed infrastructure protocol')
    require(service.get(614) == 'setWCL_SCAN_REQ(apple80211ScanRequest*)' and
            service.get(615) == 'setWCL_ASSOCIATE(apple80211AssocCandidates*)',
            'unreviewed scan or association entry')
    if header is not None:
        require(service.get(603) == 'setWCL_LEAVE_NETWORK(apple80211_leave_network*)' and
                service.get(612) == 'setWCL_JOIN_ABORT(apple80211_wcl_abort_join*)',
                'unreviewed local cancellation entry')
    require(len(ethernet) == 400 and len(wlan) == 471 and len(vendor) >= len(wlan), 'unreviewed layout')
    require('?' not in wlan, 'unresolved controller symbol')
    pure = [i for i, method in enumerate(wlan) if method == '___cxa_pure_virtual']
    require(pure == [400,409,414,415,416,417,418,419,420,421,430,438], 'provider contract changed')
    methods = names([vendor[i] if i in pure else method for i, method in enumerate(wlan)])
    required = {i: methods[i].split('::', 1)[1] for i in pure}
    require(all(methods[i].startswith('AppleBCMWLANCore::') for i in pure), 'unexpected provider')
    # Exact mangled references let us test linkage without inventing method
    # prototypes for private functions we do not intend to call.
    returns = {400: 'bool', 409: 'SInt32', 430: 'CCLogStream *', 438: 'CommonFaultReporter *'}
    decls = []
    for i in range(len(ethernet), len(wlan)):
        if i in (447,448):
            expected = {447: 'attachInterface(OSObject*, IOService*)', 448: 'detachInterface(OSObject*, bool)'}[i]
            require(methods[i] == CONTROLLER+'::'+expected, 'unreviewed controller attach ABI')
            ret = 'bool' if i == 447 else 'void'
            decls.append(f'public: virtual {ret} {expected};')
        elif i in pure:
            decls.append(f"public: virtual {returns.get(i, 'IOReturn')} {required[i]} = 0;")
        else:
            require(re.fullmatch(r'__Z[NK][A-Za-z0-9_]+', wlan[i]), 'unexpected symbol')
            decls.append(f'private: virtual void link_{i}() __asm__("{wlan[i]}");')
    include.write_text('\n'.join(decls)+'\n')
    getters, extra, contract = {}, [], None
    if interface:
        project = runpy.run_path(str(Path(__file__).with_name('interface-abi.py')))['project']
        getters, extra, contract = project(kc, stock, addresses, protocol, names, require)
    if header is not None:
        require(interface, 'Skywalk requires the registration contract')
        check = runpy.run_path(str(Path(__file__).with_name('skywalk-abi.py')))['check']
        initializer, contract['factory'] = check(kc, stock, addresses, names, require, header)
        extra.append(initializer)
        contract['queues'] = 'native single-buffer experimental provider'
    station_projection(include.parent,protocol,impl_names,getters,header is not None)
    for method, ret in [('setInterfaceRole','OSString *'), ('setInterfaceId','void *')]:
        owner = 'IO80211SkywalkInterface'
        key = f'__ZN{len(owner)}{owner}{len(method)}{method}Ej'
        require((WLAN,key) in addresses, 'missing station configuration symbol')
        extra.append(f'public: {ret} {method}(unsigned int) __asm__("{key}");')
    (include.parent/'station-extra.inc').write_text('\n'.join(extra)+'\n')
    return dict(**(dict(skywalk=contract) if interface else {}), ethernet=len(ethernet), controller=len(wlan), station=len(sta),
                measured_bytes=dict(controller=296, protocol=304), attach=[447,448,425],
                station_pure=[i for i, m in enumerate(sta) if m == '___cxa_pure_virtual'],
                station_protocol_slots=len(protocol), station_protocol_pure=len(required_ops),
                station_operations=service, lifecycle=lifecycle,
                required=required, inherited_overrides=[i for i,m in enumerate(ethernet) if wlan[i]!=m],
                tail=methods[len(ethernet):])


def sdk(tree, net, work):
    script = tree/'scripts/build-native-kext.py'
    require(digest(script)=='a3c64c0a7a19027c5963ad9a2b1394f3d2e35ebfdee68bd11483086c7e5519f3', 'unexpected upstream builder')
    require(digest(net/'IOEthernetController.h')=='4c3d67c38619abfb1df39d9b85f38152b6536f0c24716ea5862a7c540169e51b', 'need IONetworkingFamily-188')
    # Reuse the upstream compiler command and generated headers, but never
    # write to the upstream checkout or overwrite a working driver.
    (work/'include/IOKit').mkdir(parents=True)
    (work/'include/IOKit/network').symlink_to(net, target_is_directory=True)
    (work/'scripts').mkdir()
    local = work/'scripts'/script.name
    local.write_bytes(script.read_bytes())
    (work/'out/x12377').mkdir(parents=True)
    (work/'out/x12377/build').symlink_to(tree/'out/x12377/build', target_is_directory=True)
    source = Path(__file__).resolve().parent/'controller-probe.cpp'
    abi = source.parents[3]/'source/xnulinux/xnu-patches/include'
    (work/'include/linux64').symlink_to(abi, target_is_directory=True)
    return local


def route_source(folder, kernel, work):
    # Copy only the pinned translation unit. Never patch the repository or kit.
    driver = folder.parents[2]/'source/xnulinux/kexts/XnuEthernet'
    src = driver/'XnuEthernet.cpp'
    require(digest(src) == '2b63377b2c8c7590d69f81949b34aaea80deb1c3955ef010f2fce4901820d788',
            'unreviewed Ethernet transport source')
    require(json.loads((driver/'XnuEthernet.json').read_text()) ==
            json.loads((kernel/'drivers/XnuEthernet.json').read_text()), 'unpaired Ethernet recipe')
    patch = folder/'net-handoff.patch'
    target = work/'XnuEthernet.cpp'
    target.write_bytes(src.read_bytes())
    subprocess.run(['patch','--batch','--forward','--fuzz=0','--no-backup-if-mismatch',
                    target,'-i',patch],cwd=work,check=True,stdout=sys.stderr)
    return target, dict(original=digest(src), patch=digest(patch), patched=digest(target))


def compile_probe(kernel, stock, tree, net, work, interface=False, handoff=False, skywalk=False):
    handoff = handoff or skywalk
    interface = interface or handoff
    local = sdk(tree, net, work)
    header = tree/'out/k27/xnu/bsd/skywalk/packet/os_packet.h' if skywalk else None
    info = catalog(kernel, stock, work/'include/family-tail.inc', interface, header)
    source = Path(__file__).resolve().parent/'controller-probe.cpp'
    additional = []
    if handoff:
        target, info['transport'] = route_source(source.parent, kernel, work)
        additional = [target, '-I', source.parent, '-D', 'YUDI_WIFI_HANDOFF=1']
        if skywalk:
            additional.extend(['-D', 'YUDI_WIFI_SKYWALK=1'])
    subprocess.run([sys.executable, '-B', local, 'YudiWifiAbi', source, source.parent/'scan-guest.cpp',
                    source.parent/'scan-client.c', source.parent/'station-probe.cpp', *additional,
                    '-I', work/'include',
                    *(['-D', 'YUDI_WIFI_INTERFACE=1'] if interface else []), '--obj', 'k27-obj'], cwd=work, check=True, stdout=sys.stderr)
    objects = work/'out/x12377/native-kexts/YudiWifiAbi/objects.json'
    # Use the existing network driver for linking. Only --interface adds
    # a matching entry. Neither transient collection is exported.
    spec = json.loads((kernel/'drivers/XnuEthernet.json').read_text())
    orig = json.loads((kernel/spec['objects']).read_text())
    if handoff:
        generated = [Path(n) for n in json.loads(objects.read_text())]
        require(len(orig) == 1 and [Path(o).name for o in orig] == ['XnuEthernet.o'] and
                sum(o.name == 'XnuEthernet.o' for o in generated) == 1, 'wrong Ethernet object count')
        owners = {}
        for obj in generated:
            undefined = subprocess.check_output(['llvm-nm-21', '-u', obj], text=True).splitlines()
            for name in ('_linux64_net_send', '_linux64_net_recv'):
                if any(line.split()[-1:] == [name] for line in undefined):
                    owners.setdefault(name, []).append(obj.name)
        require(owners == {n:['XnuEthernet.o'] for n in ('_linux64_net_recv','_linux64_net_send')},
                'a second transport owner would race en0')
        if skywalk:
            station = next(o for o in generated if o.name == 'station-probe.o')
            refs = names([n.split()[-1] for n in subprocess.check_output(
                ['llvm-nm-21', '-u', station], text=True).splitlines() if '__ZN' in n])
            need = ['IOSkywalkPacketBufferPool::'+k for k in ('withName','allocatePacket','deallocatePacket')]
            need += ['IOSkywalk'+k+'Queue::withPool' for k in ('TxSubmission','TxCompletion','RxCompletion')]
            need += ['IOSkywalk'+k+'CompletionQueue::enqueuePackets' for k in ('Tx','Rx')]
            need += ['IOSkywalkEthernetInterface::initRegistrationInfo']
            require(all(any(s.startswith(k+'(') for s in refs) for k in need), 'missing Skywalk provider import')
            info['skywalk']['provider_imports'] = need
        info['transport']['imports'] = owners
        orig = []
    (work/'objects.json').write_text(json.dumps(orig+json.loads(objects.read_text())))
    spec['objects'] = str(work/'objects.json')
    spec['libraries'][WLAN] = '1.0.0'
    if interface:
        # Disposable only. Keep en0 and all existing personalities. This
        # experiment matches the already published IOResources service,
        # never claims to be an Ethernet replacement or a system driver.
        spec['libraries']['com.apple.iokit.IOSkywalkFamily'] = '1.0.0'
        spec['personalities']['YudiWifiAbi'] = dict(CFBundleIdentifier=spec['bundle'],
            IOClass='YudiWifiAbi', IOProviderClass='IOResources',
            IOResourceMatch='YudiXnu0Gate' if handoff else 'XnuEthernet',
            IOMatchCategory='YudiWifiAbi')
        info['matching'] = spec['personalities']['YudiWifiAbi']
    # Expose even the existing Ethernet padding exception in the report.
    require(spec['vtable'].pop('ignore_slots', []) == [16], 'unexpected Ethernet ABI')
    spec['vtable'] = [spec['vtable'], dict(base_kext=WLAN, base=CONTROLLER, slots=info['controller'],
                                          **{'class': 'YudiWifiAbi'})]
    spec['vtable'].append(dict(base_kext=WLAN,base=PROTOCOL,slots=info['station_protocol_slots'],
                               **{'class':'YudiStationProbe'}))
    desc = work/'probe.json'
    desc.write_text(json.dumps(spec))
    meta = json.loads((kernel/'kernel.json').read_text())
    drivers = [str(desc) if name=='XnuEthernet' else 'drivers/'+name+'.json' for name in meta['drivers']]
    output = work/'test.kc'
    link = subprocess.run([sys.executable,'-B','scripts/kc-build.py',stock,'kernel-k27.macho',output,
                           '--keep',*meta['keep'],WLAN,'--native',*drivers], cwd=kernel,
                          text=True,capture_output=True)
    report = [l for l in link.stdout.splitlines() if 'vtable' in l or 'problem slots' in l]
    print('\n'.join(report), link.stderr, file=sys.stderr)
    require(link.returncode == 0, 'controller did not link')
    # Compare the one documented XnuEthernet SDK discrepancy by exact
    # symbol and address on both classes. This is not a runtime ABI pass.
    if interface:
        import plistlib
        data = output.read_bytes()
        kc = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache'](data)
        sect = next(s['sections'][0] for s in kc.segments if s['name'] == '__PRELINK_INFO')
        first = kc.file_offset(sect['va'], sect['size'])
        entries = plistlib.loads(data[first:first+sect['size']].split(bytes(1), 1)[0])['_PrelinkInfoDictionary']
        actual = [e.get('IOKitPersonalities') for e in entries if e.get('CFBundleIdentifier') == spec['bundle']]
        require(actual == [spec['personalities']] and 'XnuEthernet' in actual[0],
                'original Ethernet or experimental personality missing')
        info['prelink_personalities'] = sorted(actual[0])
        info['prelink_count'] = len(entries)
        del kc, data
    nm = subprocess.check_output(['llvm-nm-21',kernel/'kernel-k27.macho'],text=True)
    symbols = {r[2]:int(r[0],16) for line in nm.splitlines() if len(r:=line.split()) == 3 and
               r[2] in ('__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev',
                        '__ZN15OSMetaClassBase8DispatchE5IORPC')}
    ours = symbols['__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev']
    stock_slot = symbols['__ZN15OSMetaClassBase8DispatchE5IORPC']
    padding = (f"  vtable slot 16: driver {ours:#x} is neither the base class's "
               f"{stock_slot:#x} nor one of its own functions")
    for cls, base in (('XnuEthernet','IOEthernetController'),('YudiWifiAbi',CONTROLLER),
                      ('YudiStationProbe',PROTOCOL)):
        line = f'vtable check {cls} vs {base}: 1 problem slots'
        require(line in report and report.index(line) > 0 and
                report[report.index(line)-1] == padding, f'{cls}: unexpected padding or mismatch')
    require(report.count(padding) == 3, 'unexpected additional mismatch')
    info['shared_sdk_difference'] = '16: _RESERVEDOSMetaClassBase3 vs Dispatch (also on XnuEthernet)'
    subprocess.run([sys.executable,'-B','scripts/verify-hosted-kc.py',output,'--fki-extents','--fki-loans'],
                   cwd=kernel, check=True, stdout=sys.stderr)
    stage = ('offline IOResources match, no queue owner, no traffic' if interface else
             'offline arm64e start and termination, no personality or automatic caller')
    if skywalk:
        stage = 'offline matched station, WCL-controlled receive workloop, no runtime test'
    return dict(**info, stage=stage,
                station_handlers=(7 if skywalk else 5), station_unimplemented=(194 if skywalk else 196),
                objects={Path(o).name: digest(Path(o)) for o in json.loads(objects.read_text())})


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel','stock','tree','net'):
        p.add_argument(name, type=Path)
    p.add_argument('--interface', action='store_true',
                   help='check disposable Skywalk personality and data interface (not for boot)')
    p.add_argument('--handoff', action='store_true',
                   help='include --interface and the temporary XnuEthernet handoff patch (not for boot)')
    p.add_argument('--skywalk', action='store_true',
                   help='include --handoff and 26B123 native pool and queues (not for boot)')
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as d:
        result = compile_probe(*(path.resolve() for path in (a.kernel,a.stock,a.tree,a.net)),Path(d),a.interface,a.handoff,a.skywalk)
    print(json.dumps(result,indent=2))
