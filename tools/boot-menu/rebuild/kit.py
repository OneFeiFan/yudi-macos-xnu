#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Reconstruct the pinned offline installer without a prior installer directory."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MENU = HERE.parent
ROOT = MENU.parents[1]
PIN = 'd178b5f6bbb814ef9e7d9b04113c90705d1606d9e0107f6da6441d6284bd9226'


def require(ok, what):
    if not ok:
        raise ValueError(what)


def regular(p):
    require(p.is_absolute() and p.resolve(strict=True) == p and p.is_file(),
            'expected regular file: ' + p.name)
    return p


def sha(path):
    h = sha256()
    with regular(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def relative(name):
    p = Path(name)
    require(not p.is_absolute() and '..' not in p.parts and p.parts and p.as_posix() == name,
            'invalid path')
    return name


def layout():
    doc = json.loads((HERE/'layout.json').read_bytes())
    data = doc['installer']
    for k, (src, mode, size, _) in data.items():
        relative(k)
        relative(src)
        require(mode in (0o600, 0o644, 0o700, 0o755) and 0 <= size < 2**28, k)
    sums = ''.join(f'{v[3]}  ./{k}\n' for k, v in sorted(data.items())).encode()
    require(sha256(sums).hexdigest() == PIN, 'installer manifest')
    for group, names in doc['groups'].items():
        require(group.isalpha() and len(names) == len(set(names)), 'component group')
        for name in names:
            relative(name)
    return data, doc['groups'], sums


def read_checked(p, spec):
    require(regular(p).stat().st_size == spec[2] and sha(p) == spec[3], 'changed ' + p.name)
    return p.read_bytes()


def write(p, data, mode=0o600):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('xb') as stream:
        stream.write(data)
    p.chmod(mode)


def guest_script(manifest):
    # Keep the field mapping from .github/scripts/install-kit.sh.
    doc = json.loads(manifest)
    script = (ROOT/'tools/guest-install.sh.in').read_text()
    for name, key in [('PAYLOAD_BLOCKS', 'hostdisk_payload_blocks'),
                      ('PAYLOAD_SHA256', 'hostdisk_payload_sha256'),
                      ('XNU_MAIN_SHA256', 'guest_metal_sha256'),
                      ('M2V_SHA256', 'rust_runtime_sha256'),
                      ('VULKAN_SHA256', 'vulkan_loader_sha256'), ('BACKUP_TAG', 'backup_tag')]:
        script = script.replace('@@' + name + '@@', str(doc[key] or ''))
    require('@@' not in script, 'unresolved guest installer input')
    return script.encode()


def generated():
    data = runpy.run_path(str(HERE/'derived/build.py'))['render']()
    wifi = MENU/'wifi'
    # Producer requires a disposable projection below ROOT/out.
    (ROOT/'out').mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT/'out') as work:
        temp = Path(work)
        runpy.run_path(str(MENU/'files/pick-stage.py'))['stage'](temp/'files')
        data['rec-files/guest.sh'] = (temp/'files/guest.sh').read_bytes()
        folder = runpy.run_path(str(wifi/'lease/stage.py'))['stage'](temp/'overlay')
        approval = wifi/'approve'
        runpy.run_path(str(approval/'producer/stage.py'))['apply'](folder)
        subprocess.run(['patch', '-s', '--batch', '--forward', '--fuzz=0', '-p1',
                        '-i', approval/'start.patch'], cwd=folder, check=True)
        for name in ('link.sh', 'auto.sh'):
            data['rec-wlan/'+name] = (folder/name).read_bytes()
    return data


def materialize(target, components):
    files, _, sums = layout()
    outputs = generated()
    name = 'guest/release/MANIFEST.json'
    outputs['guest/release/guest-install.sh'] = guest_script(read_checked(components/name, files[name]))
    require({n for n, row in files.items() if row[0] == 'render'} == outputs.keys(), 'generated set')
    target.mkdir(mode=0o700)
    for name, row in files.items():
        source, mode, size, digest = row
        if source == 'render':
            raw = outputs[name]
        else:
            p = components/name if source == 'component' else ROOT/source
            raw = read_checked(p, row)
        require(len(raw) == size and sha256(raw).hexdigest() == digest, 'installer mismatch: '+name)
        write(target/name, raw, mode)
    write(target/'SHA256SUMS', sums)
