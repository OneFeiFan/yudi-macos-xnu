#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline build of the Preboot-only kernel with the deployed sixth Wi-Fi station."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
G = runpy.run_path(str(HERE/'halt/trace/guest.py'))
K = G['KERNEL']
ROOT, KIT, TREE, NET, STOCK, PEN, pin, need, digest, ROUTE, POWER = (
    G[n] for n in ('ROOT','KIT','TREE','NET','STOCK','PEN','pin','need','digest','ROUTE','POWER'))
SRC = ROOT/'source/xnulinux'
PATCH = SRC/'xnu-patches/preboot/0032-linux64-system-preboot.patch'
UNIT = Path('bsd/vfs/vfs_syscalls.c')
PREVIOUS = '8adfdacf08a44d597a889d8ce2a34d23e4ea4022985ca1ee382f40838533427a'


def kernel(work):
    pin(K['CONTROL'], K['ACTIVE'])
    pin(K['SOURCE']/UNIT, '2e6373b129e1e19e00e538abbfe8d9b40beb17af51491e094ff830ec7ece0d5c')
    # Use the deployed FKI/loan inputs, with neither trace objects nor an
    # unverified object substitutions. Compare executable sections before changing VFS.
    delta=K['compile_delta'](work)
    pair=runpy.run_path(str(HERE/'halt/trace/pair.py'))
    version=K['version_object'](work)
    stamps=pair['OSO']
    need(set(delta)|{version.name}==set(stamps),'unexpected baseline inputs')
    for name,stamp in stamps.items():
        os.utime(work/name,(stamp,stamp))
    reference=K['link'](work,'fki',delta,version)
    comparison=pair['compare'](reference)
    # Keep the same 28-byte version stamp footprint as the deployed kernel.
    # The archived object's date is localized and would relocate instructions.
    parts=pair['executable']
    source=work/'version.c'
    marker='Yudi HALT TRACE1 diagnostic'.ljust(28)
    need(source.read_text().count(marker)==2,'missing version strings')
    source.write_text(source.read_text().replace(marker,'Yudi Preboot system 0032'.ljust(28)))
    obj=K['OBJ']
    cmd=json.loads((obj/'version.o.json').read_text().rstrip(',\n'))['arguments']
    cmd[2],cmd[4]=str(source),str(version)
    sp.run(cmd+['-ffile-prefix-map='+str(work)+'=yudi','-fdebug-compilation-dir=yudi/obj'],
           cwd=obj,check=True)
    os.utime(version,(stamps['version.o'],)*2)
    control=K['link'](work,'control',delta,version)
    original=parts(control)[b'__text']
    need(parts(reference)[b'__text']==original,'release control instruction drift')
    overlay=work/'sources'
    (overlay/UNIT).parent.mkdir(exist_ok=True,parents=True)
    shutil.copyfile(K['SOURCE']/UNIT,overlay/UNIT)
    apply=runpy.run_path(str(SRC/'scripts/apply-hosted-patches.py'))['apply_series']
    apply(overlay,[PATCH])
    vfs=K['compile_files'](work,overlay,[UNIT])
    need(set(vfs)=={'vfs_syscalls.o'},'unexpected change')
    os.utime(vfs['vfs_syscalls.o'],(1798432253,1798432253))
    candidate=K['link'](work,'kernel-k27.macho',{**delta,**vfs},version)
    need(parts(candidate)[b'__text']!=original,'inactive Preboot change')
    return candidate,comparison,digest(control)


@contextmanager
def scratch():
    # The archived linker stores the absolute path in N_OSO entries.
    work=K['OUT']/'attempt'
    need(work.resolve()==work and ROOT/'out' in work.parents, 'invalid link directory')
    work.mkdir(mode=0o700,parents=True,exist_ok=False)
    try:
        yield work
    finally:
        shutil.rmtree(work)


def build(output):
    need(ROOT/'out' in output.parents and not os.path.lexists(output),'use a new path under out/')
    output.parent.mkdir(exist_ok=True,parents=True)
    with scratch() as work:
        os.environ['TMPDIR']=str(work)
        k,comparison,control=kernel(work)
        wifi=G['WIFI']
        for child in ('input','network','recipe/desktop','result'):
            (work/child).mkdir(parents=True)
        obj,_=POWER['guest'](work/'input',TREE,NET)
        (work/'recipe/desktop/stage.py').symlink_to(wifi/'queue/segments/stage.py')
        compile_wifi=runpy.run_path(str(wifi/'route-guest.py'))['_compile']
        compile_wifi.__globals__['HERE']=work/'recipe'
        report=compile_wifi(KIT,STOCK,TREE,NET,PEN,work/'network',ROUTE['RESUME'],
                            power_object=obj,desktop=True)
        pin(work/'network/test.kc',PREVIOUS)
        meta=ROUTE['kernel_info'](KIT)
        drivers=G['specs'](work/'network',meta)
        result=work/'result'
        kc=result/'kc.bin'
        sp.run([sys.executable,'-B','scripts/kc-build.py',STOCK,k,kc,'--keep',*meta['keep'],
                ROUTE['WLAN'],'--native',*drivers],cwd=KIT,check=True)
        G['VERIFY'](KIT,kc,split=True,loans=True)
        parsed=G['PARSER'](kc.read_bytes())
        need(set(parsed.entries)==set(G['PARSER']((work/'network/test.kc').read_bytes()).entries),
             'fileset changed')
        runpy.run_path(str(wifi/'queue/segments/audit.py'))['check'](G['PARSER'],STOCK,parsed)
        receipt=dict(kernel=digest(k),kc=digest(kc),base_kernel=K['ACTIVE'],base_kc=PREVIOUS,
                     comparison=comparison,control=control,patch=digest(PATCH),objects=report['objects'],installed=False)
        k.rename(result/k.name)
        (result/'pair.json').write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
        result.rename(output)
        print('PREBOOT_CANDIDATE',receipt['kernel'],receipt['kc'])


if __name__=='__main__':
    raise SystemExit('Build only via wifi/native/pair.py --nfs --gpu TURNIPMETAL')
