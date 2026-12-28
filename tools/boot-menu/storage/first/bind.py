#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Associate the eight-member family installer with a specific eight-core build."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
from tempfile import TemporaryDirectory

PAIR = runpy.run_path(str(Path(__file__).with_name('pair.py')))
ROOT, PANEL, need = PAIR['ROOT'], PAIR['PANEL'], PAIR['need']
digest = PAIR['digest']
PAIR_SHA = '92ddcde91a0bf42d6b8455c3e2329900aba766c5e4057702a711837684747e5d'
IMAGE_SHA = '0f284a593340c9e977a556dfb7897b6a2af8224cba4d843fc1c8804b853b6a90'
MODULE = 'rec-wlan/xnu.ko'
ROUTE = 'rec-wlan/route-host.json'
FILES = 'rec-files/files.json'
FIRST = 'rec-onboard/onboard.json'
# Original launcher labels identify the local builds, not the replacement launchers.
BASES = {
    '1b570cd7': ('48189694660a7a2c28b96e3addc8d9c90b1944ba13e250829d750260885a2389',
                 '7a95182f3dcaf962b1c3c463b2076f73ae1543f0c56294442551185c3e65ee03'),
    'fd25f84d': ('15635d2183fc4cad581acfc67f341b55f97964757c47082ccfb6ad292093f3f1',
                 'c03b3c03e4c51d53fa5fa7acb0838d22390a95102d486c3ae6e1094a9fbcfe5e'),
    '4f7b4bfc': ('0bbb8c5ea6ea72de3c4efeb1b692e4ab30264a10f43f0e9ca516cca41b4cc385',
                 '0981d9a0b61ca7072f871b2fd1fe05317ba6aebdda6bf42d8ed8dea3014187b9')
}


def original(folder, label):
    table, module = BASES[label]
    need(digest(folder/'SHA256SUMS')==table and digest(folder/MODULE)==module,
         'wrong original installer or xnu.ko')
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](folder)


def bind(base, label, candidate, output):
    need(all(path.is_relative_to(ROOT/'out') and path.resolve()==path for path in (base,candidate,output))
         and not output.is_relative_to(base) and not output.is_relative_to(candidate) and
         not os.path.lexists(output) and output.parent.is_dir(), 'use a separate new output in out/')
    original(base,label)
    PAIR['check'](candidate,PAIR_SHA)
    with TemporaryDirectory(dir=output.parent) as tmp:
        kit=Path(tmp)/'installer'
        shutil.copytree(candidate/'installer',kit)
        old=PAIR['table'](kit,'SHA256SUMS')
        for name in (MODULE,ROUTE):
            shutil.copyfile(base/name,kit/name)
        menu=kit/PANEL
        files=runpy.run_path(str(menu/'rec-files.py'))
        onboard=runpy.run_path(str(menu/'files/onboard/kit.py'))
        a=json.loads((kit/FILES).read_bytes())
        b=json.loads((kit/FIRST).read_bytes())
        new_files=files['record'](kit,kit/'rec-files')
        need(new_files==dict(a,host=digest(kit/ROUTE)), 'unexpected exchange change')
        (kit/FILES).write_bytes(PAIR['encode'](new_files))
        first=onboard['record'](kit,kit/'rec-onboard',b['inputs'])
        need(first==dict(b,exchange=digest(kit/FILES)), 'unexpected controller change')
        (kit/FIRST).write_bytes(PAIR['encode'](first))
        result=PAIR['table'](kit,'SHA256SUMS')
        need(old.keys()==result.keys() and {k for k in old if old[k]!=result[k]}=={MODULE,ROUTE,FILES,FIRST}
             and result[MODULE]==BASES[label][1], 'unexpected installer delta')
        (kit/'SHA256SUMS').write_bytes(PAIR['manifest'](result))
        runpy.run_path(str(kit/'prepare.py'))['verify'](kit)
        files['verify'](kit)
        onboard['verify'](kit)
        need(not os.path.lexists(output),'destination occupied')
        kit.rename(output)
    print('YUDI_WATCH_BOUND',label,digest(output/'SHA256SUMS'),digest(output/MODULE))


if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('launcher',choices=BASES)
    p.add_argument('base',type=Path)
    p.add_argument('candidate',type=Path)
    p.add_argument('output',type=Path)
    a=p.parse_args()
    bind(a.base.absolute(),a.launcher,a.candidate.absolute(),a.output.absolute())
