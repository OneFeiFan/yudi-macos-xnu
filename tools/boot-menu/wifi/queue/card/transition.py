#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the 26B123 capability candidate with the verified wireless desktop."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'media/transition.py'))
BASE=PRIOR['BASE']
RAM=PRIOR['RAM']
OLD, NOW=PRIOR['NEW'], PRIOR['NEXT']
NEXT=RAM['CARD']
NEW='7e005733cc766c46e09e06616e16ad57c907d4552c45283b5888c4356fa05428'
ARCHIVE=RAM['ARCHIVES'][NEXT]
KC='590cf5c5ae90db33b41192a3eba04890f7180ad758bae82a8141ddf15b197bf5'
BEFORE='676ff48cf3978ae05de9344829f5aacfcda5659973017f2a0373d8c4bb7c6302'
require=PRIOR['require']


def script():
    raw=PRIOR['script']()
    require(sha256(raw).hexdigest()=='404926cf6ea231e5a0b345a4a302504d1b0cb8db10350d3ecd20af4c676ee3cc',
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
        ('restore c16a selection','restore f640 selection',1)):
        require(data.count(old)==count,'unknown maintenance field '+old)
        data=data.replace(old,new)
    return data.encode()


def write(dest):
    require(HERE.parents[4]/'out' in dest.parents,'expected local private output')
    service = PRIOR['PRIOR']
    generate = FunctionType(service['write'].__code__,dict(service,KC=KC,NEXT=NEXT,NEW=NEW,ARCHIVE=ARCHIVE,
                                                         OLD=OLD,NOW=NOW,script=script))
    generate(dest)


if __name__=='__main__':
    write(Path(sys.argv[1]).resolve(strict=True))
