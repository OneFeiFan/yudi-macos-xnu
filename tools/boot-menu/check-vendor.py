#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the yudi recovery GPU driver closure against an offline installation kit."""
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


def inspect(kit, folder):
    with zipfile.ZipFile(kit) as z:
        data = z.read('modules/Module.symvers')
        require(sha(data)+'  ./modules/Module.symvers' in z.read('SHA256SUMS').decode().splitlines(),
                'Module.symvers is not the recorded file')
        print('Linux Image', json.loads(z.read('OFFLINE-ORIGINS.json'))['image_sha256'])
    check['modules'](folder)
    deps = {}
    for line in (folder/'modules.dep').read_text().splitlines():
        key, values = line.split(':', 1)
        deps[Path(key).name] = {Path(v).name for v in values.split()}
    names = set(check['REQUIRED'])
    pending = list(names)
    while pending:
        node = pending.pop()
        pending.extend(deps[node] - names)
        names.update(deps[node])
    blocked = {line.split()[1].replace('-', '_') for line in
               (folder/'modules.blocklist').read_text().splitlines() if line.startswith('blocklist ')}
    listed = {Path(m).name for m in (folder/'modules.load.recovery').read_text().split()}
    require(names <= listed and all(Path(n).stem.replace('-', '_') not in blocked for n in names),
            'Driver missing or blocklisted')
    exports = {k: ('kernel', crc) for k, crc in symbols(data.decode())}
    for name in sorted(names):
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
        if name in check['REQUIRED']:
            print(name, sha((folder/name).read_bytes()), 'imports', len(versions.splitlines()))
    print('Modules', len(names), 'matched', counts, 'mismatched', len(mismatches))
    require(not mismatches, str(mismatches[:10]))
    print('YUDI_VENDOR_ABI_CHECKED static only')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('vendor_boot', type=Path)
    p.add_argument('kit', type=Path)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        modules_from_image(args.vendor_boot.read_bytes(), directory)
        inspect(args.kit, directory)
