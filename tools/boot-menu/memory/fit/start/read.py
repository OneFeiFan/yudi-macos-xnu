#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read one guarded FIT1 session. No access to a tablet, work disk or recovery keys."""
import argparse
import json
from pathlib import Path
import re
import runpy
import tarfile

HERE=Path(__file__).resolve().parent
K=runpy.run_path(str(HERE/'kit.py'))
FIT=runpy.run_path(str(HERE.parent/'read.py'))
BASE=FIT['BASE']
need=K['need']
LAUNCHER='69a5f3e261459940688a4c14fdbdcd1d12a617d276076036161881dc937df25d'
PROBE='869436dd2215144ca92b4b8747fd60c960636422294ddf94639cd27346d72bdf'


def profile(folder):
    record=json.loads((folder/'pair.json').read_text())
    need(record.get('schema')=='rec-fit-start-v1' and record.get('launcher')==LAUNCHER and
         record.get('module')==K['MODULE'] and record.get('boot')==K['BOOT'] and
         record.get('notes')==K['digest'](K['NOTES']) and record.get('verified_probe')==PROBE,
         'not the matched FIT1 release')
    kit=folder/'prepared'/('kit-'+LAUNCHER[:16]+'.tar.gz')
    m,files=K['LOCAL']['metadata'](kit,record['archive'],check_all=True)
    _,table=K['LOCAL']['verified_table'](m,LAUNCHER)
    for name in ('start.sh','sha256.installed'):
        files.pop(name)
    need(files==table and files['modules/xnu.ko']==K['MODULE'] and files['boot-probe.sh']==PROBE,
         'unexpected deployed inputs')
    return BASE['REC']['boot_profile'](kit)


def read(launch,kernel,layout,tag):
    keys=[row for row in launch.splitlines() if 'YUDI_FIT_PAIR' in row]
    need(len(keys)==1 and 'BOOT_PRECONDITION_FAILED' not in launch,'missing or duplicate FIT1 proof')
    m=re.fullmatch(r'YUDI_FIT_PAIR_OK slot=(_[ab]) kernel=([0-9a-f]{40}) boot=([0-9a-f]{16}) module=([0-9a-f]{16})',keys[0])
    need(m and m.groups()[1:]==(K['BUILD_ID'],K['BOOT'][:16],K['MODULE'][:16]),'wrong FIT1 runtime')
    need('BOOT_START ' in launch and 'FKI_BUDGET ' in launch and
         launch.index('BOOT_START ')<launch.index(keys[0])<launch.index('FKI_BUDGET '),
         'FIT1 proof out of sequence')
    need(tag and layout[1]==8,'need a named eight-core session')
    result=BASE['analyze'](launch,kernel,layout,tag,read_fill=FIT['read'])
    result['fit_pair']=dict(slot=m[1],kernel=K['BUILD_ID'],boot=K['BOOT'],module=K['MODULE'],
                            launcher=LAUNCHER)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('boot',type=Path)
    p.add_argument('kernel',type=Path)
    p.add_argument('release',type=Path)
    a=p.parse_args()
    try:
        tag=a.boot.name.removesuffix('.boot.log')
        need(a.boot.name==tag+'.boot.log' and a.kernel.name==tag+'.kernel.log',
             'preserve original session filenames')
        r=read(a.boot.read_text(),a.kernel.read_text(errors='replace'),profile(a.release),tag)
        print(json.dumps(r,indent=2))
        raise SystemExit(int(r['status']!='paired'))
    except (KeyError,OSError,ValueError,tarfile.TarError) as e:
        p.error(str(e))
