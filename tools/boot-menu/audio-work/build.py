#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile only the opt-in REC sink compatible with the AUDIO-12 B13 bridge."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
N=Path('tools/boot-native')
BASE=runpy.run_path(str(ROOT/N/'audio-host/build.py'))
BRIDGE='17437cd39a93b181a599bcc03c5bf9c91b263e1832769d4b1fa44531a6f363ac'


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def stage(tree):
    inputs,arc=BASE['stage'](tree)
    dest=tree/HERE.relative_to(ROOT)
    dest.mkdir(parents=True)
    files=['build.py','route.h','route-worker.h','route.patch']
    for name in files:
        src=HERE/name
        copy2(src,dest/name)
        inputs[str(src.relative_to(ROOT))]=digest(dest/name)
    with (dest/'route.patch').open('rb') as patch:
        sp.run(['patch','--batch','--forward','-s','-p1','-F0'],stdin=patch,cwd=tree,check=True)
    changed={str(N/p):digest(tree/N/p) for p in ('native.c','audio-output.h','audio-host/arc-sink.h')}
    return dict(inputs=inputs,base=arc,route=changed)


def build(dest):
    if dest.exists() or ROOT/'out' not in dest.parents:
        raise ValueError('use a new output directory under out/')
    dest.parent.mkdir(mode=0o700,exist_ok=True,parents=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        tree=Path(temp)
        info=stage(tree)
        flags=dict(YUDI_REC_KEYBOARD='1',YUDI_REC_PEN='1',YUDI_REC_AUDIO='1',YUDI_REC_ACCESSIBILITY='0')
        out=tree/'sink'
        sp.run(['bash',N/'build.sh',out],cwd=tree,env=dict(os.environ,**flags),check=True)
        native=out/'yudi-native-display'
        data=native.read_bytes()
        if not all(name+b'\0' in data for name in [b'YUDI_REC_ARC',b'YUDI_REC_PLAYBACK',
                                                   b'YUDI_REC_ROUTE_FD',b'USB-Audio']):
            raise ValueError('incomplete experimental output gates')
        if any(digest(ROOT/name)!=sha for name,sha in info['inputs'].items()):
            raise ValueError('inputs changed during the build')
        info.update(stage='offline USB selector, REC only',flags=flags,sha256=digest(native),
                    reference_bridge=BRIDGE)
        (out/'route.json').write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
        out.rename(dest)


if __name__=='__main__':
    cli=ArgumentParser(description=__doc__)
    cli.add_argument('output',type=Path)
    build(cli.parse_args().output.resolve())
