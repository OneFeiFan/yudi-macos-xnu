#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the 26B123 segmented scan request with the private-address desktop."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'address/transition.py'))
BASE=PRIOR['BASE']
RAM=PRIOR['RAM']
OLD, NOW=PRIOR['NEW'], PRIOR['NEXT']
NEXT=RAM['SEGMENTS']
NEW='bbb7551d49553f4cfdae5707a902a44a3b0edafcd368b6572c3c74ebd24a7c34'
ARCHIVE=RAM['ARCHIVES'][NEXT]
KC='8adfdacf08a44d597a889d8ce2a34d23e4ea4022985ca1ee382f40838533427a'
BEFORE='2612b0f5114735021f0c5a14f12d259abb6d1544927acf7465b92ead78b3e76d'
require=PRIOR['require']


def script():
    raw=PRIOR['script']()
    require(sha256(raw).hexdigest()=='81f8f7ce71f6323110d6ab2dddcce6b89004a4b0fb819338e34acd1bdfdfa368',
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
        ('restore 0df7 selection','restore beae selection',1)):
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
