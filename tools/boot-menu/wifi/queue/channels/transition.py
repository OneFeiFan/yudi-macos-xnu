#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the 26B123 channel candidate with the verified capability desktop."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'card/transition.py'))
BASE=PRIOR['BASE']
RAM=PRIOR['RAM']
OLD, NOW=PRIOR['NEW'], PRIOR['NEXT']
NEXT=RAM['CHANNELS']
NEW='a0623c06c7c8ee75a74c49dafc99e6ac321486637e1237edd0406af6717c9d19'
ARCHIVE=RAM['ARCHIVES'][NEXT]
KC='e53478e28bbe6921b26a94f275a0a41b357beb9840a12b009a4f8717562285e5'
BEFORE='33c090a5881885983476bc7bc7fcf04bd230c086faefab73edc378722fb37d73'
require=PRIOR['require']


def script():
    raw=PRIOR['script']()
    require(sha256(raw).hexdigest()=='7bed0a211755c1abd93caf5e819153d82e157d4e5b53d173871ce917a53c88f8',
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
        ('restore f640 selection','restore a0c2 selection',1)):
        require(data.count(old)==count,'unknown maintenance field '+old)
        data=data.replace(old,new)
    return data.encode()


def write(dest):
    require(HERE.parents[4]/'out' in dest.parents,'expected local private output')
    service = runpy.run_path(str(HERE.parent/'bsd/transition.py'))
    generate = FunctionType(service['write'].__code__,dict(service,KC=KC,NEXT=NEXT,NEW=NEW,ARCHIVE=ARCHIVE,
                                                         OLD=OLD,NOW=NOW,script=script))
    generate(dest)


if __name__=='__main__':
    write(Path(sys.argv[1]).resolve(strict=True))
