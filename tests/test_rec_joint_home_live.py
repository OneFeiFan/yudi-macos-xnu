#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Simulate e7 -> guarded REC -> e7, no device and no writable block device."""
from pathlib import Path
import hashlib
import json
import os
import runpy
import sys
import tarfile
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
KIT = runpy.run_path(str(HERE/'test_rec_session_kit.py'))
HOME = runpy.run_path(str(ROOT/'tools/boot-menu/joint-day/home/menu.py'))
SAME = HOME['DAY']['RAM']
OLD = ROOT/'out/rec-joint-day-1228/session'
OUT = ROOT/'out/rec-home-1228'


def payload(path, digest):
    archive, = (path/'prepared').glob('kit-*.tar.gz')
    assert KIT['P']['sha'](archive)==digest
    with tarfile.open(archive) as tg:
        files = {}
        for item in tg:
            if item.isdir():
                continue
            assert item.isfile() and item.name not in files
            files[item.name] = hashlib.sha256(tg.extractfile(item).read()).hexdigest()
        return files


def check(target):
    spec = json.loads((target/'build.json').read_text())
    assert spec['recovery']==HOME['IMAGE'] and spec['selector']==HOME['SELECTOR']
    assert spec['launcher']!=SAME['LAUNCHER']
    assert spec['ramdisk']['system/bin/yudi-native-display']==HOME['PEN']
    assert spec['ramdisk']['system/bin/recovery']==HOME['RECOVERY']
    assert spec['ramdisk']['system/bin/yudi-files/Yudi-Exchange.zip']==HOME['DAY']['ASSISTANT']
    assert spec['ramdisk']['system/bin/yudi-files/yudi-file-first']==runpy.run_path(
        str(ROOT/'tools/boot-menu/joint-day/files.py'))['CONTINUITY_CONTROLLER']
    before, after = payload(OLD,SAME['KIT']),payload(target,spec['archive'])
    assert len(after)==82 and before.keys()==after.keys()
    delta = {k for k in before if before[k]!=after[k]}
    assert delta=={'./'+k for k in ('REC-INPUT.json','REC-INPUT.sha256','sha256.installed','start.sh')}
    print('preserved all 78 runtime payloads and the previous host memory policy',flush=True)
    with TemporaryDirectory(dir=OUT/'tmp') as d:
        KIT['simulate'](Path(d),target,previous_pair=(OLD,SAME['LAUNCHER'],HOME['DAY']['REC']))


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    os.umask(0o077)
    (OUT/'tmp').mkdir(parents=True,exist_ok=True)
    check(Path(sys.argv[1]).resolve() if len(sys.argv)==2 else OUT/'candidate')
