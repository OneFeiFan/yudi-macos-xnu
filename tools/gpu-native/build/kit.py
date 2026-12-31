#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble a native-only, offline REC payload from paired build outputs.

The output has no launcher or disk selection. A payload is not a boot receipt.
No base release is copied, even when a build directory contains extra files.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REC = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/native/receipt.py'))
# The original pairing proof has different KC and object inputs.
LOCK = ROOT/'manifests/native-paired.json'
RECEIPT = 'NATIVE-INPUT.json'
FILES = {
    'firmware/kc.bin': 'gpu-kc/kc.bin',
    'modules/xnu.ko': 'modules/xnu.ko',
    'modules/yudi_gpu.ko': 'modules/yudi_gpu.ko',
    'bin/yudi-gpu': 'service/yudi-gpu',
    'bin/yudi-gpu-probe': 'service/yudi-gpu-probe',
    'bin/display-bridge': 'bridge/display-bridge',
    'rec/yudi-native-display': 'panel/yudi-native-display',
    'rec-wifi/xnu-net': 'share/yudi-net-pick',
    'rec-wifi/guest.sh': 'share/guest.sh',
    'rec-wifi/wpa_supplicant': 'station/wpa_supplicant',
    'rec-wifi/lease.sh': 'station/lease.sh',
    'rec-wifi/link.sh': 'station/link.sh',
    'rec/yudi-host': 'helpers/yudi-host',
    'rec/yudi.sh': 'helpers/yudi.sh',
    'rec/yudi-bt': 'bluetooth/yudi-bt',
    'rec/yudi-cover': 'keyboard/yudi-cover',
}
SCRIPTS = {'gpu.sh': HERE/'gpu.sh', 'rec/yudi-bt.sh': ROOT/'tools/boot-menu/bluetooth/yudi-bt.sh',
           'rec/yudi-keyboard.sh': ROOT/'tools/boot-menu/keyboard/yudi-keyboard.sh'}
# Not in the original pairing, which LOCK records.
ADDED = {'rec/yudi-keyboard.sh', 'rec/yudi-cover'}


def sha(path):
    with path.open('rb') as f:
        return sha256_stream(f)


def sha256_stream(f):
    digest = sha256()
    for block in iter(lambda: f.read(1 << 20), b''):
        digest.update(block)
    return digest.hexdigest()


def sources(work):
    return {**{k: work/v for k, v in FILES.items()}, **SCRIPTS}


def check_files(files, lock):
    known = set(FILES) | set(SCRIPTS)
    if set(lock) != set(files) or not known - ADDED <= set(files) <= known:
        raise ValueError('native payload file set')
    for name, path in files.items():
        if path.is_symlink() or not path.is_file() or sha(path) != lock[name]:
            raise ValueError('incorrect native component '+name)


def verify(folder, receipt):
    entries = list(folder.rglob('*'))
    if any(p.is_symlink() or not (p.is_dir() or p.is_file()) for p in entries):
        raise ValueError('unexpected payload entry')
    files = {p.relative_to(folder).as_posix(): p for p in entries if p.is_file()}
    if files.pop(RECEIPT).read_bytes() != receipt:
        raise ValueError('changed native receipt')
    check_files(files, json.loads(LOCK.read_bytes())['files'])


def assemble(work, output):
    if output.exists() or output.is_symlink():
        raise ValueError('choose a new output directory')
    lock = json.loads(LOCK.read_bytes())
    files = {k: v for k, v in sources(work).items() if k in lock['files']}
    check_files(files, lock['files'])
    receipt = REC['prepare'](work, files, lock)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/'payload'
        for name, path in files.items():
            target = stage/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            target.chmod(0o600 if name.startswith(('modules/', 'firmware/')) else 0o700)
        (stage/RECEIPT).write_bytes(receipt)
        verify(stage, receipt)
        stage.rename(output)
    return sha(output/RECEIPT)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print('OFFLINE_PAYLOAD', assemble(args.work.resolve(), args.output.absolute()))
