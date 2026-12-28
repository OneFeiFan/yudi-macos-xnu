#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate matched yudi A-slot maintenance files, without connecting to any device."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
BASE=runpy.run_path(str(HERE.parents[2]/'joint-day/home/transition.py'))
OLD=BASE['NEW']
NEW='0a98bb055ac1421e047a6896a2edcc7888ca6636c369923c1a55b1d1f5c77cfe'
NOW=BASE['NEXT']
NEXT='c16a96c61c7306e6a0d33ec4cff3bca9a9ef3af2b74e82f0efeec87194807c74'
BEFORE='c109135795d7d61272878eead7a6986164d48507e3ac106ff3aac2912619b67d'
ARCHIVE='22dc13de7c73d670d921c2a256602c14087f8cc7f503b03c48e105d59895e6b8'
KC='98ab5934c368bbf1e92595c4f9a7f08eb733196309bba51d9e740bdac95eb22d'
RAM=BASE['RAM']
require=BASE['require']
sha=BASE['POLICY']['digest']


def script():
    raw=BASE['script']()
    require(sha256(raw).hexdigest()=='0375db8b2939637212d6a0ca5c66e18c44206c64854fcc137722f6680ad5b5e9',
            'review earlier maintenance changes')
    data=raw.decode()
    # Retain the e7 isolation check. The current 6e4a -> e7 selection is valid.
    for old,new,count in (
        ('new='+OLD,'new='+NEW,1), ('old='+BASE['OLD'],'old='+OLD,1),
        ('after='+NOW,'after='+NEXT,1), ('before='+BASE['NOW'],'before='+NOW,1),
        ('previous='+BASE['BEFORE'],'previous='+BEFORE,1),
        ('releases/kit-'+NOW[:16], 'releases/kit-'+NEXT[:16],2),
        ('releases/kit-'+BASE['NOW'][:16], 'releases/kit-'+NOW[:16],2),
        ('.yudi-home-'+NOW[:8],'.yudi-home-'+NEXT[:8],1),
        ('install-'+NOW[:8],'install-'+NEXT[:8],1),
        ('restore-'+BASE['OLD'][:8],'restore-'+OLD[:8],3),
        ('restore e7 selection','restore 6e4a selection',1)):
        require(data.count(old)==count,'unknown maintenance field '+old)
        data=data.replace(old,new)
    return data.encode()


def write(dest):
    prepared=dest/'prepared'
    archive,=prepared.glob('kit-*.tar.gz')
    require(sha(archive)==ARCHIVE and sha(dest/'image/recovery.img')==NEW and
            sha(prepared/'select-kit.sh')==BASE['POLICY']['SELECTOR'] and
            (prepared/'candidate.conf').read_text()=='revision=kit-'+NEXT[:16]+'\nlauncher_sha256='+NEXT+'\n',
            'not the paired cold-attachment release')
    report=json.loads((dest/'build.json').read_bytes())
    require(report['schema']=='joint-bsd-v1' and report['kc']==KC and report['launcher']==NEXT and
            report['archive']==ARCHIVE and report['recovery']==NEW,'release report mismatch')
    require(RAM['verify'](archive,launcher=NEXT)==NEXT,'RAM policy drift')
    files={'recovery-a.sh':script(),'ram.sh':RAM['generate'](launcher=NEXT).encode()}
    for contents in files.values():
        subprocess.run(['sh','-n'],input=contents,check=True)
    sums=''.join(sha256(v).hexdigest()+'  '+k+'\n' for k,v in sorted(files.items()))
    files['SHA256SUMS']=sums.encode()
    with TemporaryDirectory(dir=dest) as tmp:
        root=Path(tmp)/'service'
        root.mkdir(mode=0o700)
        for name,contents in files.items():
            (root/name).write_bytes(contents)
        require(not (dest/'service').exists(),'service already exists')
        root.rename(dest/'service')
    print('verified transition',NOW[:8],NEXT[:8],OLD[:8],NEW[:8])


if __name__=='__main__':
    dest=Path(sys.argv[1]).resolve(strict=True)
    require(HERE.parents[4]/'out' in dest.parents,'expected local private output')
    write(dest)
