#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the optional foreground controller and project the existing REC owner."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
D=HERE.relative_to(ROOT)
COMMON=Path('vendor/anland/common')
SHELL=D.parents[1]/'yudi-recovery.sh'
N=Path('tools/boot-native')
BASE='e7e19d2d8c037d0fcde47a4bd88ec4f12ac823924f518dfa1c80219bd67f8736'


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def stage(w):
    inputs=[D/n for n in ('local.c','local.h','build.py','owner.patch')]
    inputs+=[D.parent/'route.h',SHELL,N/'audio-alsa.h',N/'audio-playback.h']
    inputs+=[COMMON/n for n in ('protocol.h','socket_utils.h','socket_utils.c')]
    for path in inputs:
        (w/path).parent.mkdir(parents=True,exist_ok=True)
        copy2(ROOT/path,w/path)
    record={str(path):digest(w/path) for path in inputs}
    if record[str(SHELL)]!=BASE:
        raise ValueError('review changed REC owner before refreshing projection')
    with (w/D/'owner.patch').open('rb') as f:
        sp.run(['patch','--batch','--forward','-s','-p1','-F0'],stdin=f,cwd=w,check=True)
    sp.run(['sh','-n',SHELL],cwd=w,check=True)
    return dict(inputs=record,script=digest(w/SHELL),source=digest(w/D/'local.c'))


def build(out):
    out=out.resolve()
    if out.exists() or ROOT/'out' not in out.parents:
        raise ValueError('use a new directory under out/')
    out.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    with TemporaryDirectory(dir=out.parent) as td:
        w=Path(td)
        receipt=stage(w)
        result=w/'result'
        result.mkdir(mode=0o700)
        flags=['-Wall','-Wextra','-Werror','-std=gnu11','-O2','-fstack-protector-strong',
               '-ffunction-sections','-fdata-sections','-I'+str(COMMON)]
        objs=[]
        for src in (D/'local.c',COMMON/'socket_utils.c'):
            objs.append(src.with_suffix('.o').name)
            sp.run(['aarch64-linux-gnu-gcc',*flags,'-c',src,'-o',objs[-1]],cwd=w,check=True)
        archive=result/'libyudi-audio-launch.a'
        sp.run(['aarch64-linux-gnu-ar','rcsD',archive,*objs],cwd=w,check=True)
        syms=sp.check_output(['aarch64-linux-gnu-nm','--defined-only',archive],text=True).split()
        for tag in ('al_grant','al_list','al_start','al_choose','al_off','al_close','al_step','al_timeout','al_fd'):
            if tag not in syms:
                raise ValueError('missing API '+tag)
        # Standalone link probe only. Never executes or installs the controller.
        sp.run(['aarch64-linux-gnu-gcc','-static','-Wl,-z,noexecstack','-x','c','-',
                '-x','none',archive,'-Wl,-u,al_start','-o','linkcheck'],cwd=w,check=True,
               input=b'int main(void){return 0;}\n')
        hdr=sp.check_output(['aarch64-linux-gnu-readelf','-h','linkcheck'],cwd=w,text=True)
        if 'AArch64' not in hdr:
            raise ValueError('unexpected architecture')
        copy2(w/SHELL,result/'yudi-recovery-audio.sh')
        copy2(w/D/'local.h',result/'local.h')
        receipt.update(files={p.name:digest(p) for p in result.iterdir()},flags=flags,
                       link_check='AArch64 Linux static',stage='offline only, no installation')
        if any(digest(ROOT/name)!=val for name,val in receipt['inputs'].items()):
            raise ValueError('changed during compilation')
        (result/'launch.json').write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
        result.rename(out)
        print(receipt['link_check'],receipt['files'])


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output',type=Path)
    build(ap.parse_args().output)
