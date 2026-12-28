#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Test the A-slot transaction with temporary ordinary files and no device."""
import runpy
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
T=runpy.run_path(str(ROOT/'tools/boot-menu/wifi/queue/bsd/transition.py'))
FIX=runpy.run_path(str(ROOT/'tests/test_rec_joint_home_service.py'))


def check(target):
    prior=ROOT/'out/rec-home-1228/candidate'
    env=FIX['replay'].__globals__
    env.update(API=T,old=T['NOW'],new=T['NEXT'])
    env['FIX']['OLD']=prior
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        FIX['replay'](Path(tmp),target,isolated=T['BASE']['NOW'])


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    check(Path(sys.argv[1]).resolve(strict=True))
