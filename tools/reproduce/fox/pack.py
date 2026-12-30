#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the installed recovery directly from a new OrangeFox product root."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess as sp
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1] / 'boot-menu'
IMAGE = '47e839093de659b9e2403761fc5ac9b20f38c9493be103ea71863107d83fa98b'
CPIO = '98a3a8fbb5a99c19529ea9438a4642ccada7c26057c6cbc0d1e586cf1e6f885d'
SALT = 'e9c94d79da8a313f027d5862163a7645929c04dbd2b6d7d91c9147aed15e6be8'
FINGERPRINT = 'Xiaomi/twrp_yudi/yudi:16/BP2A.250605.031.A2/eng.test:eng/test-keys'
APP = 'system/bin/yudi-files/Yudi-Exchange.zip'


def digest(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError('missing regular file: '+str(path))
    with path.open('rb') as stream:
        return sha256_file(stream)


def sha256_file(stream):
    h = sha256()
    for block in iter(lambda: stream.read(1 << 20), b''):
        h.update(block)
    return h.hexdigest()


def require(path, expected):
    actual = digest(path)
    if actual != expected:
        raise ValueError(f'{path}: expected {expected}, got {actual}')


def manifest(device):
    path = device / 'macos/ramdisk.sha256'
    require(path, 'be2842967fa87e5a1080be2be06742f3934308599afd6a51bc9d3d6c2d5f1176')
    return dict(line.split('  ')[::-1] for line in path.read_text().splitlines())


def avb(base, verb, img, *args):
    avbdir = base / 'external/avb'
    sp.run([sys.executable, '-B', avbdir / 'avbtool.py', verb, '--image', img,
            '--key', avbdir / 'test/data/testkey_rsa4096.pem', *args], check=True)


def verify(base, device, image):
    expected = json.loads((device / 'macos/versions.json').read_text())['recovery_sha256']
    if expected != IMAGE or image.stat().st_size != 104857600:
        raise ValueError('unexpected recovery revision or partition size')
    runpy.run_path(str(MENU/'check-ramdisk.py'))['check_image'](image)
    avb(base, 'verify_image', image)
    require(image, expected)
    print(IMAGE, image)


def check_tools(base):
    require(base/'external/avb/avbtool.py', 'e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b')
    require(base/'external/avb/test/data/testkey_rsa4096.pem', '6a224754880a57ab9cbd308267cd157d94cf05a1c8cb851aec4090e045d24121')
    require(base/'system/tools/mkbootimg/mkbootimg.py', '37d84b3d162e0bc62e36c1f4e1c63c85ea0caa9f29be023eb2f8efe006ad948c')


def resources(work, files):
    inputs = work / 'inputs'
    recovery = inputs / 'bootable/recovery/gui/theme'
    overlay = inputs / 'device/xiaomi/yudi/recovery/root'
    result = {}
    for name, expected in files.items():
        if name == 'system/bin/recovery':
            continue
        if name == 'twres/pages/reboot.xml':
            src = recovery / 'portrait_hdpi/pages/reboot.xml'
        elif name == 'twres/languages/en.xml':
            src = recovery / 'common/languages/en.xml'
        elif name.startswith('system/bin/yudi-files/') or name == 'system/bin/yudi-wifi-offers':
            src = work / 'helpers' / name
        else:
            src = overlay / name
        require(src, expected)
        result[name] = src
    return result


def stage(work, device, root):
    # Install only project-owned resources in a copy of the fresh product.
    files = manifest(device)
    require(root/'system/bin/recovery', files['system/bin/recovery'])
    for name, src in resources(work, files).items():
        dest = root / name
        if not dest.parent.resolve().is_relative_to(root) or dest.is_symlink():
            raise ValueError('invalid recovery path '+name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        mode = 0o644 if name.endswith(('.xml', '.zip', 'libc.so.6', 'libcrypto.so.3')) else 0o755
        if dest.exists():
            dest.unlink()  # Only the temporary root copy is edited.
        shutil.copyfile(src, dest)
        dest.chmod(mode)
    for name, expected in files.items():
        require(root / name, expected)
    print('Ramdisk resources matched', len(files), 'recovery', digest(root/'system/bin/recovery'), flush=True)


def inventory(root):
    # The shipping image embeds the inventory taken by stock OrangeFox
    # BEFORE the yudi updates. These six historical SHA strings describe
    # superseded files in that index only. Never use them to verify inputs.
    previous = {
        'system/bin/yudi-recovery.sh': '7eedeb602a72b4857a830c3c8d8a84f1b78ebc1592194a5f101c6706251a2c20',
        'system/bin/yudi-native-display': '38f8bb7f0be9885aa2aa9b46fbac53f56f5602823b9cb9dadbca142f4fb63bff',
        'system/bin/recovery': '04c5acfbcb751855cf2a030f8a2c45e4188f405568931451a2a6018655f50e52',
        'twres/languages/zh_CN.xml': 'b33e2ec1dacc0e9789de0f1986920cc6abf846ea1414d58a3955949837606f12',
        'twres/languages/en.xml': 'ab4799574ff4b54df65a3e8f8080c9331a5024f3b94045dd61a4b1eec1c0e85a',
        'twres/pages/reboot.xml': '866c7aee952df9f58669f6406922ba96e86d9942f7fc8e8689891ab7f4ef6690',
    }
    added = {'system/bin/yudi-select.sh', 'system/bin/yudi-storage.sh', 'system/bin/yudi-wifi-offers'}
    # Preserve the release's filesystem-dependent find(1) enumeration.
    order = HERE/'inventory-order.txt'
    require(order, '696cfe0ccb0a82563ae06e2e31fb7315c59acab30e222da1638ceb2e0609f52d')
    indexes = [int(v) for v in order.read_text().split()]
    paths = sorted(['.'] + [name for path in root.rglob('*')
                   if (name := str(path.relative_to(root))) not in added
                   and not name.startswith('system/bin/yudi-files')])
    if sorted(indexes) != list(range(len(paths))):
        raise ValueError('unexpected recovery inventory')
    names = [paths[i] for i in indexes]
    listing = root/'ramdisk-files.txt'
    listing.write_text(''.join(n+'\n' for n in names))
    require(listing, '15195d469e0a064b151d3b8818b32de5802f76978587a66cfc8586adca0322b8')
    sums = root/'ramdisk-files.sha256sum'
    with sums.open('w') as out:
        for n in names:
            path = root/n
            if n in {sums.name, 'prop.default'} or path.is_symlink() or not path.is_file():
                continue
            value = previous.get(n) or digest(path)
            print(f'{value}  ./{n}', file=out)
    require(sums, 'ffdd6076266ab2810166c3fb6e1291d551c6922706185a1985d282b906517561')


def release_config(root):
    # OrangeFox records the packaging wall clock and a random build UUID.
    for name, expected in (
            ('system/etc/fox.cfg', 'c3fdcc40401744c415b81e5c772dc9131bb4a4a5b852db23913fc220e3db5f49'),
            ('prop.default', 'aff81be65c66e7edf82aa4015958e493c37392b8219578cf561476b4ff220355')):
        path = root/name
        src = path.read_text()
        src = re.sub(r'^FOX_BUILD_DATE=.*$', 'FOX_BUILD_DATE=Sun Dec 27 09:58:01 2026', src, flags=re.M)
        src = re.sub(r'^(ro\.(?:bootimage\.)?build\.date\.utc(?:_fox)?)=\d+$',
                     r'\1=1798365481', src, flags=re.M)
        src = re.sub(r'^ro\.build\.fox_id=.*$', 'ro.build.fox_id=6653df02-d481-46fe-a28f-8501903a3409', src, flags=re.M)
        path.write_text(src)
        require(path, expected)


def pack(base, device, work, temp):
    product = work/'objects/target/product/yudi'
    binary = work/'objects/host/linux-x86/bin'
    root = temp/'root'
    if (product/'build_fingerprint.txt').read_text().strip() != FINGERPRINT:
        raise ValueError('unexpected build fingerprint')
    shutil.copytree(product/'recovery/root', root, symlinks=True)
    stage(work, device, root)
    release_config(root)
    inventory(root)
    print('Verified 2 build metadata files and 2 historical inventories', flush=True)
    # Android's default system/bin/* entry is executable. Override only
    # the user-facing archive mode, as required by the file picker.
    config = temp/'config/system/etc/fs_config_files'
    config.parent.mkdir(parents=True)
    length = (16 + len(APP) + 1 + 7) & ~7
    config.write_bytes(struct.pack('<HHHHQ', length, 0o644, 0, 0, 0) + APP.encode().ljust(length - 16, b'\0'))
    cpio = temp/'ramdisk.cpio'
    with cpio.open('xb') as output:
        sp.run([binary/'mkbootfs', '-d', temp/'config', root], check=True, stdout=output)
    require(cpio, CPIO)
    print('Ramdisk CPIO matched', cpio.stat().st_size, CPIO, flush=True)
    with (temp/'ramdisk').open('xb') as output, cpio.open('rb') as source:
        sp.run([binary/'lz4', '-l', '-12', '--favor-decSpeed'], check=True, stdin=source, stdout=output)
    img = temp/'recovery.img'
    sp.run([sys.executable, '-B', base/'system/tools/mkbootimg/mkbootimg.py',
            '--ramdisk', temp/'ramdisk', '--pagesize', '4096', '--header_version', '4',
            '--os_version', '12.0.0', '--os_patch_level', '2025-09', '--output', img], check=True)
    avb(base, 'add_hash_footer', img, '--partition_size', '104857600', '--partition_name', 'recovery',
        '--algorithm', 'SHA256_RSA4096', '--salt', SALT,
        '--prop', 'com.android.build.recovery.fingerprint:' + FINGERPRINT,
        '--prop', 'com.android.build.boot.os_version:16',
        '--prop', 'com.android.build.boot.security_patch:2026-08-01', '--rollback_index', '1')
    verify(base, device, img)
    if (work/'recovery.img').exists() or (work/'recovery.img').is_symlink():
        raise ValueError('output already exists')
    img.rename(work/'recovery.img')
    (work/'recovery.sha256').write_text(IMAGE+'  recovery.img\n')
    print('YUDI_FOX_REBUILT',work/'recovery.img')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('resources', 'pack', 'verify'))
    p.add_argument('base', type=Path)
    p.add_argument('device', type=Path)
    p.add_argument('work', type=Path)
    a = p.parse_args()
    check_tools(a.base)
    if a.action == 'resources':
        print('Recovery resources before Ninja',len(resources(a.work, manifest(a.device))))
    elif a.action == 'verify':
        verify(a.base, a.device, a.work/'recovery.img')
    else:
        with TemporaryDirectory(dir=a.work) as tmp:
            pack(a.base, a.device, a.work, Path(tmp))
