#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare optional offline desktop delivery from one trusted B13 loans installer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
FILES = HERE.parent
MENU = FILES.parent
ROOT = MENU.parents[1]
PREP = runpy.run_path(str(ROOT/'tools/prepare-kit.py'))
EXCHANGE = runpy.run_path(str(MENU/'rec-files.py'))
ONBOARD = runpy.run_path(str(HERE/'kit.py'))
PANEL = runpy.run_path(str(MENU/'package-pair.py'))
sha = PREP['sha']


def build(base, station, ui, dest):
    dest = dest.absolute()
    if (dest.resolve()!=dest or ROOT/'out' not in dest.parents or os.path.lexists(dest)
            or any(p.resolve() in dest.parents for p in (base,station,ui))):
        raise ValueError('use a fresh, separate output directory under out/')
    # Reuse the installer's integrity checks. Do not run tools from the input kit.
    revision = PREP['verify'](base)
    if (json.loads((base/'kernel/kernel.json').read_text()).get('memory_profile')!='fki-loans-v1'
            or (base/'Yudi-Save.zip').exists()):
        raise ValueError('need B13 loans with the integrated Finder client')
    plain = EXCHANGE['verify'](base)
    ONBOARD['verify'](base)
    if (EXCHANGE['has_client'](plain['finder']) or
            sha(base/'rec-radio/station/RUN.sha256')!=sha(station/'RUN.sha256')):
        raise ValueError('expected the ordinary Finder kit and its matching station')
    zip_hash = hashlib.sha256(EXCHANGE['finder'](ui)).hexdigest()
    original = sha(base/'SHA256SUMS')
    # Keep the build inputs at their final paths so their receipts remain valid.
    # The installer is published only after checking every staged member.
    dest.mkdir(mode=0o700,parents=True)
    for script,args in [('build-pick.sh',[station,dest/'pick']),
                        ('first/build.sh',[station,dest/'pick',dest/'first',ui])]:
        subprocess.run(['bash',FILES/script,*args],cwd=ROOT,check=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage = Path(tmp)/'installer'
        replace = {'rec','prepare.py','rec-files','rec-onboard','SHA256SUMS'}
        shutil.copytree(base,stage,ignore=lambda d,names: replace if Path(d)==base else set())
        shutil.copy2(ROOT/'tools/prepare-kit.py',stage/'prepare.py')
        PANEL['pack'](stage/'rec')
        EXCHANGE['export'](dest/'pick',stage,ui)
        ONBOARD['export'](dest/'first',stage)
        paired = EXCHANGE['verify'](stage)
        if paired!=dict(plain,finder=zip_hash):
            raise ValueError('station, controller or file service inputs changed')
        # Check copied members against the original table, not a new self-hash.
        if sha(base/'SHA256SUMS')!=original:
            raise ValueError('base installer changed during assembly')
        for row in (base/'SHA256SUMS').read_text().splitlines():
            digest, name = row.split('  ',1)
            if Path(name).parts[0] not in replace and sha(stage/name)!=digest:
                raise ValueError('unchanged dependency differs: '+name)
        with (stage/'SHA256SUMS').open('x') as out:
            for item in sorted(stage.rglob('*'),key=lambda p:p.as_posix()):
                if item==stage/'SHA256SUMS' or item.is_dir():
                    continue
                if not stat.S_ISREG(item.lstat().st_mode):
                    raise ValueError('unexpected installer member')
                print(sha(item),'./'+item.relative_to(stage).as_posix(),sep='  ',file=out)
        if PREP['verify'](stage)!=revision:
            raise ValueError('changed installer base')
        receipt = dict(base=original,revision=revision,installer=sha(stage/'SHA256SUMS'),
                       archive=zip_hash,controller=sha(stage/'rec-onboard/yudi-file-first'),
                       ui=sha(ui/'ui.json'),station=sha(station/'RUN.sha256'))
        (dest/'delivery.json').write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
        target = dest/'installer'
        if os.path.lexists(target):
            raise ValueError('installer output exists')
        stage.rename(target)
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('base','station','ui','dest'):
        parser.add_argument(name,type=Path)
    a=parser.parse_args()
    print(json.dumps(build(a.base.resolve(strict=True),a.station.resolve(strict=True),
                           a.ui.resolve(strict=True),a.dest),sort_keys=True))
