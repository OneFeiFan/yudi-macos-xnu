#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the native runtime with the three resources from the recovery chooser."""
from hashlib import sha256
from pathlib import Path
import runpy
import stat
import struct
import subprocess as sp

# Only these three members may differ from the known recovery. The main page
# was not part of the temporary mount's manifest and now needs its own check.
CHOICE = {
    'twres/pages/main.xml': 'c904468577dc4540f95b4ccc51fc18602d0d86a2f8536d4236e02fcc5c8a15b6',
    'twres/pages/reboot.xml': '02f08d3ab504f74dfd0a9b42e3e0bfee7fa018ec6d776bf8eee07e565fa8bf9e',
    'system/bin/yudi-recovery.sh': '54b331099e2ee8e455324e9ba98961b0cda5f917dba4c3f1ab50d9af5dacc1b9',
}


def verify_members(raw, expected):
    """Read newc without extracting paths or following links."""
    pos = 0
    seen = set()
    while True:
        if raw[pos:pos+6] != b'070701':
            raise ValueError('expected a newc ramdisk')
        mode = int(raw[pos+14:pos+22], 16)
        size = int(raw[pos+54:pos+62], 16)
        length = int(raw[pos+94:pos+102], 16)
        pos += 110
        if length < 2 or pos + length > len(raw) or raw[pos+length-1]:
            raise ValueError('malformed ramdisk filename')
        name = raw[pos:pos+length-1].decode().removeprefix('./')
        if name == 'TRAILER!!!':
            break
        pos = (pos + length + 3) & ~3
        if name in expected:
            if name in seen or not stat.S_ISREG(mode) or size == 0 or pos + size > len(raw):
                raise ValueError('invalid recovery member ' + name)
            if sha256(raw[pos:pos+size]).hexdigest() != expected[name]:
                raise ValueError('unexpected recovery member ' + name)
            seen.add(name)
        pos = (pos + size + 3) & ~3
    if seen != set(expected):
        raise ValueError('missing recovery files: ' + ', '.join(sorted(set(expected)-seen)))


def bind_release(image, kernel, kit):
    checks = kit / 'REC-INPUT.sha256'
    base = (kit / 'rec/stock.sha256').read_text()
    paths = {n.removeprefix('/'): h for h, n in (line.split('  ') for line in base.splitlines())}
    if len(paths) != 18 or len(paths.keys() | CHOICE.keys()) != 19:
        raise ValueError('expected standalone recovery resource list')
    paths.update(CHOICE)
    check = Path(__file__).resolve().parents[2] / 'check-ramdisk.py'
    runpy.run_path(str(check))['check_image'](image)
    data = image.read_bytes()
    size, = struct.unpack_from('<I', data, 12)
    rd = data[4096:4096+size]
    receipt = (kernel / 'fox-ramdisk').read_text().split()
    if receipt[:4] != ['size', str(size), 'sha256', sha256(rd).hexdigest()]:
        raise ValueError('recovery does not match the kernel build')
    verify_members(sp.check_output(['lz4', '-dc'], input=rd), paths)
    checks.write_text(''.join(f'{h}  /{n}\n' for n, h in paths.items()))
    return dict(recovery_sha256=sha256(data).hexdigest(), rec=sha256(checks.read_bytes()).hexdigest())
