#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a separate pen rebind candidate over the accepted input-day sources."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = runpy.run_path(str(HERE.parent/'input-day/stage.py'))
PANEL, FLAGS, digest, require = (BASE[k] for k in ('PANEL','FLAGS','digest','require'))
BEFORE = '7e3a5d7ce8ac8176cdcc22a3b00ec065488b4ddd25dde1a45e3caabf92afbd7b'
HEADERS = {
    'tools/boot-native/pen-evdev.h': '20365539fe8ab5bd19b64e6d6ca5886a0e1e5b4c031a55834a891e932eab126b',
    'tools/boot-native/input-resume.h': 'bfb4ea92fb153c1aca61dd339d25e2d26572d587790d51d53d62fa027c089255',
}


def stage(tree):
    record = BASE['stage'](tree)
    require(record['projected'] == HEADERS, 'prior input drift')
    patch = HERE/'pen-rebind.patch'
    sp.run(['patch','-s','--batch','--forward','-p1','--fuzz=0','-i',patch],cwd=tree,check=True)
    require(digest(tree/BASE['N']/'native.c') == record['native'], 'display source drift')
    for path in (Path(__file__).resolve(), patch):
        record['inputs'][str(path.relative_to(ROOT))] = digest(path)
    record['projected'] = {k:digest(tree/k) for k in HEADERS}
    require(all(record['projected'][k] != v for k,v in HEADERS.items()),'incomplete patch')
    return record


def build(out, reference=None):
    require(not out.is_symlink() and not out.exists(), 'use a new directory')
    out = out.resolve()
    require(ROOT/'out' in out.parents,'keep outputs under out/')
    out.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with TemporaryDirectory(dir=out.parent) as work:
        tree = Path(work)
        record = stage(tree)
        if reference:
            require(digest(reference)==BEFORE,'reference is not the accepted pen binary')
        sp.run(['bash',BASE['N']/'build.sh',tree/'bin'],cwd=tree,check=True,
               env=dict(os.environ,TMPDIR=work,LC_ALL='C.UTF-8',LANGUAGE='C',**FLAGS),stdout=sp.DEVNULL)
        binary = tree/'bin'/PANEL
        current = digest(binary)
        require(current!=BEFORE and b'YUDI_REC_ACCESSIBILITY=1' in binary.read_bytes(),'wrong output')
        require(all(digest(ROOT/p)==v for p,v in record['inputs'].items()),'concurrent source drift')
        record.update(schema='rec-pen-rebind-v1', flags=FLAGS, sha256=current, previous=BEFORE,
                      reference_checked=bool(reference), paired=False, installed=False)
        (tree/'bin/rebind.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
        binary.parent.rename(out)
        print(current,out/PANEL)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--reference',type=Path,help='optional read-only 7e3a5d7c native display')
    args=parser.parse_args()
    build(args.output,args.reference)
