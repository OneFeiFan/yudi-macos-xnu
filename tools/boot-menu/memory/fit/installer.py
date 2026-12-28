#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Derive an offline test installer only from a reviewed kernel/module pair."""
from pathlib import Path
import argparse
import json
import runpy
import shutil
import tempfile

HERE=Path(__file__).resolve().parent
BUILD=runpy.run_path(str(HERE/'module.py'))
PAIR=BUILD['EXT']['PAIR']
WLAN=PAIR['WLAN']
RADIO=WLAN['RADIO']
OUT=BUILD['OUT'].resolve()
sha=BUILD['sha']
check=BUILD['check']
CONTROL='48189694660a7a2c28b96e3addc8d9c90b1944ba13e250829d750260885a2389'
VERSIONS='modules/Module.symvers'
HOST='rec-radio/modules/host.json'
RAD='rec-radio/radio.json'
WRITER=PAIR['WRITER']


def installer(kit,ack,driver,dest):
    check(dest.is_relative_to(OUT) and not dest.exists() and kit not in dest.parents,
          'new out/ directory required')
    check(sha(kit/'SHA256SUMS')==CONTROL, 'wrong base kit')
    PAIR['check'](kit)
    receipt=json.loads((driver/'fit-module.json').read_text())
    host=BUILD['paired'](ack,kit/VERSIONS)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        scratch=Path(tmp)
        check(receipt['host']==host and receipt['installed'] is False and
              receipt['builder']==sha(HERE/'module.py') and
              receipt['module']==sha(driver/'xnu.ko') and
              receipt['control']==sha(kit/WRITER) and
              receipt['inputs']==BUILD['PROJ']['project'](scratch/'header'),
              'wrong input, module or kernel')
        n=BUILD['verify'](kit/WRITER,driver/'xnu.ko',host['crc'],scratch)
        check(receipt['versions']==n,'wrong number of versions')
        out=scratch/'installer'
        shutil.copytree(kit,out,symlinks=True)
        shutil.copyfile(ack/'out/common/Module.symvers',out/VERSIONS)
        shutil.copyfile(driver/'xnu.ko',out/WRITER)
        first=json.loads((out/PAIR['ONBOARD']).read_text())['inputs']
        for name,record in (
            (HOST,lambda: RADIO['host_proof'](out/'rec-radio/modules',out/'modules')),
            (RAD,lambda: RADIO['receipt'](out/'rec-radio',out)),
            (PAIR['ROUTE'],lambda: WLAN['record'](out/'rec-wlan',out)),
            (PAIR['EXCHANGE'],lambda: PAIR['FILES']['record'](out,out/'rec-files')),
            (PAIR['ONBOARD'],lambda: PAIR['FIRST']['record'](out,out/'rec-onboard',first))):
            (out/name).write_text(json.dumps(record(),sort_keys=True,indent=2)+'\n')
        members=[]
        changes=set()
        for line in (kit/'SHA256SUMS').read_text().splitlines():
            digest,member=line.split('  ',1)
            new=sha(out/member)
            if digest!=new:
                changes.add(str(Path(member)))
            members.append(new+'  '+member+'\n')
        check(changes=={VERSIONS,HOST,RAD,PAIR['ROUTE'],PAIR['EXCHANGE'],PAIR['ONBOARD'],WRITER},
              'unexpected installer delta '+repr(changes))
        (out/'SHA256SUMS').write_text(''.join(members))
        PAIR['check'](out)
        RADIO['verify'](out/'rec-radio',out)
        RADIO['publish'](out,dest)
    print(json.dumps(dict(image=host['image'],module=receipt['module'],
                          installer=sha(dest/'SHA256SUMS'),changes=sorted(changes),
                          offline_only=True),indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('kit','ack','driver','dest'):
        p.add_argument(key,type=Path)
    installer(*(v.resolve() for v in vars(p.parse_args()).values()))
