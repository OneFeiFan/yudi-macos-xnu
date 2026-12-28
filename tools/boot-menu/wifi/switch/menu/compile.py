#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile only the four changed OrangeFox UI objects with the original target flags."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
BOOT=HERE.parents[2]
ROOT=BOOT.parents[1]
BASE=runpy.run_path(str(BOOT/'audio-work/menu/compile.py'))
sha=BASE['digest']


def check(original,menu,receipt):
    if ROOT/'out' not in receipt.parents or receipt.exists():
        raise ValueError('use a fresh receipt in out/')
    old=Path((original/'source').read_text().strip()).resolve()
    spec=json.loads((menu/'switch.json').read_text())
    if any(sha(menu/f)!=digest for f,digest in spec['files'].items()):
        raise ValueError('review modified projection')
    cmd,flags=BASE['compiler'](original)
    clang=old/cmd
    directory=Path('bootable/recovery')
    inputs={f:menu/f for f in spec['files'] if f.endswith(('.cpp','.hpp'))}
    base=[s for s in flags if s not in ('-flto=thin','-fsplit-lto-unit')]+['-g0']
    receipt.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
        work=Path(tmp)
        vfs=work/'view.json'
        vfs.write_text(json.dumps({'version':0,'use-external-names':False,'roots':[
            {'type':'file','name':str(old/directory/f),'external-contents':str(p)}
            for f,p in inputs.items()]}))
        env=dict(os.environ,TMPDIR=tmp)
        objects=[]
        for f in ('gui.cpp','action.cpp','pages.cpp','text.cpp'):
            target=work/(Path(f).stem+'.o')
            subprocess.run([clang/'clang++','-ivfsoverlay',vfs,'-ffile-prefix-map='+str(old)+'=.',
                            '-fdebug-compilation-dir=.',*base,'-c',directory/'gui'/f,'-o',target],
                           cwd=old,env=env,check=True)
            objects.append(target)
            print(f,sha(target),flush=True)
        partial=work/'menu.o'
        subprocess.run([clang/'ld.lld','-r',*objects,'-o',partial],env=env,check=True)
        symbols=subprocess.check_output([clang/'llvm-nm',partial],text=True)
        if not any(' T ' in line and 'yudi_switch_text' in line for line in symbols.splitlines()):
            raise ValueError('missing switch renderer')
        if any(' U ' in line and 'yudi_switch_' in line for line in symbols.splitlines()):
            raise ValueError('unresolved switch handler')
        raw=partial.read_bytes()
        if any(key not in raw for key in (b'YWA2 ',b'switch-check',b'switch-run',b'switch_confirm')):
            raise ValueError('missing foreground approval operation')
        result=dict(inputs=sha(menu/'switch.json'),compiler=str(cmd),flags=base,
                    objects={p.name:sha(p) for p in objects},partial_link=sha(partial),deployed=False)
        with receipt.open('x') as out:
            print(json.dumps(result,indent=2),file=out)
        print('Android arm64 partial link',result['partial_link'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('original','menu','receipt'):
        parser.add_argument(name,type=Path)
    opts=parser.parse_args()
    check(opts.original.resolve(),opts.menu.resolve(),opts.receipt.resolve())
