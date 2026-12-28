#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a disposable WCL desktop confirmation KC. Never replace the routing locks."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
WIFI=HERE.parent
OUT=ROOT/'out/rec-desktop-wifi'


def overlay(folder):
    folder=Path(folder).resolve()
    target=folder/'station-probe.cpp'
    if ROOT/'out' not in folder.parents or target.is_symlink() or hashlib.sha256(
            target.read_bytes()).hexdigest()!='f5e051c77774c8372ebb2542cea749d38d5e95f8953005bbab84f08fc57e86f1':
        raise ValueError('unexpected delayed registration source')
    for f in ('decision.inc','decision.h'):
        shutil.copyfile(HERE/f,folder/f)
    subprocess.run(['patch','-s','-p1','--fuzz=0','--forward','--batch',
                    '-i',HERE/'station.patch'],cwd=folder,check=True)
    return folder


def stage(output):
    return overlay(runpy.run_path(str(WIFI/'resume/stage.py'))['stage'](output))


def link(kernel,stock,tree,net,pen,receipt):
    if ROOT/'out' not in receipt.parents or receipt.exists():
        raise ValueError('choose a new out/ receipt')
    receipt.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
        # Only this runpy instance sees the optional projection. Preserve
        # the original pen, transport, protocol, slots and fileset checks.
        run=runpy.run_path(str(WIFI/'resume/stage.py'))['link']
        run.__globals__['stage']=stage
        result=run(Path(tmp),kernel,stock,tree,net,pen)
        result.update(stage='REC desktop Wi-Fi WCL confirmation, offline',installed=False,
                      desktop={f:hashlib.sha256((HERE/f).read_bytes()).hexdigest()
                               for f in ('stage.py','station.patch','decision.h','decision.inc')})
        with receipt.open('x') as output:
            print(json.dumps(result,indent=2,sort_keys=True),file=output)
        print(result['stage'],result['diagnostic'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('kernel','stock','tree','net','pen','receipt'):
        parser.add_argument(name,type=Path)
    link(**{k:v.resolve() for k,v in vars(parser.parse_args()).items()})
