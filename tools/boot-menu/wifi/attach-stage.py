#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Layer the WIFI-9 experiment on a disposable WIFI-8 source projection."""
from pathlib import Path
import argparse
import hashlib
import runpy
import subprocess

HERE=Path(__file__).resolve().parent
BASE={
    'controller-abi.py':'fd8aa7066326c6ff00a5730b30092bbe265d79a96634b5f84b293288ed4080cd',
    'controller-probe.cpp':'84581bb2cde6a5cae36fca854985726a88337657d92236c1eded14a7f73861fa',
    'station-probe.cpp':'531413ab83a13dd1ada62f3ba61ea556c66ba213b7e28ce79089c1dbbf355217',
    'skywalk-workloop.inc':'a0611669657bf67cd4b40add64e31853f6189f1235a94fc9098315ef13c78970',
    'wifi-interface.inc':'2b0e86614fe1309cfe65f1261f5f2893961bc0a48393adf01013212a99f422d0',
}

def stage(output):
    folder=runpy.run_path(str(HERE/'leave-stage.py'))['stage'](output)
    for name,sha in BASE.items():
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=sha:
            raise ValueError('unexpected WIFI-8 projection '+name)
    subprocess.run(['patch','-p1','--batch','--fuzz=0','--forward','--no-backup-if-mismatch',
                    '-i',HERE/'attach.patch'],cwd=output,check=True)
    return folder

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    print(stage(parser.parse_args().output))
