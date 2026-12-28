#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the Preboot kernel with the unchanged segmented-scan station."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRIOR=runpy.run_path(str(HERE.parent/'wifi/queue/segments/transition.py'))
BASE=PRIOR['BASE']
RAM=PRIOR['RAM']
OLD, NOW=PRIOR['NEW'], PRIOR['NEXT']
NEXT=RAM['PREBOOT']
NEW='47e839093de659b9e2403761fc5ac9b20f38c9493be103ea71863107d83fa98b'
ARCHIVE=RAM['ARCHIVES'][NEXT]
KC=runpy.run_path(str(HERE/'preboot-kit.py'))['KC']
BEFORE='c8dfdb7239bba9ea9b889d8ff721d28963c6e8958094e4e4f1f8dd703a444f26'
require=PRIOR['require']


def script():
    raw=PRIOR['script']()
    require(sha256(raw).hexdigest()=='64cf1cd1936cdad3c4879b5a34b12fb1108e7edfb3136a9d56e5fd86fd36e0e5',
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
        ('restore beae selection','restore 6eb4 selection',1)):
        require(data.count(old)==count,'unknown maintenance field '+old)
        data=data.replace(old,new)
    return data.encode()


def write(dest):
    require(HERE.parents[2]/'out' in dest.parents,'expected local private output')
    service = runpy.run_path(str(HERE.parent/'wifi/queue/bsd/transition.py'))
    generate = FunctionType(service['write'].__code__,dict(service,KC=KC,NEXT=NEXT,NEW=NEW,ARCHIVE=ARCHIVE,
                                                         OLD=OLD,NOW=NOW,script=script))
    generate(dest)


if __name__=='__main__':
    write(Path(sys.argv[1]).resolve(strict=True))
