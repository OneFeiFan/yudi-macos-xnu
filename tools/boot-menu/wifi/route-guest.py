#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build or verify only the pinned, offline REC keyboard + pen + routing experiment."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import runpy
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PREFIX = 'org.xnulinux.driver.'
WLAN = 'com.apple.iokit.IO80211Family'
NET = 'com.apple.iokit.IONetworkingFamily'
SKY = 'com.apple.iokit.IOSkywalkFamily'
HID = 'com.apple.iokit.IOHIDFamily'
DRIVERS = 'XnuCPU XnuCpuMetal XnuDisk XnuDisplay XnuDrm XnuEAN XnuEthernet XnuInput'.split()
KIT = '72865adfc2a9c191ab213b13c775e69d2c18d648d614b8658a74c658cbfb554a'
PEN = '0711f91647564dcd13e1398c18a180f2c344993232d92393b3f5fd6843373f82'
STAGE = 'REC pen + keyboard + WIFI-10 route offline'
DEFAULT = 'wifi11'
RESUME = 'wifi15'
STAGES = {DEFAULT: STAGE, RESUME: 'REC pen + keyboard + WIFI-15 resume route offline'}
WIRED = 'XnuEthernet'
PEN_OBJECT = '6f69db11fd583d46a3bba9f92160f86fd6f615857d63f7ec6b44eac843de794a'


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    require(path.is_file() and not path.is_symlink(), 'missing or linked '+path.name)
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True)+'\n').encode()


def kernel_info(kernel):
    manifest = kernel/'SHA256SUMS'
    require(sha(manifest) == KIT, 'unexpected kernel recipe manifest')
    for line in manifest.read_text().splitlines():
        digest, item = line.split('  ')
        file = kernel/item
        require(file.resolve() == file and sha(file) == digest, 'changed kernel input '+item)
    meta = read(kernel/'kernel.json')
    require(meta['drivers'] == DRIVERS and meta['memory_profile'] == 'fki-loans-v1',
            'unexpected KC or memory profile')
    return meta


def pen_info(pen, meta):
    driver = ROOT/'source/xnulinux/kexts/XnuInput'
    names = ('XnuInput.cpp','XnuInput.json','YudiPenHID.h','YudiKeyboardHID.h','YudiPenWire.h')
    evidence = read(pen/'evidence.json')
    record = dict(inputs={str((driver/n).relative_to(ROOT)): sha(driver/n) for n in names},
                  pen_object=PEN_OBJECT, flags=['YUDI_REC_PEN=1'])
    require(evidence['kit_manifest'] == KIT and evidence['baseline'] == meta['result_sha256']
            and evidence['stock'] == meta['stock_sha256'] and evidence['pen_descriptor'] is True
            and evidence['pen_object'] == sha(pen/'XnuInput.o') == PEN_OBJECT
            and evidence['input_build'] == record and evidence['kc'] == PEN == sha(pen/'kc.bin'),
            'unpaired keyboard + pen build')
    return dict(pen_kc=PEN, pen_object=PEN_OBJECT, input_build=record)


def _lock(variant):
    # The installer chooses the policy. A payload must not select its own version.
    require(variant in STAGES, 'unknown routing variant')
    base = read(HERE/'route-guest.lock.json')
    require(base.get('schema') == 1, 'unexpected routing lock schema')
    if variant == DEFAULT:
        return base
    entry = base.get(variant)
    require(isinstance(entry, dict) and entry.get('schema') == 1
            and entry.get('variant') == variant and entry.get('stage') == STAGES[variant]
            and entry.get('receipt_sha256') != base['receipt_sha256']
            and entry.get('kc_sha256') != base['kc_sha256'], 'missing or mixed routing lock')
    return entry


def _identity(variant, inputs, lock):
    if variant == RESUME:
        require(hashlib.sha256(encoded(inputs)).hexdigest() == lock['sources_sha256'],
                'unreviewed resume sources')


def _compile(kernel, stock, tree, net, pen, work, variant=DEFAULT, *, power_object=None, desktop=False):
    meta = kernel_info(kernel)
    require(sha(stock) == meta['stock_sha256'], 'unexpected stock KC')
    pen_info(pen, meta)
    if desktop:
        require(variant == RESUME and power_object is not None, 'desktop pairing requires power and WIFI-15')
    stage = work/'tree'
    if variant == RESUME:
        # The WIFI-13 projection already includes route-guest.patch.
        recipe = 'desktop/stage.py' if desktop else 'resume/stage.py'
        wifi = runpy.run_path(str(HERE/recipe))['stage'](stage)
    else:
        require(variant == DEFAULT, 'unknown routing variant')
        wifi = runpy.run_path(str(HERE/'route-stage.py'))['stage'](stage)
        require(sha(wifi/'controller-abi.py') ==
                'be8518cd1552dbcbc37477639f2b7e89c100bae69ee9112510663066ec6783f8',
                'unexpected WIFI-10 compiler')
        subprocess.run(['patch','-p1','--batch','--forward','--fuzz=0','--no-backup-if-mismatch',
                        '-i',HERE/'route-guest.patch'],cwd=stage,check=True,stdout=sys.stderr)
    probe = runpy.run_path(str(wifi/'controller-abi.py'))
    obj = work/'XnuInput.o'
    # Only the separate joint power builder supplies this reviewed projection.
    expected = PEN_OBJECT
    if power_object is not None:
        require(variant == RESUME, 'power requires the resume route')
        expected = '6896877e82075067655001dc483406f9693e23b0d3c15c986bfeb6ebfcf659df'
    obj.write_bytes((power_object if power_object is not None else pen/'XnuInput.o').read_bytes())
    require(sha(obj)==expected, 'changed input during staging')
    spec = read(kernel/'drivers/XnuInput.json')
    require(spec == read(ROOT/'source/xnulinux/kexts/XnuInput/XnuInput.json') and
            spec['vtable'].pop('ignore_slots',[]) == [16], 'unexpected pen recipe')
    # Restore slot 16 to the checked range just like the Ethernet recipe.
    spec['objects'] = str(work/'pen-objects.json')
    (work/'pen-objects.json').write_bytes(encoded([str(obj)]))
    (work/'pen.json').write_bytes(encoded(spec))
    report = probe['compile_probe'](kernel,stock,tree,net,work,skywalk=True)
    require(sha(obj)==expected, 'changed input during linking')
    return report


def slot_check(kc):
    # The custom kexts have no exported symbols. Read the two named parent
    # slots and the corresponding pair of linked targets in native __const.
    dispatch = '__ZN9IOService8DispatchE5IORPC'
    hid = '__ZN11IOHIDDevice8DispatchE5IORPC'
    unsupported = '__ZN15OSMetaClassBase8DispatchE5IORPC'
    reserved = '__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev'
    bases = {'IOService': 'com.apple.kernel', 'IOEthernetController': NET,
             'IO80211Controller': WLAN, 'IO80211InfraProtocol': WLAN, 'IOHIDDevice': HID}
    wanted = {}
    targets = {}
    for bundle in set(bases.values()):
        classes = {'__ZTV'+str(len(c))+c:c for c in bases if bases[c]==bundle}
        for sym,typ,_,_,v in kc.symbols(kc.macho(bundle)):
            if typ & 14 != 14 or not v:
                continue
            if sym in classes:
                for i in (12,16):
                    wanted[v+16+8*i] = (classes[sym],i)
            if sym in {dispatch,hid,unsupported,reserved}:
                targets[v] = sym
    private = {}
    for driver in (WIRED,'XnuInput'):
        sec = next(s for seg in kc.macho(PREFIX+driver)['segments'] if seg['name']=='__DATA_CONST'
                   for s in seg['sections'] if s['name']=='__const')
        private[driver] = range(sec['va'],sec['va']+sec['size'])
    found, native = {}, {}
    for site,_,ptr,auth,div,addr,key in kc.chained_sites():
        if ptr not in targets:
            continue
        record = (targets[ptr],auth,div,addr,key)
        if site in wanted:
            found[wanted[site]] = record
        if any(site in r for r in private.values()):
            native[site] = record
    for cls in bases:
        require(found.get((cls,12)) == (hid if cls=='IOHIDDevice' else dispatch,True,37385,True,0)
                and found.get((cls,16)) == (reserved if cls=='IOService' else unsupported,True,36578,True,0),
                'unreviewed slot 12/16 on '+cls)
    for name, base, count in ((WIRED,'IOService',3),('XnuInput','IOHIDDevice',1)):
        sites = [a for a,entry in native.items() if a in private[name] and entry == found[base,12]]
        require(len(sites)==count and all(native.get(a+4*8)==found['IOService',16] for a in sites),
                'dispatch or padding changed in '+name)
    return dict(dispatch=12, reserved=16, native_network_tables=3, input_hid_tables=1,
                mismatch='slot 16: SDK reserved, family unsupported Dispatch', runtime_checked=False)


def inspect(kernel, guest, pen, parser):
    data = (guest/'kc.bin').read_bytes()
    kc = parser(data)
    old = parser((pen/'kc.bin').read_bytes())
    require(len(kc.entries)==83 and set(kc.entries)==set(old.entries)|{WLAN,'com.apple.driver.corecapture'}
            and SKY in kc.entries and 'com.apple.driver.AppleBCMWLANCore' not in kc.entries,
            'unexpected route fileset')
    def segments(image, name):
        return {s['name']:image.data[s['fileoff']:s['fileoff']+s['filesize']]
                for s in image.macho(PREFIX+name)['segments'] if s['name']!='__LINKEDIT'}
    for name in DRIVERS[:-2]:
        require(segments(kc,name)==segments(old,name),'unrelated change to '+name)
    def constants(image):
        return {s['name']:image.data[s['fileoff']:s['fileoff']+s['size']]
                for seg in image.macho(PREFIX+'XnuInput')['segments'] if seg['name']=='__TEXT'
                for s in seg['sections']}
    text = constants(kc)
    require(text==constants(old) and b'xnulinux Pen\0' in text['__cstring']
            and b'xnulinux Keyboard\0' in text['__cstring']
            and bytes.fromhex('050d0902a1010920a10009420944095a0932') in text['__const'],
            'input descriptors changed')
    net = segments(kc,WIRED)['__TEXT']
    require(all(n in net for n in (b'YudiXnu0Gate\0',b'YudiWifiAbi\0',b'YudiStationProbe\0',
                                   b'yudi.tx\0',b'yudi.rx\0',b'YudiWifi: registration pending'))
            and b'YUDI_WLAN_SCAN' not in net, 'wrong network path')
    section = next(s['sections'][0] for s in kc.segments if s['name']=='__PRELINK_INFO')
    pos = kc.file_offset(section['va'],section['size'])
    prelink = plistlib.loads(data[pos:pos+section['size']].split(b'\0',1)[0])['_PrelinkInfoDictionary']
    personalities = [e.get('IOKitPersonalities') for e in prelink
                     if e.get('CFBundleIdentifier')==PREFIX+WIRED]
    expected = read(kernel/'drivers/XnuEthernet.json')['personalities']
    expected['YudiWifiAbi'] = dict(CFBundleIdentifier=PREFIX+WIRED, IOClass='YudiWifiAbi',
                                   IOProviderClass='IOResources', IOResourceMatch='YudiXnu0Gate',
                                   IOMatchCategory='YudiWifiAbi')
    require(personalities==[expected] and len(prelink)==97, 'unpaired route personalities')
    return slot_check(kc)


def _sources(variant=DEFAULT):
    # Only build() needs the development tree. A portable installer reads
    # the locked receipt, five input sources, the wired kit and the pen set.
    files = ('attach-port.inc attach-stage.py attach.patch controller-abi.py controller-family.h '
             'controller-probe.cpp interface-abi.py leave-guest.inc leave-slot.h leave-stage.py leave.patch '
             'net-handoff.h net-handoff.inc net-handoff.patch route-carrier.patch route-stage.py route.patch '
             'route-guest.patch scan-abi.h scan-client.c scan-client.h scan-guest.cpp scan-host.h scan-run.inc '
             'skywalk-abi.py skywalk-family.h skywalk-port.inc skywalk-workloop.inc station-handoff.inc '
             'station-probe.cpp wcl-scan.h wifi-interface.h wifi-interface.inc wifi-lifecycle.h').split()
    require(variant in STAGES, 'unknown routing variant')
    if variant == RESUME:
        files.extend('resume/'+f for f in ('stage.py', 'resume-match.h', 'resume-match.inc',
                                           'resume-match.patch', 'resume-ethernet.patch'))
    paths = [HERE/name for name in files]
    src = ROOT/'source/xnulinux'
    paths.extend(src/'kexts/XnuEthernet'/name for name in ('XnuEthernet.cpp','XnuEthernet.json'))
    paths.extend(src/'xnu-patches/include'/name for name in ('linux64.h','linux64_abi.h'))
    return {str(p.relative_to(ROOT)):sha(p) for p in paths}


def _receipt(kernel, pen, folder, report, inputs, variant=DEFAULT):
    meta = kernel_info(kernel)
    pair = pen_info(pen,meta)
    require(inputs == _sources(variant), 'guest sources changed during link')
    require(report['transport']['imports']=={n:['XnuEthernet.o'] for n in ('_linux64_net_recv','_linux64_net_send')}
            and report['prelink_personalities']==['XnuEthernet','YudiWifiAbi'], 'not an exclusive borrower')
    if variant == RESUME:
        require(report['transport'].get('resume') ==
                inputs['tools/boot-menu/wifi/resume/resume-ethernet.patch'],
                'missing Ethernet resume layer')
    else:
        require('resume' not in report['transport'], 'unexpected Ethernet resume layer')
    return dict(schema=1, stage=STAGES[variant], installed=False, kit_manifest=KIT,
                baseline=meta['result_sha256'], stock=meta['stock_sha256'], memory=meta['memory_profile'],
                kc=sha(folder/'kc.bin'), entries=83, drivers=DRIVERS,
                abi=sha(HERE/'scan-abi.h'), objects=report['objects'], inputs=inputs,
                pen_object=PEN_OBJECT, pair=pair, transport=report['transport'],
                unchanged_from_pen=DRIVERS[:-2], vtable_report=report['vtable_report'],
                prelink_count=report['prelink_count'])


def verify(kernel, guest, pen, variant=DEFAULT):
    """Read-only. No SDK, scratch tree, project checkout or developer tools required."""
    kernel,guest,pen = (Path(p).absolute() for p in (kernel,guest,pen))
    require(all(p.resolve()==p and p.is_dir() for p in (kernel,guest,pen)), 'noncanonical input folder')
    require({p.name for p in guest.iterdir()}=={'route.json','kc.bin'}, 'unexpected guest payload')
    lock = _lock(variant)
    require(lock['schema']==1 and sha(guest/'route.json') == lock['receipt_sha256']
            and sha(guest/'kc.bin') == lock['kc_sha256'], 'unreviewed routing payload')
    result = read(guest/'route.json')
    _identity(variant, result['inputs'], lock)
    require(('resume' in result['transport']) == (variant == RESUME),
            'guest does not match selected transport')
    meta = kernel_info(kernel)
    pair = pen_info(pen, meta)
    require(result['stage']==STAGES[variant] and result['schema']==1 and result['installed'] is False
            and result['kit_manifest']==KIT and result['stock']==meta['stock_sha256']
            and result['baseline']==meta['result_sha256'] and result['memory']==meta['memory_profile']
            and result['kc']==lock['kc_sha256'] and result['entries']==83 and result['drivers']==DRIVERS
            and result['pair']==pair and result['pen_object']==PEN_OBJECT,
            'incompatible route/pen/kit')
    # Isolate the pinned verifier and its fileset parser from callers'
    # sys.path/module caches. Do not write a pycache in the installer.
    check = subprocess.run([sys.executable,'-B',kernel/'scripts/verify-hosted-kc.py',guest/'kc.bin',
                            '--fki-extents','--fki-loans'],cwd=kernel,check=True,capture_output=True,text=True)
    hosted = json.loads(check.stdout)
    require(hosted['kc_sha256']==result['kc'] and hosted['architecture']=='arm64e'
            and hosted['driver_entries']==[PREFIX+n for n in DRIVERS]
            and hosted['vendor_corecrypto_text_measurement'] is True, 'hosted KC verification failed')
    parser = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    require(inspect(kernel,guest,pen,parser)==result['slot_checks'], 'changed slot checks')
    require(sha(guest/'kc.bin')==result['kc'] and sha(guest/'route.json')==lock['receipt_sha256'],
            'guest changed during verification')
    return result


def build(kernel,stock,tree,net,pen,guest,variant=DEFAULT):
    require(guest.is_relative_to(ROOT/'out') and not guest.exists(), 'choose a fresh out/ directory')
    inputs = _sources(variant)
    _identity(variant, inputs, _lock(variant))
    (ROOT/'out').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'out',prefix='rec-wifi-guest-') as d:
        work=Path(d)
        report=_compile(kernel,stock,tree,net,pen,work,variant)
        dest=work/'guest'
        dest.mkdir(mode=0o700)
        (work/'test.kc').rename(dest/'kc.bin')
        (dest/'kc.bin').chmod(0o600)
        result=_receipt(kernel,pen,dest,report,inputs,variant)
        parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
        result['slot_checks']=inspect(kernel,dest,pen,parser)
        (dest/'route.json').write_bytes(encoded(result))
        verified=verify(kernel,dest,pen,variant)
        guest.parent.mkdir(parents=True,exist_ok=True)
        dest.rename(guest)
        return verified


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    for action,args in [('verify','kernel guest pen'),('build','kernel stock tree net pen guest')]:
        command=sub.add_parser(action)
        command.add_argument('--variant',choices=tuple(STAGES),default=DEFAULT,
                             help='explicit policy, defaults to wifi11')
        for arg in args.split():
            command.add_argument(arg,type=Path)
    opts=vars(parser.parse_args())
    action=opts.pop('action')
    func=build if action=='build' else verify
    variant=opts.pop('variant')
    receipt=func(variant=variant,**{k:v.resolve() if action=='build' else v for k,v in opts.items()})
    print('WIFI-'+variant[4:], 'offline', receipt['kc'], 'input', receipt['pen_object'])
