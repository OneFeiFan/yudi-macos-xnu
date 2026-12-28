#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the opt-in joint input resume candidate without editing locked sources."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
NATIVE=Path('tools/boot-native')
COMMON=Path('vendor/anland/common')
BASE='f7c416175ab914d6315f97586e11fb839122cc0c76a5c4d32837f00b7d3f1a46'

KEYBOARD='610544cbd14eeb355fa6d74e491e187a126bfd17f62b1ba23832702d12df7a24'


def digest(f):
    return sha256(f.read_bytes()).hexdigest()


def stage(tree, original=False):
    inputs=[NATIVE/p for p in ('native.c','kms.h','build.sh','keyboard-input.h','keyboard-hotplug.h',
                              'pen-evdev.h','pen-input.h','accessibility.h')]
    inputs+=[COMMON/p for p in ('protocol.h','socket_utils.c','socket_utils.h')]
    record={}
    for path in inputs:
        (tree/path).parent.mkdir(exist_ok=True,parents=True)
        copy2(ROOT/path,tree/path)
        record[str(path)]=digest(tree/path)
    source=tree/NATIVE/'native.c'
    keyboard=tree/NATIVE/'keyboard-hotplug.h'
    if digest(source)!=BASE or digest(keyboard)!=KEYBOARD:
        raise ValueError('native or keyboard source changed; review the input boundary before refreshing the candidate')
    if not original:
        for name in ('build.py','native.patch','input-resume.h'):
            record[str((HERE/name).relative_to(ROOT))]=digest(HERE/name)
        copy2(HERE/'input-resume.h',source.parent/'input-resume.h')
        with (HERE/'native.patch').open('rb') as f:
            sp.run(['patch','--batch','--forward','-s','-p1','-F0'],cwd=tree,stdin=f,check=True)
    return dict(inputs=record,native=digest(source),keyboard=digest(keyboard))


def build(output):
    if ROOT/'out' not in output.parents or output.exists():
        raise ValueError('use a new output directory under out/')
    output.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    with TemporaryDirectory(dir=output.parent) as td:
        tree=Path(td)
        record=stage(tree)
        env=dict(os.environ,YUDI_REC_KEYBOARD='1',YUDI_REC_PEN='1',
                 YUDI_REC_ACCESSIBILITY='0',YUDI_REC_AUDIO='0')
        result=tree/'result'
        sp.run(['bash',NATIVE/'build.sh',result],cwd=tree,env=env,check=True,stdout=sp.DEVNULL)
        binary=result/'yudi-native-display'
        record.update(stage='offline joint input candidate',sha256=digest(binary),
                      flags={k:v for k,v in env.items() if k in ('YUDI_REC_KEYBOARD','YUDI_REC_PEN',
                                                               'YUDI_REC_ACCESSIBILITY','YUDI_REC_AUDIO')})
        (result/'resume.json').write_text(json.dumps(record,indent=2)+'\n')
        result.rename(output)
        print('joint input candidate ARM64',record['sha256'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    build(p.parse_args().output.resolve())
