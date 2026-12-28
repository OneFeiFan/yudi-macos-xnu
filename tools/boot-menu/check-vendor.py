#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check yudi recovery GPU or QCA6490 module imports against an offline kit."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import stat
import struct
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
check = runpy.run_path(str(HERE/'recovery-kit.py'))


def require(ok, what):
    if not ok:
        raise ValueError(what)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def modules_from_image(image, folder):
    version, page, _, _, size = struct.unpack_from('<5I', image, 8)
    require(image[:8] == b'VNDRBOOT' and version == 4 and page == 4096 and
            0 < size <= len(image)-page, 'Unexpected vendor boot header')
    payload = image[page:page+size]
    raw = subprocess.run(['lz4', '-dc'], input=payload, stdout=subprocess.PIPE, check=True).stdout
    offset = 0
    while True:
        h = raw[offset:offset+110]
        require(h[:6] == b'070701', 'Expected single newc archive')
        mode, size, length = (int(h[i:i+8], 16) for i in (14, 54, 94))
        offset += 110
        name = raw[offset:offset+length-1].decode().removeprefix('./')
        pos = (offset+length+3) & ~3
        require(0 < length <= 4096 and pos+size <= len(raw), 'Truncated vendor archive')
        if name == 'TRAILER!!!':
            break
        if stat.S_ISREG(mode) and name.startswith('lib/modules/'):
            leaf = name[len('lib/modules/'):]
            if leaf.endswith('.ko') or leaf in ('modules.load.recovery', 'modules.dep', 'modules.blocklist'):
                require(leaf == Path(leaf).name, 'Invalid module name')
                with (folder/leaf).open('xb') as f:
                    f.write(raw[pos:pos+size])
        offset = (pos+size+3) & ~3
    print('Vendor boot', sha(image), 'ramdisk', sha(payload))


def symbols(text):
    for row in text.splitlines():
        crc, name, *_ = row.split()
        yield name, int(crc, 16)


def inspect(kit, folder, wifi=None):
    with zipfile.ZipFile(kit) as z:
        data = z.read('modules/Module.symvers')
        require(sha(data)+'  ./modules/Module.symvers' in z.read('SHA256SUMS').decode().splitlines(),
                'Module.symvers is not the recorded file')
        print('Linux Image', json.loads(z.read('OFFLINE-ORIGINS.json'))['image_sha256'])
    if wifi is None:
        check['modules'](folder)
    deps = {}
    for line in (folder/'modules.dep').read_text().splitlines():
        key, values = line.split(':', 1)
        deps[Path(key).name] = {Path(v).name for v in values.split()}
    targets = set(check['REQUIRED'])
    if wifi is not None:
        # The radio lives in vendor_dlkm. Resolve its imports against the
        # actual vendor_boot ramdisk, never the host's module database.
        def field(key):
            return subprocess.check_output(['modinfo', '-F', key, wifi.resolve()], text=True).strip()
        require(field('name') == 'qca6490', 'Expected the yudi PCIe QCA6490 driver')
        peers = set(field('depends').split(','))
        require('cnss2' in peers and all(n and n.replace('_', '').isalnum() for n in peers),
                'Unexpected QCA6490 dependencies')
        targets = {'qca_cld3_qca6490.ko'}
        require(not targets.intersection(deps), 'Unexpected WLAN module in vendor_boot')
        deps['qca_cld3_qca6490.ko'] = {n + '.ko' for n in peers}
        with (folder/'qca_cld3_qca6490.ko').open('xb') as f:
            f.write(wifi.read_bytes())
        print('Wi-Fi module', field('vermagic'), 'direct dependencies', len(peers))
    names = set(targets)
    pending = list(names)
    while pending:
        node = pending.pop()
        pending.extend(deps[node] - names)
        names.update(deps[node])
    blocked = {line.split()[1].replace('-', '_') for line in
               (folder/'modules.blocklist').read_text().splitlines() if line.startswith('blocklist ')}
    listed = {Path(m).name for m in (folder/'modules.load.recovery').read_text().split()}
    required_in_ramdisk = names if wifi is None else names - targets
    if wifi is not None:
        require('qca6490' not in blocked, 'Wi-Fi module is blocklisted')
    require(required_in_ramdisk <= listed and all(Path(n).stem.replace('-', '_') not in blocked for n in names),
            'Driver missing or blocklisted')
    exports = {k: ('kernel', crc) for k, crc in symbols(data.decode())}
    # The radio is an external consumer with no exports. Only the
    # modules already supplied by vendor_boot can satisfy its imports.
    for name in sorted(required_in_ramdisk):
        for sym, crc in symbols(subprocess.check_output(['modprobe', '--show-exports', folder/name], text=True)):
            require(sym not in exports, f'Conflicting {sym} from {name}')
            exports[sym] = (name, crc)
    counts = dict(kernel=0, peer=0)
    mismatches = []
    for name in sorted(names):
        versions = subprocess.check_output(['modprobe', '--dump-modversions', folder/name], text=True)
        require('module_layout' in versions, f'Not versioned: {name}')
        for sym, crc in symbols(versions):
            provider, have = exports.get(sym, ('missing', None))
            if have != crc or (provider != 'kernel' and provider not in deps[name]):
                mismatches.append([name, sym, provider, crc, have])
            else:
                counts['kernel' if provider == 'kernel' else 'peer'] += 1
        if name in targets:
            print(name, sha((folder/name).read_bytes()), 'imports', len(versions.splitlines()))
    print('Modules', len(names), 'matched', counts, 'mismatched', len(mismatches))
    require(not mismatches, str(mismatches[:10]))
    print('YUDI_VENDOR_ABI_CHECKED static only' if wifi is None else 'YUDI_WIFI_ABI_CHECKED static only')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('vendor_boot', type=Path)
    p.add_argument('kit', type=Path)
    p.add_argument('--wifi-only', type=Path, help='Check the local vendor_dlkm QCA6490 module and its peers instead of GPU')
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        modules_from_image(args.vendor_boot.read_bytes(), directory)
        inspect(args.kit, directory, args.wifi_only)
