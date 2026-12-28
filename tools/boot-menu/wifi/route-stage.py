#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Layer the WIFI-10 experiment on a disposable WIFI-9 source projection."""
from pathlib import Path
import argparse
import hashlib
import runpy
import subprocess

HERE=Path(__file__).resolve().parent
BASE={
    'controller-abi.py':'36c9009ab6dbbc4f148ec7a7e73524eb2228850bccbffaf06d13d57d43bd1635',
    'net-handoff.patch':'452bd2592013d5b90ab2be24caa47bc2c312fb4baea8ebe54ee04b4dcf70d7d9',
    'net-handoff.inc':'01ebc6eb43e3ebb20d2356a318f5b677b378f462db70b52266f47157862521c4',
    'skywalk-port.inc':'b0442be084a394b29a5768860c135665106c10dc68278a3588c2590dbb65b6c1',
    'skywalk-workloop.inc':'de498ac4881b5edd22624b654a06bc0e62412d720242c25d05fd3d3f802118a8',
}

def stage(output):
    folder=runpy.run_path(str(HERE/'attach-stage.py'))['stage'](output)
    for name,sha in BASE.items():
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=sha:
            raise ValueError('unexpected WIFI-9 projection '+name)
    subprocess.run(['patch','-p1','--batch','--fuzz=0','--forward','--no-backup-if-mismatch',
                    '-i',HERE/'route.patch'],cwd=output,check=True)
    return folder

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    print(stage(parser.parse_args().output))
