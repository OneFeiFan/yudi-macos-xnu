#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair an existing direct desktop with a signed driver. No device I/O."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile

HERE=Path(__file__).resolve().parent
PACKAGE=runpy.run_path(str(HERE/'package.py'))
INSTALL=runpy.run_path(str(HERE/'first-install.py'))
sha=PACKAGE['SHA']
need=PACKAGE['need']
MAIN='Contents/MacOS/TurnipMetal'
LIB='Contents/Resources/libAdrenoCompiler.dylib'


def unique(s,old,new,count=1):
    need(s.count(old)==count,'unexpected driver anchor '+old[:30])
    return s.replace(old,new)


def slot(src,paired,out,maintenance):
    root=out/'releases/new'
    shutil.copytree(src,root)
    orig=sha(root/'sha256.installed')
    rec=json.loads((root/'REC-INPUT.json').read_bytes())
    probe=(root/'boot-probe.sh').read_text()
    files={n:h for h,n in (line.split('  ') for line in (root/'sha256.installed').read_text().splitlines())}
    need(set(files)|{'start.sh','sha256.installed'}==
         {str(f.relative_to(root)) for f in root.rglob('*') if f.is_file()},'unknown desktop inputs')
    start=(root/'start.sh').read_text()
    if paired:
        for member in ('guest/yudi-payload.img','guest/TurnipMetal.json',
                       'firmware/trustcache.bin','firmware/trustcache-manifest.json'):
            need(member in files and sha(root/member)==files[member],'missing original '+member)
            shutil.copyfile(paired/member,root/member)
        tc=sha(root/'firmware/trustcache.bin')
        probe=unique(probe,rec['trustcache'],tc)
        rec.update(driver=sha(root/'guest/TurnipMetal.json'),trustcache=tc)
    if maintenance:
        # The maintenance slot boots only -s. Keep the active kernel's full
        # split-pool, live boot image, host guard and disk identity checks.
        probe=unique(probe,'test -z "$single" || fail \'the exclusive kit is for a provisioned desktop\'',
                     'test "$single" = -s || fail \'driver maintenance requires single user\'')
        call='boot-probe.sh" desktop'
        start=unique(start,call,'boot-probe.sh" install',2)
        path=root/'start-main.sh'
        path.write_text(unique(path.read_text(),call,'boot-probe.sh" install'))
        rec['maintenance']='signed-driver-single-user'
    (root/'boot-probe.sh').write_text(probe)
    (root/'REC-INPUT.json').write_text(json.dumps(rec,sort_keys=True,indent=2)+'\n')
    manifest=root/'sha256.installed'
    manifest.write_text(''.join(f'{sha(root/n)}  {n}\n' for n in sorted(files)))
    (root/'start.sh').write_text(unique(start,orig,sha(manifest)))
    for name in ('start.sh','start-main.sh','boot-probe.sh'):
        sp.run(['sh','-n',name],cwd=root,check=True)
    sp.run(['sh','start.sh','--check'],cwd=root,check=True)
    digest=sha(root/'start.sh')
    revision='kit-'+digest[:16]
    root.rename(root.with_name(revision))
    (out/'active.conf').write_text(f'revision={revision}\nlauncher_sha256={digest}\n')
    print(out.name,revision)


def build(src,product,archive,member,out):
    need(not os.path.lexists(out) and not src.is_symlink(),'choose fresh output and normal input')
    need(not any(p.is_symlink() for p in src.rglob('*')),'unexpected symlinks')
    need(src.name=='kit-'+sha(src/'start.sh')[:16],'release identity')
    sp.run(['sh','start.sh','--check'],cwd=src,check=True)
    old=json.loads((src/'guest/TurnipMetal.json').read_bytes())
    previous=old['files'][MAIN]
    new=json.loads((HERE/'metal-lock.json').read_bytes())
    need(new['build']['files'][LIB]==old['files'][LIB] and new['build']['files'][MAIN]!=previous,
         'expected a driver-only migration')
    need(old['gpu_abi']==new['build']['gpu_abi'] and old['chips']==new['build']['chips'],'GPU mismatch')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage=Path(tmp)
        paired=stage/'pair'
        PACKAGE['driver_only'](product,archive,member,paired)
        dest=stage/'output'
        slot(src,paired,dest/'desktop',False)
        slot(src,paired,dest/'install',True)
        slot(src,None,dest/'restore',True)
        job=INSTALL['render'](archive,paired/'guest/yudi-payload.img',previous)
        (dest/'install.sh').write_text(job)
        sp.run(['sh','-n',dest/'install.sh'],check=True)
        dest.rename(out)


if __name__=='__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ('src','product','archive','member','out'):
        cli.add_argument(k,type=Path)
    build(**vars(cli.parse_args()))
