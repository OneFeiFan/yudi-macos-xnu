#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair a new one-symbol FKI host with the isolated EXTENTS1 derived module."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
PROJ = runpy.run_path(str(HERE/'project.py'))
EXT = runpy.run_path(str(HERE.parent/'extents/build.py'))
REC, OUT, HEADER = EXT['REC'], EXT['OUT'], EXT['HEADER']
HOST, sha, check = PROJ['HOST'], PROJ['digest'], PROJ['check']
IMPORT = 'fki_contig_fill'
CONTROL_MODULE = '7a95182f3dcaf962b1c3c463b2076f73ae1543f0c56294442551185c3e65ee03'
CONTROL_ABI = '437e515968a487b3e9ecda6b6290c9de64a0edbfc03693b079002204b333d1f0'


def symbols(file):
    result = {}
    for line in file.read_text().splitlines():
        crc,key,obj,kind,ns = line.split('\t')
        check(key not in result and len(crc)==10 and crc.startswith('0x'), 'bad kernel record')
        result[key] = (int(crc,16),obj,kind,ns)
    return result


def compare(old,new):
    a,b=symbols(old),symbols(new)
    check(set(b)-set(a)=={IMPORT} and not set(a)-set(b),'kernel export set changed')
    diff=[k for k in a if a[k]!=b[k]]
    check(not diff, 'kernel ABI drift '+str(diff[:6]))
    crc,obj,kind,ns=b[IMPORT]
    check(crc and obj=='vmlinux' and kind=='EXPORT_SYMBOL' and not ns,'wrong FKI entry')
    return len(a),crc


def module_abi(path,work):
    def section(name):
        dest=work/'section'
        sp.run(['aarch64-linux-gnu-objcopy','--dump-section',name+'='+str(dest),
                path,work/'copy.ko'],check=True)
        data=dest.read_bytes()
        dest.unlink()
        return data
    versions={}
    for crc,name in struct.iter_unpack('<Q56s',section('__versions')):
        key=name.rstrip(b'\0').decode()
        check(key and key not in versions,'duplicate module symbol')
        versions[key]=crc
    imports=set(sp.check_output(['aarch64-linux-gnu-nm','-u',path],text=True).splitlines())
    info=sorted(row for row in section('.modinfo').split(b'\0')
                if row.startswith((b'vermagic=',b'depends=',b'parmtype=',b'name=')))
    return versions,imports,info


def verify(old,new,crc,work):
    check(sha(old)==CONTROL_MODULE,'not the installed EXTENTS1 control')
    a,ai,am=module_abi(old,work)
    b,bi,bm=module_abi(new,work)
    check(len(a)==104 and IMPORT not in a and b==dict(a,**{IMPORT:crc}),
          'module versions changed beyond fill')
    check(am==bm and ai<bi and len(bi-ai)==1 and (bi-ai).pop().split()==['U',IMPORT],
          'parameters, dependencies, or imports changed')
    blob=new.read_bytes()
    for word in (b'YUDI_FKI_END1 stop=',b'YUDI_FKI_EXTENTS1 stop=',b'YUDI_FKI_FILL1 stop='):
        check(word in blob,'no '+word.decode())
    return len(b)


def paired(ack,orig):
    k=ack/'out/common'
    spec=json.loads((ack/'fit.json').read_text())
    check(spec['tree']==HOST['TREE'] and spec['commit']==HOST['COMMIT'] and
          spec['project']==sha(HERE/'host.py'),'unpaired ACK source')
    check(sha(orig)==CONTROL_ABI, 'wrong reference symbol versions')
    check((k/'source').resolve()==(ack/'src/common').resolve(),'mixed kernel sources')
    for name,expected in (HOST['LOCK']|spec['changes']).items():
        check(sha(ack/'src/common'/name)==expected,'changed ACK component '+name)
    check(sha(HERE/'fki_fill.h')==spec['changes']['drivers/fki/fki_fill.h'],'changed fit')
    image=ack/'out/dist/Image'
    check(sha(image)==sha(k/'arch/arm64/boot/Image') and
          b'YUDI_FKI_FIT1 rc=' in image.read_bytes(),'kernel lacks FIT1')
    check((k/'include/config/kernel.release').read_text().strip()=='5.10.272','kernel release')
    count,crc=compare(orig,k/'Module.symvers')
    return dict(ack_input=sha(ack/'fit.json'),image=sha(image),
                kmi=sha(k/'Module.symvers'),old_exports=count,added=IMPORT,crc=crc)


def build(modules,ack,orig,control,dest):
    check(dest.is_relative_to(OUT.resolve()) and not dest.exists(),'new destination below out/')
    host=paired(ack,orig)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        work=Path(td)
        stage,=modules.glob('build.*/xnulinux/xnu-ko/scan-host.h')
        tree=stage.parents[2]
        new=work/'module'/tree.name
        shutil.copytree(tree/'xnulinux',new/'xnulinux',ignore=shutil.ignore_patterns(
            '*.o','*.cmd','*.mod','*.mod.c','*.ko','Module.symvers','modules.order'))
        header=new/'xnulinux/xnu-ko'/HEADER.name
        check(sha(header)==sha(HEADER),'changed allocation base')
        header_meta=PROJ['project'](work/'header')
        shutil.copyfile(work/'header'/HEADER.name,header)
        for path in ('host','scanout-provider/yudi-scanout'):
            sym=Path('graphics')/path/'Module.symvers'
            (new/sym).parent.mkdir(parents=True)
            shutil.copyfile(tree/sym,new/sym)
        obj=work/'driver'
        obj.mkdir()
        c,base,folder=REC['projector'](obj)
        result=c['module_build'](base,folder,new.parent,ack/'out/common')
        check(sha(result.parent/HEADER.name)==header_meta['header'],'stale projection')
        n=verify(control,result,host['crc'],work)
        folder=work/'out'
        folder.mkdir()
        shutil.copyfile(result,folder/'xnu.ko')
        receipt=dict(schema='rec-fit-v1',host=host,inputs=header_meta,control=CONTROL_MODULE,
                     builder=sha(Path(__file__)),versions=n,module=sha(result),installed=False)
        (folder/'fit-module.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
        REC['RADIO']['publish'](folder,dest)
        print(json.dumps(receipt))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('modules','ack','old_symvers','control_module','new_directory'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    build(*(v.resolve() for v in vars(args).values()))
