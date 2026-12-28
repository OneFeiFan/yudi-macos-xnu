#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link a private, offline XnuShm experiment next to the existing REC scan + input KC."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import runpy
import struct
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WIFI = ROOT/'tools/boot-menu/wifi'
SCAN = runpy.run_path(str(WIFI/'build-scan-kc.py'))
ABI = SCAN['abi']
digest, require = SCAN['digest'], SCAN['require']
# AFK-surf/xnulinux e1aacf6ce3018139ac3457b0e540056818fd3af1, kexts/XnuShm/XnuShm.json
RECIPE = '2a4362b4362e946614495609fb7a41831527aa9e993108283420c1d525bfbdf0'
BASE = ['XnuCPU', 'XnuCpuMetal', 'XnuDisk', 'XnuDisplay', 'XnuDrm', 'XnuEAN', 'XnuEthernet', 'XnuInput']
PREFIX = 'org.xnulinux.driver.'
SHM = PREFIX+'XnuShm'


def read(path):
    return json.loads(path.read_bytes())


def check_kit(kernel, stock):
    def manifest(path):
        files = {}
        for line in path.read_text().splitlines():
            sha, key = line.split('  ', 1)
            require(key not in files, 'duplicate entry in kit manifest')
            files[key] = sha
        return files
    expected = manifest(kernel.parent/'SHA256SUMS')['./kernel/SHA256SUMS']
    require(digest(kernel/'SHA256SUMS') == expected, 'wrong kernel kit')
    for name, sha in manifest(kernel/'SHA256SUMS').items():
        f = kernel/name
        require(f.resolve().is_relative_to(kernel) and digest(f) == sha, 'changed kit input: '+name)
    meta = read(kernel/'kernel.json')
    require(meta['drivers'] == BASE and meta['memory_profile'] == 'fki-loans-v1', 'wrong memory profile or drivers')
    require(digest(stock) == meta['stock_sha256'], 'stock KC mismatch')
    return meta


def check_baseline(paired, meta):
    probe = read(paired/'probe.json')
    require(probe['stage'] == 'REC pen + scan offline' and probe['entries'] == 83 and
            probe['baseline'] == meta['result_sha256'] and digest(paired/'kc.bin') == probe['kc'],
            'expected a matching REC scan + input KC')
    require(probe['pair']['unchanged_from_scan'] == BASE[:-1] and
            probe['pair']['input_build']['inputs'] == SCAN['input_sources'](), 'stale input driver')
    for name, sha in probe['inputs'].items():
        f = ROOT/name
        require(f.resolve().is_relative_to(ROOT) and digest(f) == sha, 'stale scan input: '+name)
    return probe


def stage(args, work, probe):
    """Rebuild only standalone objects the kit lacks. Pin every one to the recorded pair."""
    local = ABI['sdk'](args.tree, args.net, work)
    driver = ROOT/'source/xnulinux/kexts/XnuEthernet'
    sources = [driver/'XnuEthernet.cpp', WIFI/'scan-client.c', WIFI/'scan-guest.cpp', WIFI/'scan-once.cpp']
    sp.run([sys.executable, '-B', local, 'XnuEthernet', *sources, '-I', work/'include',
            '-D', 'YUDI_REC_WIFI_ONCE=1', '--obj', 'k27-obj'], cwd=work, check=True, stdout=sys.stderr)
    objects = work/'out/x12377/native-kexts/XnuEthernet/objects.json'
    paths = [Path(p) for p in read(objects)]
    require([p.stem for p in paths] == [p.stem for p in sources]
            and {p.name:digest(p) for p in paths} == probe['objects'], 'scan object mismatch')
    spec = read(args.kernel/'drivers/XnuEthernet.json')
    require(spec == read(driver/'XnuEthernet.json'), 'network recipe mismatch')
    spec['objects'] = str(objects)
    spec['libraries'][ABI['WLAN']] = '1.0.0'
    (work/'XnuEthernet.json').write_text(json.dumps(spec))
    pen = args.pen or SCAN['compile_input'](args.tree, args.net, work/'pen')
    require(SCAN['input_receipt'](pen) == probe['pair']['input_build']
            and digest(pen) == probe['pair']['pen_object'], 'input object mismatch')
    for name, obj in [('XnuInput', pen), ('XnuShm', args.object)]:
        spec = read(args.recipe if name == 'XnuShm' else args.kernel/'drivers/XnuInput.json')
        staged = work/(name+'.o')
        staged.write_bytes(obj.read_bytes())
        require(digest(staged) == (args.object_sha if name == 'XnuShm' else probe['pair']['pen_object']),
                'changed object '+name)
        objects = work/(name+'-objects.json')
        objects.write_text(json.dumps([str(staged)]))
        spec['objects'] = str(objects)
        (work/(name+'.json')).write_text(json.dumps(spec))
    return [work/(n+'.json') if n in ('XnuInput', 'XnuEthernet', 'XnuShm')
            else args.kernel/'drivers'/(n+'.json') for n in BASE+['XnuShm']]


def link(args, meta, probe):
    with tempfile.TemporaryDirectory(dir=args.output) as td:
        work = Path(td)
        drivers = stage(args, work, probe)
        temp = work/'kc.bin'
        sp.run([sys.executable, '-B', 'scripts/kc-build.py', args.stock, 'kernel-k27.macho', temp,
                '--keep', *meta['keep'], ABI['WLAN'], '--native', *drivers],
               cwd=args.kernel, stdout=sys.stderr, check=True)
        require(probe == check_baseline(args.paired, meta), 'changed pair while linking')
        # Deliberately never generate an installer's probe.json, including on success.
        with (args.output/'kc.bin').open('xb') as f:
            f.write(temp.read_bytes())


def object_info(kernel, obj):
    cls = runpy.run_path(str(kernel/'scripts/kc_native.py'))['Object']
    image = cls(obj)
    require(struct.unpack_from('<I', image.data, 8)[0] & 0xffffff == 2, 'expected an arm64e object')
    names = {s['name'] for s in image.symbols if (s['type'] & 0xe) == 0}
    required = {'_kauth_cred_get', '_kauth_cred_getuid', '_linux64_hook'}
    require(required <= names and '_linux64_shm_publish' not in names, 'wrong Linux64 or credential binding')
    exports = sp.check_output(['llvm-nm-14', '--defined-only', kernel/'kernel-k27.macho'], text=True)
    require(names <= {line.split()[-1] for line in exports.splitlines() if line.strip()}, 'missing import')
    text, = [s for s in image.sections if s['name'] == '__text']
    offsets = {s['name']:s['value']-text['addr'] for s in image.symbols if s['sect'] == text['index']}
    require('__ZN16XnuShmUserClient12initWithTaskEP4taskPvj' in offsets and
            '__ZN6XnuShm5startEP9IOService' in offsets, 'missing XnuShm user client or service')
    return len(names), offsets


def registrations(kc):
    section, = [s['sections'][0] for s in kc.segments if s['name'] == '__PRELINK_INFO']
    offset = kc.file_offset(section['va'], section['size'])
    xml = kc.data[offset:offset+section['size']].split(b'\0', 1)[0]
    rows = plistlib.loads(xml)['_PrelinkInfoDictionary']
    result = {r['CFBundleIdentifier']:r for r in rows}
    require(len(result) == len(rows), 'duplicate prelink entry')
    return result


def registration(kc, recipe, rows):
    """All six KPI dependencies are codeless; use prelink metadata, not fileset names."""
    row = rows[SHM]
    expected = {'CFBundleName':'XnuShm', 'CFBundleExecutable':'XnuShm', 'CFBundlePackageType':'KEXT',
                'CFBundleVersion':recipe['version'], 'OSBundleRequired':'Root',
                'OSBundleLibraries':recipe['libraries'], 'IOKitPersonalities':recipe['personalities']}
    require(all(row[k] == v for k, v in expected.items()), 'wrong XnuShm registration')
    for name, ver in recipe['libraries'].items():
        # The pinned recipe asks for 18.0.0. All six bundled KPIs have a
        # strictly lower compatible major and a strictly higher current major.
        major = int(ver.split('.')[0])
        require(int(rows[name]['OSBundleCompatibleVersion'].split('.')[0]) < major <
                int(rows[name]['CFBundleVersion'].split('.')[0]), 'KPI versions changed: '+name)
    image = kc.macho(SHM)
    mag, cpu, sub, kind = struct.unpack_from('<4I', kc.data, image['header_at'])
    require((mag, cpu, sub & 0xffffff, kind) == (0xfeedfacf, 0x100000c, 2, 11), 'wrong kext architecture')
    segments = {s['name']:s for s in image['segments'] if s['name'] != '__LINKEDIT'}
    code, text, data = (segments[n] for n in ('__TEXT_EXEC', '__TEXT', '__DATA'))
    mask = (1 << 64)-1
    require(image['header_va'] == text['va'] == row['_PrelinkExecutableLoadAddr'] & mask
            == row['_PrelinkExecutableSourceAddr'] & mask and row['_PrelinkExecutableSize'] == text['size']
            and row['_PrelinkKmodInfo'] & mask == data['va'], 'wrong kmod location')
    at = kc.file_offset(data['va'], 196)
    version, ident, bundle, build = struct.unpack_from('<iI64s64s', kc.data, at+8)
    require((version, ident) == (1, 0xffffffff) and bundle.rstrip(b'\0') == SHM.encode()
            and build.rstrip(b'\0') == recipe['version'].encode() and
            struct.unpack_from('<QQ', kc.data, at+156) == (text['va'], text['size']), 'wrong kmod identity')
    require(code['initprot'] == 5 and code['filesize'] and data['initprot'] == 3, 'wrong segment protection')
    return segments


def chain_advance(old, new, allowed):
    """Only the encoded next-hop field may differ at the tail of the preceding driver."""
    mask = 0xfff << 51
    hop = (new[1] & mask) >> 51
    require(old[0] == new[0] and old[2:] == new[2:] and not old[1] & mask
            and hop and (new[1] & ~mask) == old[1] and new[0]+4*hop in allowed,
            'unexpected relocation or chain edge')
    return 4*hop


def compare(before, after, shm, sites):
    """Require byte identity except for verified chain links into the new driver."""
    previous = [seg for seg in before.macho(PREFIX+'XnuInput')['segments']
                if seg['name'] in ('__DATA', '__DATA_CONST')]
    original = {s[0]:s for s in before.chained_sites()
                if any(seg['va'] <= s[0] < seg['va']+seg['filesize'] for seg in previous)}
    require(set(original) <= set(sites), 'lost an input fixup')
    added = set(sites)-set(original)
    require(all(any(seg['va'] <= va and va+8 <= seg['va']+seg['filesize'] for seg in shm.values())
                for va in added), 'new fixups outside XnuShm')
    hops, digests = [], {}
    for name in BASE:
        def parts(kc):
            return {s['name']:s for s in kc.macho(PREFIX+name)['segments'] if s['name'] != '__LINKEDIT'}
        segs = parts(before)
        require(segs == parts(after), 'driver layout changed: '+name)
        for key, seg in segs.items():
            off, start, length = seg['fileoff'], seg['va'], seg['filesize']
            left = before.data[off:off+length]
            right = after.data[off:off+length]
            if key == '__TEXT_EXEC':
                digests[name] = hashlib.sha256(left).hexdigest()
            if left != right:
                require(name == 'XnuInput' and key in ('__DATA', '__DATA_CONST'), 'changed '+name+key)
                restored = bytearray(right)
                for va, old in original.items():
                    if start <= va and va+8 <= start+length and sites[va] != old:
                        hops.append(dict(segment=key, offset=va-start,
                                         distance=chain_advance(old, sites[va], added)))
                        struct.pack_into('<Q', restored, va-start, old[1])
                require(left == restored, 'changed driver payload: '+name+key)
    require(len(digests) == len(BASE), 'missing previous executable')
    return hops, digests, added


def kmod(shm, sites, offsets, recipe):
    code = shm['__TEXT_EXEC']
    kmod_va = shm['__DATA']['va']
    for offset, label in ((180, 'start'), (188, 'stop')):
        target = code['va']+offsets[recipe[label]]
        require(code['va'] <= target < code['va']+code['filesize'] and
                sites[kmod_va+offset][2:] == (target, True, 0xe4fe, False, 0), 'wrong kmod '+label)
    init, = [s for s in shm['__DATA_CONST']['sections'] if s['name'] == '__mod_init_func']
    require(init['size'] == 8 and code['va'] <= sites[init['va']][2] < code['va']+code['filesize'],
            'missing C++ initializer')


def verify(args, probe, imports, offsets):
    candidate = args.output/'kc.bin'
    sha = digest(candidate)
    require(args.verify_only is None or args.verify_only == sha, 'wrong experimental KC')
    sp.run([sys.executable, '-B', 'scripts/verify-hosted-kc.py', candidate,
            '--fki-extents', '--fki-loans'], cwd=args.kernel, stdout=sys.stderr, check=True)
    parser = runpy.run_path(str(args.kernel/'scripts/fileset_kc.py'))['Kernelcache']
    before, after = parser((args.paired/'kc.bin').read_bytes()), parser(candidate.read_bytes())
    require(list(after.entries) == list(before.entries)+[SHM] and
            all(after.entries[name] == row for name, row in before.entries.items()), 'unexpected fileset')
    rows = registrations(after)
    require({k:v for k,v in rows.items() if k != SHM} == registrations(before), 'changed prelink entries')
    recipe = read(args.recipe)
    shm = registration(after, recipe, rows)
    # Existing linker packs native kexts contiguously. Restrict comparison of
    # pointer chains to the previous and appended native segments.
    ranges = [(s['va'], s['va']+s['filesize']) for name in (PREFIX+'XnuInput', SHM)
              for s in after.macho(name)['segments'] if s['name'] in ('__DATA', '__DATA_CONST')]
    lo, hi = min(x[0] for x in ranges), max(x[1] for x in ranges)
    sites = {s[0]:s for s in after.chained_sites() if lo <= s[0] < hi and
             any(a <= s[0] < b for a,b in ranges)}
    hops, digests, added = compare(before, after, shm, sites)
    kmod(shm, sites, offsets, recipe)
    require(sha == digest(candidate) and digest(args.paired/'kc.bin') == probe['kc']
            and digest(args.recipe) == RECIPE and digest(args.object) == args.object_sha, 'changed KC input')
    evidence = dict(stage='offline only: REC input + scan + XnuShm', kc=sha, baseline=probe['kc'],
                    kit_manifest=digest(args.kernel/'SHA256SUMS'), stock=digest(args.stock), recipe=RECIPE,
                    imports=imports, audio_object=args.object_sha, fileset=len(after.entries),
                    prelink=len(rows), matched_kpis=sorted(recipe['libraries']), audio_fixups=len(added),
                    kmod='arm64e start, stop, C++ initializer checked', match=recipe['personalities'],
                    unchanged_text_exec=digests, input_chain_edges=hops)
    print(json.dumps(evidence, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'stock', 'tree', 'net', 'paired', 'recipe', 'object', 'output'):
        p.add_argument(name, type=lambda path: Path(path).resolve())
    p.add_argument('--object-sha', required=True)
    p.add_argument('--pen', type=lambda path: Path(path).resolve(), help='reuse a matched XnuInput.o')
    p.add_argument('--verify-only', metavar='KC_SHA', help='read a prior experiment, write nothing')
    args = p.parse_args()
    require(ROOT/'out' in args.output.parents, 'private experiment belongs under out/')
    require(digest(args.recipe) == RECIPE and digest(args.object) == args.object_sha, 'wrong recipe or object')
    meta = check_kit(args.kernel, args.stock)
    probe = check_baseline(args.paired, meta)
    imports, offsets = object_info(args.kernel, args.object)
    if args.verify_only is None:
        args.output.mkdir(mode=0o700)
        link(args, meta, probe)
    verify(args, probe, imports, offsets)


if __name__ == '__main__':
    main()
