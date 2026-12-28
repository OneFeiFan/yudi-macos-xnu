#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Derive the deployed FKI kernel from the archived 23-patch objects first."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BUILD = runpy.run_path(str(HERE/'build.py'))
PRIOR = BUILD['PRIOR']
ROOT, BASE, KIT, need, digest, pin = (PRIOR[k] for k in ('ROOT','BUILD','KIT','need','digest','pin'))
OUT = BUILD['OUT']
OBJ = BASE/'obj/DEVELOPMENT_ARM64_BCM2837'
SOURCE = BASE/'xnu'
CONTROL = KIT/'kernel-k27.macho'
ACTIVE = 'f9d26eb3445ab0731a8228fe2fc02f4ce820f75875e5581c1196ea361355691c'
RELEASE = '426ee59a576db3b38f33aca0620728cb003a17a8'
THREE = {
    'kern_exit.o':'8cb6d049581fd7419acffb10dda39cda79b049c18b0c60ac857bd1ec84caa261',
    'kern_shutdown.o':'b9e6185386c368b48cbf0fffea518be36ccf55803fe4cfe3486092d7ba3e8290',
    'sleh.o':'0281669f067f096a5be98ebaa27bcb54aadbf42b25180f826aa35c5db6de19f9',
}
SEVEN = {'kern_exec.c','kern_stackshot.c','linux64_host.c','vm_unix.c',
         'vm_resident.c','pmap.c','arm_vm_init.c'}


def source_overlay(work):
    src = ROOT/'source/xnulinux'
    memory = src/'fki-memory'
    series = sorted((src/'xnu-patches').glob('*.patch')) + [
        memory/'0001-linux64-exclude-unowned-ranges.patch',
        memory/'0002-linux64-host-pages-in-holes.patch',memory/'guest-service.patch']
    headers = list((src/'xnu-patches/include').glob('*.h')) + [
        memory/n for n in ('loan.h','guest-loan.h','guest-exchange.h','guest-service.h')]
    script = src/'scripts/apply-hosted-patches.py'
    # The recovery tree is not a branch. Match its exact archived inputs without
    # checking out the tree, reading the index or touching other work.
    need(len(series)==28, 'unexpected series')
    listing = subprocess.check_output(['git','--no-optional-locks','ls-tree','-r',RELEASE,'--',
            'source/xnulinux'],cwd=ROOT,text=True)
    pins = {l.split('\t',1)[1]:l.split()[2] for l in listing.splitlines()}
    for file in [script,*series,*headers]:
        oid = subprocess.check_output(['git','--no-optional-locks','hash-object','--no-filters',
                                       file],cwd=ROOT,text=True).strip()
        need(oid==pins.get(file.relative_to(ROOT).as_posix()),'changed input '+file.name)
    overlay = work/'sources'
    files = {Path(line[6:].split('\t')[0]) for p in series for line in p.read_text().splitlines()
             if line.startswith(('+++ b/','--- a/'))}
    for rel in sorted(files):
        need(not rel.is_absolute() and '..' not in rel.parts, 'unsafe path')
        if (SOURCE/rel).is_file():
            (overlay/rel).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(SOURCE/rel,overlay/rel)
    subprocess.run([sys.executable,'-IB',script,overlay,src/'xnu-patches','--fki-extents'],
                   env=dict(os.environ,YUDI_FKI_LOANS='1',TMPDIR=str(work)),check=True)
    ext=overlay/'EXTERNAL_HEADERS/linux64'
    ext.mkdir(parents=True,exist_ok=True)
    for h in headers:
        shutil.copyfile(h,ext/h.name)
    changed = sorted(r for r in files if not (SOURCE/r).exists()
                     or (SOURCE/r).read_bytes()!=(overlay/r).read_bytes())
    need(len(changed)==9 and {r.name for r in changed if r.suffix=='.c'}==SEVEN
         and {r.name for r in changed if r.suffix=='.h'}=={'pmap.h','pmap_data.h'},
         'unexpected delta '+str(changed))
    return overlay,changed


def compile_delta(work):
    overlay,changed=source_overlay(work)
    # pa_valid() is inline. This unchanged caller must also be rebuilt.
    extra=Path('osfmk/arm/pmap/pmap_data.c')
    shutil.copyfile(SOURCE/extra,overlay/extra)
    return compile_files(work,overlay,changed+[extra])


def compile_files(work,overlay,files):
    replacement={}
    for rel in files:
        if rel.suffix!='.c':
            continue
        obj = OBJ/rel.parts[0]/'DEVELOPMENT'
        db=obj/(rel.stem+'.o.json')
        info=json.loads(db.read_text().rstrip(',\n'))
        args=info['arguments']
        dest=work/(rel.stem+'.o')
        need(Path(info['directory'])==obj and Path(args[2]).resolve()==SOURCE/rel
             and args[1]=='-xc' and args[3:5]==['-o',dest.name],'bad compile unit '+str(rel))
        args[2],args[4]=str(overlay/rel),str(dest)
        args+=['-iquote',str((SOURCE/rel).parent),'-ffile-prefix-map='+str(overlay)+'='+str(SOURCE),
                '-fdebug-compilation-dir=yudi/obj']
        args[5:5]=['-I',str(overlay/'osfmk'),'-I',str(overlay/'EXTERNAL_HEADERS')]
        subprocess.run(args,cwd=obj,check=True,env=dict(os.environ,TMPDIR=str(work)))
        replacement[dest.name]=dest
    return replacement


def link(work, name, delta, version=None):
    flags, filelist = OBJ/'.LDFLAGS', OBJ/'link.filelist'
    archives,=OBJ.glob('mach*.link/*linkarchives')
    for f,expected in [(flags,'7fecbc9bff2ea095a995b0746dd6894e752d3489117d72359361e2112b38e6fc'),
                       (filelist,'27ffddd17f3dc119d77c7157e4826f909f0f2e5de5d8c2834fae68bd35163ada'),
                       (archives,'5a11651362bcda2303c1203040b9c855cf3d4331505f51d872e879a45a3aff27')]:
        pin(f,expected)
    original=[Path(line) for line in filelist.read_text().splitlines()]
    need(len(original)==1092 and all(sum(o.name==n for o in original)==1 for n in delta),
         'ambiguous replacement')
    inputs=[delta.get(o.name,o) for o in original]
    staged=work/(name+'.filelist')
    staged.write_text(''.join(str(o)+'\n' for o in inputs))
    out=work/name
    need(not os.path.lexists(out),'output exists')
    ld=shlex.split(flags.read_text().strip('\x00\n'))
    args=ld[:-1]+['-filelist',staged]+[OBJ/n for n in (
        'lastkerneldataconst.o','lastkernelconstructor.o','nonlto.o')]+[
        version or OBJ/'version.o','-o',out,ld[-1]]+shlex.split(archives.read_text())
    env=dict(os.environ, GUNYAH_APPLE_TARGET='arm64e-apple-ios26.0',
             RC_ProjectSourceVersion='12377.121.6',TMPDIR=str(work))
    with (work/(name+'.log')).open('w') as log:
        subprocess.run(args,cwd=work,env=env,check=True,stdout=log,stderr=log)
    print(name,digest(out),flush=True)
    return out


def version_object(work):
    # Keep the same version footprint while marking both offline images.
    old=(OBJ/'version.c').read_text()
    stamp=old.split('Kernel Version 25.5.0: ')[1].split('; test:')[0]
    marker='Yudi HALT TRACE1 diagnostic'
    need(old.count(stamp)==2 and len(marker)<=28,'unexpected version stamp')
    source=work/'version.c'
    source.write_text(old.replace(stamp,marker.ljust(28)))
    cmd=json.loads((OBJ/'version.o.json').read_text().rstrip(',\n'))['arguments']
    need(Path(cmd[2]).resolve()==OBJ/'version.c' and cmd[4]=='version.o','wrong version')
    obj=work/'version.o'
    cmd[2],cmd[4]=str(source),str(obj)
    subprocess.run(cmd+['-ffile-prefix-map='+str(work)+'=yudi','-fdebug-compilation-dir=yudi/obj'],
                   cwd=OBJ,env=dict(os.environ,TMPDIR=str(work)),check=True)
    return obj
