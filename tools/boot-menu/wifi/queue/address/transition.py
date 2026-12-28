#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the 26B123 private endpoint with the channel desktop."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'channels/transition.py'))
BASE=PRIOR['BASE']
RAM=PRIOR['RAM']
OLD, NOW=PRIOR['NEW'], PRIOR['NEXT']
NEXT=RAM['ADDRESS']
NEW='04212ce7ad6f053724d1d1b62aa67c7d27994d3adb0ab1f55bcf8a988b97db55'
ARCHIVE=RAM['ARCHIVES'][NEXT]
KC='61eb1de1f5909acaa78815417fd62737b2002c482ce5db3b1b1bb79c77e9b78b'
BEFORE='60eff30c871a76b158abb7e253318b0b7f40ccf0d498bae6c8ad6dd8744a0755'
require=PRIOR['require']


def script():
    raw=PRIOR['script']()
    require(sha256(raw).hexdigest()=='6aac3b54d4cad636e999ff794aac5ccdf22d87900d56ac5b464094bd886fd1a3',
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
        ('restore a0c2 selection','restore 0df7 selection',1)):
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
