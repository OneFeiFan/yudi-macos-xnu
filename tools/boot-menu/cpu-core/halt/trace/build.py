#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build only three arm64e diagnostic objects. No deployment, kernel link or user image."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
SRC=runpy.run_path(str(HERE/'project.py'))
PRIOR=runpy.run_path(str(HERE.parent/'replay.py'))
ROOT=PRIOR['ROOT']
BUILD=PRIOR['BUILD']
OUT=ROOT/'out/rec-halt-next-1228'
pin,need,digest=(PRIOR[k] for k in ('pin','need','digest'))
DB={
    'kern_shutdown':'d077b95efdcfaf01805a94063f7774351461dc4da97f7ea07d4c217f55ff515c',
    'kern_exit':'c3179657a4f9f92cb89fc1681ccac32981ba0efbedea55f1572c579986d36eca',
    'sleh':'dc6a1f595fa62cdf4e888ebc781e40c401f8d4e9e0eecfb600b59b7957c14bfe',
}


def compile_one(work, rel, outputs):
    code=work/rel
    obj=BUILD/'obj/DEVELOPMENT_ARM64_BCM2837'/Path(rel).parts[0]/'DEVELOPMENT'
    db=obj/(code.stem+'.o.json')
    pin(db,DB[code.stem])
    cmd=json.loads(db.read_text().rstrip(',\n'))
    args=cmd['arguments']
    source=BUILD/'xnu'/rel
    dest=outputs/(code.stem+'.o')
    need(args[1:5]==['-xc',str(source),'-o',dest.name] and Path(cmd['directory'])==obj,
         'unexpected compilation inputs')
    args[2],args[4]=str(code),str(dest)
    args+=['-iquote',str(source.parent),'-ffile-prefix-map='+str(ROOT)+'=yudi',
           '-ffile-prefix-map='+str(work)+'=XNU','-fdebug-compilation-dir=yudi/obj']
    subprocess.run(args,env=dict(os.environ,TMPDIR=str(work)),cwd=obj,check=True)
    raw=dest.read_bytes()
    need(PRIOR['read_obj'](dest) and str(ROOT).encode() not in raw and b'out/rec-halt-next-1228/' not in raw,
         'local build paths leaked into '+dest.name)
    return dest


def imports(obj):
    return set(subprocess.check_output(['llvm-nm-21','-ju',obj],text=True).splitlines())


def build(out):
    need(out.resolve()==out and out.is_relative_to(OUT) and not os.path.lexists(out),
         'use a new output directory under out/rec-halt-next-1228/')
    out.parent.mkdir(parents=True,exist_ok=True)
    baseline=BUILD/'xnu'
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work=Path(tmp)
        result=work/'result'
        result.mkdir()
        for file in SRC['PINS']:
            (work/file).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(baseline/file,work/file)
        patch=result/'launchd.patch'
        patch.write_text(SRC['project'](baseline))
        PRIOR['patch_one'](work,patch.read_bytes())
        data={}
        for rel in SRC['PINS']:
            output=compile_one(work,rel,result)
            old=BUILD/'obj/DEVELOPMENT_ARM64_BCM2837'/Path(rel).parts[0]/'DEVELOPMENT'/output.name
            data[output.stem]={'source':digest(work/rel),'sha':digest(output),
                               'imports_added':sorted(imports(output)-imports(old)),
                               'imports_removed':sorted(imports(old)-imports(output))}
        pin(PRIOR['KIT']/'kernel-k27.macho','f9d26eb3445ab0731a8228fe2fc02f4ce820f75875e5581c1196ea361355691c')
        names=PRIOR['checked_symbols'](PRIOR['KIT']/'kernel-k27.macho')
        defined=set(subprocess.check_output(['llvm-nm-21','--defined-only','-j',result/'kern_shutdown.o'],
                                            text=True).splitlines())
        new={'_yudi_halt_stage','_yudi_halt_report'}
        need(new<=defined and not new.intersection(names),'missing or duplicate trace symbols')
        for name,record in data.items():
            need(not record['imports_removed'],'existing import lost in '+name)
            added=set(record['imports_added'])
            need(not (added-set(names)-new),'unknown import in '+name)
        require={'kern_shutdown':{'_task_suspend_internal','_vfs_unmountall'},
                 'kern_exit':{'_yudi_halt_report','_panic_with_options'},
                 'sleh':{'_exception_triage','_vm_fault$XNU_INTERNAL','_yudi_halt_stage','_thread_tid'}}
        for stem,required in require.items():
            need(required<=imports(result/(stem+'.o')),'missing core operation '+stem)
        info={'base_kc':PRIOR['HEAD'],'source_pins':SRC['PINS'],'objects':data,
              'patch':digest(patch),'ast_recheck':False,'linked':False,'deployed':False}
        (result/'record.json').write_text(json.dumps(info,indent=2,sort_keys=True)+'\n')
        need(not os.path.lexists(out),'occupied output')
        result.rename(out)
        print('PASS 3 arm64e objects with original entry points retained; no kernel link')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    build(parser.parse_args().output.absolute())
