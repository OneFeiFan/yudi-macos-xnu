#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Stage the single-report keyboard fix over the paired wake + shortcut build."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
RESUME=runpy.run_path(str(HERE.parent/'input-resume/build.py'))
digest=RESUME['digest']
HEADER=Path('tools/boot-native/keyboard-input.h')
BEFORE='89f11e50a3348bf694ac1bc7cd8e5fb7d3e1e82fb17cde06deb884fa10a3c8d3'
ORIGINAL='574de2f953d3aef5b52fb9effaae5d08aafb6327dbf6930013431283ef39f776'
FLAGS=dict(YUDI_REC_KEYBOARD='1',YUDI_REC_PEN='1',YUDI_REC_ACCESSIBILITY='1',YUDI_REC_AUDIO='0')


def stage(tree):
    record=RESUME['stage'](tree)
    if digest(tree/HEADER)!=BEFORE:
        raise ValueError('keyboard source changed; rebase the shortcut patch first')
    for path in (HERE/'stage.py',HERE/'chord.patch'):
        record['inputs'][str(path.relative_to(ROOT))]=digest(path)
    with (HERE/'chord.patch').open('rb') as f:
        subprocess.run(['patch','--batch','--forward','-s','-p1','-F0'],cwd=tree,stdin=f,check=True)
    record['keyboard_input']=digest(tree/HEADER)
    if record['keyboard_input']==BEFORE:
        raise ValueError('expected changed keyboard header')
    return record


def build(out):
    if ROOT/'out' not in out.parents or out.exists() or out.is_symlink():
        raise ValueError('use a fresh output directory under out/')
    out.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as scratch:
        tmp=Path(scratch)
        tree=tmp/'tree'
        record=stage(tree)
        directory=tmp/'bin'
        subprocess.run(['bash','tools/boot-native/build.sh',directory],cwd=tree,check=True,
                       env=dict(os.environ,TMPDIR=scratch,**FLAGS),stdout=subprocess.DEVNULL)
        binary=directory/'yudi-native-display'
        if b'YUDI_REC_ACCESSIBILITY=1' not in binary.read_bytes() or digest(binary)==ORIGINAL:
            raise ValueError('unexpected input executable')
        record.update(flags=FLAGS,sha256=digest(binary),previous=ORIGINAL)
        (directory/'keyboard-day.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
        directory.rename(out)
        print('AArch64 panel',record['sha256'],'keyboard input',record['keyboard_input'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output',type=Path)
    build(cli.parse_args().output.resolve())
