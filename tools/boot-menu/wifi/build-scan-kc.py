#!/usr/bin/env python3
"""Build a local one-shot scan KC without any projected Apple class or dummy interface."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
abi = runpy.run_path(str(HERE / 'controller-abi.py'))
digest, require = abi['digest'], abi['require']


def input_sources():
    src = ROOT/'source/xnulinux/kexts/XnuInput'
    files = ('XnuInput.cpp', 'XnuInput.json', 'YudiPenHID.h', 'YudiKeyboardHID.h', 'YudiPenWire.h')
    return {str((src/n).relative_to(ROOT)): digest(src/n) for n in files}


def input_receipt(obj):
    return dict(inputs=input_sources(), pen_object=digest(obj), flags=['YUDI_REC_PEN=1'])


def compile_input(tree, net, work):
    """Build the REC input object and record the exact source set at compile time."""
    before = input_sources()
    work.mkdir()
    local = abi['sdk'](tree, net, work)
    # Same subsets as vm-xnu-rebuild.sh. Use the prepared XNU private headers.
    sdk = tree/'toolchains/sdks/MacOSX26.1.sdk'
    headers = sdk/'System/Library/Frameworks/Kernel.framework/Headers'
    inc = work/'include'
    for name in ('hid', 'hidsystem', 'hidevent', 'graphics', 'storage'):
        (inc/'IOKit'/name).symlink_to(headers/'IOKit'/name)
    (inc/'HIDDriverKit').symlink_to(headers/'HIDDriverKit')
    (inc/'TargetConditionals.h').symlink_to(sdk/'usr/include/TargetConditionals.h')
    drivers = ROOT/'source/xnulinux/kexts'
    subprocess.run([sys.executable, '-B', local, 'XnuInput', drivers/'XnuInput/XnuInput.cpp',
                    '-I', inc, '-I', drivers/'include', '-D', 'YUDI_REC_PEN=1',
                    '--obj', 'k27-obj'], cwd=work, check=True)
    obj = work/'out/x12377/native-kexts/XnuInput/XnuInput.o'
    receipt = input_receipt(obj)
    require(before == receipt['inputs'], 'input sources changed during build')
    obj.with_suffix('.build.json').write_text(json.dumps(receipt, indent=2)+'\n')
    return obj


def paired_input(kernel, metadata, work, pen, scan, objects, hashes):
    """Use only the input object from a checked standalone pen link."""
    evidence = json.loads((pen/'evidence.json').read_text())
    probe = json.loads((scan/'probe.json').read_text())
    require(evidence.get('baseline') == probe.get('baseline') == metadata['result_sha256']
            and evidence.get('stock') == metadata['stock_sha256']
            and evidence.get('kit_manifest') == digest(kernel/'SHA256SUMS')
            and evidence.get('pen_descriptor') is True
            and evidence.get('kc') == digest(pen/'kc.bin'), 'unmatched pen evidence')
    require(probe.get('stage') == 'REC scan only' and probe.get('inputs') == hashes
            and probe.get('objects') == objects and probe.get('kc') == digest(scan/'kc.bin'),
            'standalone radio build does not match')
    # A descriptor alone also exists in the older, pre-keyboard-recovery build.
    source = pen/'XnuInput.o'
    require(source.is_file() and not source.is_symlink(), 'missing staged XnuInput object')
    receipt = input_receipt(source)
    require(evidence.get('input_build') == receipt, 'stale XnuInput source or object')
    target = work/'XnuInput.o'
    target.write_bytes(source.read_bytes())
    require(digest(target) == evidence.get('pen_object') and b'xnulinux Pen\0' in target.read_bytes(),
            'changed or ordinary XnuInput')
    spec = json.loads((kernel/'drivers/XnuInput.json').read_text())
    require(spec == json.loads((ROOT/'source/xnulinux/kexts/XnuInput/XnuInput.json').read_text()),
            'mismatched XnuInput recipe')
    (work/'pen-objects.json').write_text(json.dumps([str(target)]))
    spec['objects'] = str(work/'pen-objects.json')
    (work/'pen.json').write_text(json.dumps(spec))
    return dict(pen_kc=evidence['kc'], scan_kc=probe['kc'], pen_object=digest(target), input_build=receipt)


def verify_pair(parser, data, scan, pair, metadata):
    original = (scan/'kc.bin').read_bytes()
    before, after = parser(original), parser(data)
    require(list(before.entries) == list(after.entries) and len(after.entries) == 83,
            'unexpected combined fileset')
    unchanged = []
    for name in metadata['drivers']:
        key = 'org.xnulinux.driver.' + name
        def parts(image):
            return {s['name']:image.data[s['fileoff']:s['fileoff']+s['filesize']]
                    for s in image.macho(key)['segments'] if s['name'] != '__LINKEDIT'}
        a, b = parts(before), parts(after)
        if name == 'XnuInput':
            require(a['__TEXT_EXEC'] != b['__TEXT_EXEC'] and b'xnulinux Pen\0' in b['__TEXT']
                    and bytes.fromhex('050d0902a1010920a10009420944095a0932') in b['__TEXT'],
                    'missing pen report descriptor')
        else:
            require(a == b, 'unexpected change to ' + name)
            unchanged.append(name)
    require(len(unchanged) == 7 and 'XnuEthernet' in unchanged
            and digest(scan/'kc.bin') == pair['scan_kc'], 'unconfirmed radio or baseline')
    pair['unchanged_from_scan'] = unchanged


def build(kernel, stock, tree, net, work, destination, compare=None):
    metadata = json.loads((kernel / 'kernel.json').read_text())
    require(metadata['memory_profile'] == 'fki-loans-v1', 'incorrect memory profile')
    require(digest(stock) == metadata['stock_sha256'], 'incorrect stock KC')
    driver = ROOT / 'source/xnulinux/kexts/XnuEthernet'
    require(json.loads((driver/'XnuEthernet.json').read_text()) ==
            json.loads((kernel/'drivers/XnuEthernet.json').read_text()), 'unmatched network recipe')
    local = abi['sdk'](tree, net, work)
    sources = [driver/'XnuEthernet.cpp', HERE/'scan-client.c', HERE/'scan-guest.cpp', HERE/'scan-once.cpp']
    inputs = sources + [HERE/n for n in ('scan-abi.h', 'scan-client.h', 'wcl-scan.h')]
    inputs += [driver/'XnuEthernet.json', ROOT/'source/xnulinux/xnu-patches/include/linux64.h',
               ROOT/'source/xnulinux/xnu-patches/include/linux64_abi.h']
    hashes = {str(p.relative_to(ROOT)):digest(p) for p in inputs}
    subprocess.run([sys.executable, '-B', local, 'XnuEthernet', *sources, '-I', work/'include',
                    '-D', 'YUDI_REC_WIFI_ONCE=1', '--obj', 'k27-obj'], cwd=work, check=True, stdout=sys.stderr)
    objects = work/'out/x12377/native-kexts/XnuEthernet/objects.json'
    paths = [Path(p) for p in json.loads(objects.read_text())]
    require([p.stem for p in paths] == [p.stem for p in sources], 'unexpected guest objects')
    spec = json.loads((driver/'XnuEthernet.json').read_text())
    spec['objects'] = str(objects)
    spec['libraries'][abi['WLAN']] = '1.0.0'
    desc = work/'ethernet.json'
    desc.write_text(json.dumps(spec))
    drivers = [str(desc) if n == 'XnuEthernet' else 'drivers/'+n+'.json' for n in metadata['drivers']]
    objects = {p.name:digest(p) for p in paths}
    if compare:
        pen, scan = compare
        pair = paired_input(kernel, metadata, work, pen, scan, objects, hashes)
        drivers[metadata['drivers'].index('XnuInput')] = str(work/'pen.json')
    tmp = work/'kc.bin'
    for cmd in (['scripts/kc-build.py', stock, 'kernel-k27.macho', tmp, '--keep', *metadata['keep'],
                 abi['WLAN'], '--native', *drivers],
                ['scripts/verify-hosted-kc.py', tmp, '--fki-extents', '--fki-loans']):
        subprocess.run([sys.executable, '-B', *cmd], cwd=kernel, check=True, stdout=sys.stderr)
    parser = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    data = tmp.read_bytes()
    entries = parser(data).entries
    require(abi['WLAN'] in entries and abi['BCM'] not in entries and b'YUDI_WLAN_SCAN' in data
            and b'YUDI_WLAN_RADIO' in data and b'YUDI_WLAN_ADDRESS' in data
            and b'YudiStationProbe' not in data and b'YudiWifiAbi' not in data, 'unexpected KC contents')
    require(all(digest(ROOT/p) == sha for p, sha in hashes.items()), 'guest inputs changed during build')
    if compare:
        verify_pair(parser, data, scan, pair, metadata)
    destination.mkdir(mode=0o700)
    with (destination/'kc.bin').open('xb') as out:
        out.write(data)
    result = dict(stage='REC scan only', baseline=metadata['result_sha256'], kc=digest(tmp),
                  objects=objects, entries=len(entries),
                  abi=digest(HERE/'scan-abi.h'), inputs=hashes)
    if compare:
        # The scan-only installer must not accept an unmatched pen stack.
        result.update(stage='REC pen + scan offline', pair=pair)
    (destination/'probe.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'stock', 'tree', 'net', 'output'):
        p.add_argument(name, type=Path)
    p.add_argument('--compare-pen', nargs=2, type=Path, metavar=('PEN_LINK', 'SCAN_ONLY'),
                   help='Offline only. Link the checked pen driver and compare to a scan-only KC.')
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        build(args.kernel.resolve(), args.stock.resolve(), args.tree.resolve(), args.net.resolve(),
              Path(tmp), args.output.resolve(), args.compare_pen)
