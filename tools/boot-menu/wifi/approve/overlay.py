#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Regenerate the OrangeFox opt-in page in a checked FILE-9 menu only."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

HERE=Path(__file__).resolve().parent
MENU='wifi-menu.patch'
HEADER='gui/yudi-approve.hpp'


COMBINED='combined-menu.patch'

ONBOARD='onboard-menu.patch'

def apply(root, combined=False, onboard=False):
    if onboard and not combined:
        raise ValueError("first-use menu requires the joint menu")
    patch=root/MENU
    runpy.run_path(str(HERE/'menu/stage.py'))['menu'](root,patch)
    subprocess.run(['git','apply','--no-index','--whitespace=error',patch.absolute()],
                   env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(root.parent.absolute())),
                   cwd=root,check=True)
    with (root/HEADER).open('xb') as dst:
        dst.write((HERE/'yudi-approve.hpp').read_bytes())
    if combined:
        patches=[(COMBINED,HERE/'combined/stage.py')]
        if onboard:
            patches.append((ONBOARD,HERE.parents[1]/'files/onboard/stage.py'))
    else:
        patches=[]
    for name,script in patches:
        extra=root/name
        runpy.run_path(str(script))['menu'](root,extra)
        subprocess.run(['git','apply','--no-index','--whitespace=error',extra.absolute()],
                       env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(root.parent.absolute())),
                       cwd=root,check=True)


if __name__=='__main__':
    flag=os.environ.get("YUDI_REC_JOINT_MENU","0")
    if flag not in ("0","1"):
        raise ValueError("invalid joint choice option")
    first=os.environ.get("YUDI_REC_ONBOARD","0")
    if first not in ("0","1"):
        raise ValueError("invalid first-use option")
    apply(Path(sys.argv[1]).resolve(strict=True), flag=="1", first=="1")
