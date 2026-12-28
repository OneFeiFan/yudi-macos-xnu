#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile the affected objects against the existing OrangeFox headers and flags."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import re
import shlex
import subprocess as sp
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[4]
GUI=Path('bootable/recovery/gui')


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def compiler(original):
    build=original/'objects/soong'
    read={}
    prefix='g.android.soong.cc.config.'
    with (build/'build.twrp_yudi.ninja').open() as f:
        for line in f:
            if line.startswith(prefix):
                k,_,v=line.rstrip('\n').partition(' = ')
                read[k]=v
            elif line.startswith('rule ') and read: break
    def expand(raw):
        for _ in range(8):
            if '${' not in raw: return raw
            raw=re.sub(r'\$\{([^}]+)\}',lambda m:read[m.group(1)],raw)
        raise ValueError('unresolved Soong variables')
    with (build/'build.twrp_yudi.6.ninja').open() as f:
        for line in f:
            if line.startswith('m.libfoxui_android_arm64_armv8-2a-dotprod_static.cFlags1 = '):
                args=shlex.split(expand(line.split(' = ',1)[1]))
                break
        else: raise ValueError('review updated libfoxui build flags')
    if 'aarch64-linux-android10000' not in args or '-std=gnu++20' not in args:
        raise ValueError('wrong libfoxui target')
    return Path(expand(read[prefix+'ClangBin'])),args


def compile_menu(original,menu,out):
    old=Path((original/'source').read_text().strip()).resolve()
    if out.exists() or ROOT/'out' not in out.parents or out.is_relative_to(menu):
        raise ValueError('use a fresh path under out/')
    meta=json.loads((menu/'audio-menu.json').read_text())
    if not (menu/'gui/Android.bp').is_file() or any(
            digest(menu/p)!=h for p,h in meta['files'].items()):
        raise ValueError('use a freshly projected menu with --android')
    cmd,flags=compiler(original)
    clang=old/cmd
    out.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as td:
        tmp=Path(td)
        result=tmp/'objects'
        result.mkdir()
        vfs=tmp/'vfs.json'
        vfs.write_text(json.dumps({'version':0,'use-external-names':False,'roots':[
            {'type':'file','name':str(old/GUI.parent/file),'external-contents':str(menu/file)}
            for file in meta['files'] if file.endswith(('.hpp','.cpp','.h','.c'))]}))
        args=['-ivfsoverlay',str(vfs),'-I'+str(menu/'gui/yudi-usb/vendor/anland/common'),
              '-ffile-prefix-map='+str(menu)+'=bootable/recovery',
              '-ffile-prefix-map='+str(old)+'=.','-fdebug-compilation-dir=.']
        # Preserve Soong's target, warnings and definitions. Skip ThinLTO to
        # enable an ordinary relocatable ELF symbol check on only these objects.
        base=[s for s in flags if s not in ('-flto=thin','-fsplit-lto-unit')]+['-g0']
        cc=[s for s in base if '/c++/' not in s and s not in (
            '-std=gnu++20','-frtti','-fvisibility-inlines-hidden','-D_LIBCPP_ENABLE_THREAD_SAFETY_ANNOTATIONS')]
        files=[GUI/f for f in ['gui.cpp','pages.cpp','text.cpp','action.cpp']]
        files+=[menu/'gui/yudi-usb'/f for f in ('tools/boot-menu/audio-work/launch/local.c',
                                               'vendor/anland/common/socket_utils.c')]
        objects=[]
        env=dict(os.environ,TMPDIR=td)
        for f in files:
            obj=tmp/(f.stem+'.o')
            cpp=f.suffix=='.cpp'
            tool=clang/('clang++' if cpp else 'clang')
            sp.run([tool,*args,*(base if cpp else cc+['-std=gnu11']),'-c',f,'-o',obj],
                   cwd=old,env=env,check=True)
            print(obj.name,digest(obj),flush=True)
            objects.append(obj)
        unit=result/'audio-menu.o'
        sp.run([clang/'ld.lld','-r',*objects,'-o',unit],check=True,env=env)
        symbols=sp.check_output([clang/'llvm-nm',unit],text=True)
        for name in ['al_start','al_step','al_close','al_list','al_choose','al_grant','recv_fds','send_fds']:
            if ' T '+name+'\n' not in symbols:
                raise ValueError('unlinked route '+name)
        if any(' U ' in line and ('al_'==line.split()[-1][:3] or 'yudi_audio' in line) for line in symbols.splitlines()):
            raise ValueError('unresolved audio linkage')
        if any(str(p).encode() in unit.read_bytes() for p in (ROOT,old,tmp,menu)):
            raise ValueError('machine-specific output path retained')
        receipt=dict(inputs=digest(menu/'audio-menu.json'),compiler=str(cmd),cpp=base,c=cc+['-std=gnu11'],
                     objects={f.name:digest(f) for f in objects},partial_link=digest(unit))
        (result/'compile.json').write_text(json.dumps(receipt,indent=2)+'\n')
        result.rename(out)
        print('AArch64 partial link',receipt['partial_link'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('original','menu','output'): p.add_argument(k,type=Path)
    a=p.parse_args()
    compile_menu(a.original.resolve(),a.menu.resolve(),a.output.resolve())
