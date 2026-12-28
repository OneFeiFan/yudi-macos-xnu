#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Relink only the wireless station and repeat the same paired-KC audits."""
from pathlib import Path
from types import FunctionType
import runpy
import sys

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'address/link.py'))
BASE=PRIOR['BASE']


def inputs():
    return {**PRIOR['inputs'](), **{'segments/'+n: BASE['sha'](HERE/n)
            for n in ('link.py','stage.py','segments.inc','audit.py')}}


link=FunctionType(BASE['link'].__code__, dict(BASE,HERE=HERE,CARD=PRIOR,inputs=inputs,
    PREVIOUS_KC='61eb1de1f5909acaa78815417fd62737b2002c482ce5db3b1b1bb79c77e9b78b',
    PREVIOUS_MENU='323f8ed757da4885d86a1bb63ecfdb735465ac47599dd11aa608e10345488dc5'))


if __name__=='__main__':
    if len(sys.argv)!=12 or Path(sys.argv[-1]).is_symlink():
        raise SystemExit('link.py kit stock tree net pen route power control app previous output')
    link(*(Path(p).resolve() for p in sys.argv[1:]))
