#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile paired Kbuild translation units in temporary files without installing a module."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shlex
import subprocess as sp
import tempfile

PROJ = runpy.run_path(str(Path(__file__).with_name('project.py')))
LLVM = Path('/usr/lib/llvm-14/bin')
OUT = PROJ['EXT']['OUT'].resolve()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check(kernel, modules, dest):
    if any(not path.is_relative_to(OUT) for path in (kernel,modules,dest)) or dest.exists():
        raise ValueError('use the paired kernel and module directories with a fresh output under out/')
    src, = modules.glob('build.*/xnulinux/xnu-ko/xnu_main.c')
    if not src.resolve().is_relative_to(OUT):
        raise ValueError('source outside build area')
    source = (kernel/'source').resolve()
    if (not source.is_relative_to(OUT)
        or digest(src) != '1db53b6f444dfbacd846794fe4204181b2972f186d0915ab1916d304410516c8'
        or digest(src.with_name('fki_extents.h')) != digest(PROJ['EXT']['TAIL']['HEADER'])
        or digest(kernel/'.config') != '50c64d891479089b00910e70d837969274bbadacc62ccd16d6ab8c1078a6043e'
        or digest(kernel/'Module.symvers') != '437e515968a487b3e9ecda6b6290c9de64a0edbfc03693b079002204b333d1f0'):
        raise ValueError('unexpected module or kernel source')
    raw = src.with_name('.xnu_main.o.cmd').read_text().splitlines(keepends=True)[0]
    normalized = raw.replace(str(src.parent),'MODULE').replace(str(source),'SOURCE')
    cmd = sha256(normalized.encode()).hexdigest()
    if cmd != '401958e154661c82b1ce47fed1d56b8d7b3f3d4d267197f31dbd4891fd318b7d':
        raise ValueError('wrong Kbuild invocation')
    args = shlex.split(raw.split(' := ',1)[1])
    if args[:2] != ['clang','-Wp,-MMD,'+str(src.with_name('.xnu_main.o.d'))] or \
       args[-4:] != ['-c','-o',str(src.with_suffix('.o')),str(src)]:
        raise ValueError('unexpected compiler inputs or outputs')
    args = args[2:-4]
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        base = Path(td)
        PROJ['EXT']['project'](base/'control')
        meta = PROJ['project'](base/'anchor')
        symbols = {}
        hashes = {}
        for name in ('control','anchor'):
            overlay = base/(name+'.json')
            overlay.write_text(json.dumps({'version':0,'roots':[{
                'type':'file','name':str(src.with_name('fki_extents.h')),
                'external-contents':str(base/name/'fki_extents.h')}]}))
            obj = base/(name+'.o')
            sp.run([LLVM/'clang', *args, '-ivfsoverlay',overlay,'-c','-o',obj,src],cwd=kernel,check=True)
            sp.run([LLVM/'llvm-dis',obj,'-o',base/(name+'.ll')],cwd=base,check=True)
            ir = b''.join(path.read_bytes() for path in base.glob(name+'.ll*'))
            if (b'YUDI_FKI_ANCHOR1 stop=' in ir) != (name=='anchor') or b'YUDI_FKI_EXTENTS1 stop=' not in ir:
                raise ValueError('missing marker')
            symbols[name] = sorted(sp.check_output([LLVM/'llvm-nm','-u',obj]).splitlines())
            hashes[name] = digest(obj)
        if symbols['control'] != symbols['anchor'] or not symbols['anchor']:
            raise ValueError('changed translation unit imports')
        result = dict(header=meta, command=cmd, config=digest(kernel/'.config'), source_sha256=digest(src),
                      bitcode=hashes, unresolved_count=len(symbols['anchor']),
                      unchanged_imports=True, linked=False)
        dest.mkdir()
        (dest/'check.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('kernel','modules','dest'):
        p.add_argument(k,type=Path)
    args=p.parse_args()
    check(args.kernel.resolve(),args.modules.resolve(),args.dest.resolve())
