#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project queued pen resume over the keyboard-day REC program. No device IO."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
KEYS = runpy.run_path(str(HERE.parent/'keyboard-day/stage.py'))
digest = KEYS['digest']
FLAGS = KEYS['FLAGS']
N = Path('tools/boot-native')
PEN = N/'pen-evdev.h'
WAKE = N/'input-resume.h'
BASE = {
    PEN: 'd9c215dd0bce9d1b00320a074be51a2fb1c4d636521868f680836798fb8f8e3a',
    WAKE: '797652164dac94eca0a5fadf8f19ee626b93a7a96b0340b746d456e59489b06b',
    KEYS['HEADER']: '7240f9fe1d1f7047badf3c32bb17961d75d07a66f1216af7851894e2b7808bdf',
}
PANEL = 'yudi-native-display'
OLD = 'cc13d63aa85e13ad43952a9bf8f7b5ca5c80135b4ec0e2dd8201171202de6d21'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def stage(tree):
    record = KEYS['stage'](tree)
    for key, value in BASE.items():
        require(digest(tree/key)==value, 'review prior input '+str(key))
    patch = HERE/'idle-pen.patch'
    sp.run(['patch','--batch','--forward','--fuzz=0','-s','-p1','-i',patch],cwd=tree,check=True)
    for path in (Path(__file__).resolve(), patch):
        record['inputs'][str(path.relative_to(ROOT))]=digest(path)
    require(digest(tree/N/'native.c')==record['native'] and
            digest(tree/N/'keyboard-hotplug.h')==record['keyboard'] and
            digest(tree/KEYS['HEADER'])==record['keyboard_input'], 'unexpected native or keyboard changes')
    record['projected'] = {str(name):digest(tree/name) for name in (PEN, WAKE)}
    return record


def reference(directory, record):
    require(digest(directory/'build.json')=='0b63e79c73613d33ca852bb2c826d8606e8ac7dcf92e72364dd8c5527b700ef4',
            'review changed session kit')
    kit=json.loads((directory/'build.json').read_text())
    image=directory/'image'
    native=image/'kit/device/xiaomi/yudi/recovery/root/system/bin'/PANEL
    bridge=digest(directory/'power/display-bridge')
    require(digest(native)==OLD and digest(image/'recovery.img')==kit['recovery'] and
            digest(directory/'prepared'/kit['matched']['archive'])==kit['archive'] and
            bridge=='177d2812ea4cf6285d2f090a90bfa9c61e06c1a309f1221781221975c73dc1ec',
            'session differs from recorded input/bridge pair')
    record['reference']={k:kit[k] for k in ('archive','launcher','recovery','kc')}
    record['reference'].update(panel=OLD, bridge=bridge)


def build(out, parent=None):
    require(not out.is_symlink() and not out.exists(), 'use new build directory')
    out=out.resolve()
    require(ROOT/'out' in out.parents, 'choose output under out/')
    out.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as scratch:
        tree=Path(scratch)
        record=stage(tree)
        if parent:
            reference(parent,record)
        binary=tree/'bin'/PANEL
        sp.run(['bash',N/'build.sh',binary.parent],cwd=tree,check=True,stdout=sp.DEVNULL,
               env=dict(os.environ,TMPDIR=scratch,**FLAGS))
        sha=digest(binary)
        require(sha!=OLD and b'YUDI_REC_ACCESSIBILITY=1' in binary.read_bytes(), 'unexpected consumer')
        require(all(digest(ROOT/p)==value for p,value in record['inputs'].items()), 'sources changed')
        record.update(schema='rec-idle-pen-v1', sha256=sha, flags=FLAGS, previous=OLD,
                      installed=False, paired=False)
        (binary.parent/'input-day.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
        binary.parent.rename(out)
        print(sha,out/PANEL)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--session',type=Path,help='optional existing b87b688d session kit directory')
    args=parser.parse_args()
    build(args.output,args.session)
