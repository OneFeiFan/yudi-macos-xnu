#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""WIFI-13, independent matching experiment. No executable KC is exported."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
WIFI = HERE.parent
ROOT = WIFI.parents[2]
guest = runpy.run_path(str(WIFI/'route-guest.py'))
sha,require = guest['sha'],guest['require']


def stage(output):
    out=Path(output).resolve()
    wifi=runpy.run_path(str(WIFI/'route-stage.py'))['stage'](out)
    require(sha(wifi/'controller-abi.py')=='be8518cd1552dbcbc37477639f2b7e89c100bae69ee9112510663066ec6783f8'
            and sha(wifi/'controller-probe.cpp')=='d766b1e42ea9a8937308ec778dd23f712468cc4a64950dfcd38909d8eb5c8c65',
            'unreviewed routing build')
    for name in ('resume-match.h','resume-match.inc','resume-ethernet.patch'):
        shutil.copyfile(HERE/name,wifi/name)
    for patch in (WIFI/'route-guest.patch',HERE/'resume-match.patch'):
        subprocess.run(['patch','-p1','--batch','--forward','--fuzz=0','--no-backup-if-mismatch',
                        '-i',patch],cwd=out,check=True)
    return wifi


def link(work,kernel,stock,tree,net,pen):
    """Reuse WIFI-11's hosted, paired and full vtable checks. No lock updates."""
    meta=guest['kernel_info'](kernel)
    require(sha(stock)==meta['stock_sha256'],'unexpected stock collection')
    pair=guest['pen_info'](pen,meta)
    wifi=stage(work/'tree')
    probe=runpy.run_path(str(wifi/'controller-abi.py'))
    spec=guest['read'](kernel/'drivers/XnuInput.json')
    require(spec==guest['read'](ROOT/'source/xnulinux/kexts/XnuInput/XnuInput.json')
            and spec['vtable'].pop('ignore_slots',[])==[16], 'unreviewed input recipe')
    obj=work/'XnuInput.o'
    shutil.copyfile(pen/'XnuInput.o',obj)
    require(sha(obj)==pair['pen_object'],'input changed')
    spec['objects']=str(work/'pen-objects.json')
    Path(spec['objects']).write_text(json.dumps([str(obj)]))
    (work/'pen.json').write_text(json.dumps(spec))
    result=probe['compile_probe'](kernel, stock, tree, net, work, skywalk=True)
    require(sha(obj)==pair['pen_object'],'staged input changed')
    diagnostic=work/'validation'
    diagnostic.mkdir()
    (work/'test.kc').rename(diagnostic/'kc.bin')
    parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    result['slot_checks']=guest['inspect'](kernel,diagnostic,pen,parser)
    result.update(stage='WIFI-13 offline match replay', pen_object=sha(obj),
                  diagnostic=sha(diagnostic/'kc.bin'))
    (diagnostic/'kc.bin').unlink()
    diagnostic.rmdir()
    return result


if __name__=='__main__':
    import tempfile
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('receipt',type=Path)
    for name in ('kernel','stock','tree','net','pen'):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    out=args.receipt.resolve()
    require(ROOT/'out' in out.parents and not out.exists(),'use a fresh output under out/')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='match-') as d:
        result=link(Path(d),*(p.resolve() for p in (args.kernel,args.stock,args.tree,args.net,args.pen)))
        with out.open('x',encoding='utf-8') as f:
            json.dump(result,f,indent=2,sort_keys=True)
            f.write('\n')
