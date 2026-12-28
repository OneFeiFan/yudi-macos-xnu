#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the 26B123 wireless-medium candidate with the verified BSD desktop."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'bsd/transition.py'))
BASE=PRIOR['BASE']
RAM=PRIOR['RAM']
OLD, NOW=PRIOR['NEW'], PRIOR['NEXT']
NEXT=RAM['MEDIA']
NEW='40b22255c11183f15e0e02157c27c1faa9223ff383a29c5afa23f7e5397fc57c'
ARCHIVE=RAM['ARCHIVES'][NEXT]
KC='c98763117a056c1a6e19e51e3b8d7dd0be001143addaccbc9b2a3257ad19d448'
BEFORE='6cdcdff643425d88199a157a6314aab2e5621c1d86faf82847b8a58ab6a7be99'
require=PRIOR['require']


def script():
    raw=PRIOR['script']()
    require(sha256(raw).hexdigest()=='cbdfd4e63b5bc64b5b02b8c4dbca9daa30df768ce8de1f2f54fcce5360b559df',
            'review the previous maintenance script')
    data=raw.decode()
    for old,new,count in (
        ('new='+OLD,'new='+NEW,1),('old='+PRIOR['OLD'],'old='+OLD,1),
        ('after='+NOW,'after='+NEXT,1),('before='+PRIOR['NOW'],'before='+NOW,1),
        ('previous='+PRIOR['BEFORE'],'previous='+BEFORE,1),
        ('releases/kit-'+NOW[:16], 'releases/kit-'+NEXT[:16],2),
        ('releases/kit-'+PRIOR['NOW'][:16], 'releases/kit-'+NOW[:16],2),
        ('.yudi-home-'+NOW[:8],'.yudi-home-'+NEXT[:8],1),
        ('install-'+NOW[:8],'install-'+NEXT[:8],1),
        ('restore-'+PRIOR['OLD'][:8],'restore-'+OLD[:8],3),
        ('restore 6e4a selection','restore c16a selection',1)):
        require(data.count(old)==count,'unknown maintenance field '+old)
        data=data.replace(old,new)
    return data.encode()


def write(dest):
    require(HERE.parents[4]/'out' in dest.parents,'expected local private output')
    generate = FunctionType(PRIOR['write'].__code__,dict(PRIOR,KC=KC,NEXT=NEXT,NEW=NEW,ARCHIVE=ARCHIVE,
                                                         OLD=OLD,NOW=NOW,script=script))
    generate(dest)


if __name__=='__main__':
    write(Path(sys.argv[1]).resolve(strict=True))
