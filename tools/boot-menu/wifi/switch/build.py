#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile only the isolated switch station, leaving installed candidates intact."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
OUT=ROOT/'out/rec-wifi-switch'


def build(station,receipt):
    if OUT not in receipt.parents or receipt.exists():
        raise ValueError('use a new receipt under out/rec-wifi-switch')
    receipt.parent.mkdir(parents=True,exist_ok=True)
    lease=runpy.run_path(str(HERE.parent/'lease/stage.py'))
    stage=runpy.run_path(str(HERE/'stage.py'))['stage']
    sha=lease['sha']
    with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
        work=Path(tmp)
        folder=stage(work/'tree')
        elf,_=lease['compile_station'](work,station,folder)
        symbols=subprocess.check_output(['aarch64-linux-gnu-readelf','-hsW',elf],text=True)
        if not all(s in symbols for s in ('AArch64','yw_pair','yw_reap_selection')) or b'YWA2' not in elf.read_bytes():
            raise ValueError('missing second approval or wrong architecture')
        result=dict(elf=sha(elf),arch='AArch64',installed=False,
            source={n:sha(HERE/n) for n in ('build.py','stage.py','switch.inc')},
            overlay={n:sha(folder/n) for n in ('scan-run.inc','permit.inc','leave-producer.inc',
                                              'supervisor.inc','yudi-approve.hpp')})
        with receipt.open('x') as f:
            print(json.dumps(result,sort_keys=True,indent=2),file=f)
        print('WPA station linked',result['elf'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('station',type=Path)
    cli.add_argument('receipt',type=Path)
    a=cli.parse_args()
    build(a.station.resolve(),a.receipt.resolve())
