#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build or check the offline halt trace only. No boot, upload or installation."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess

HERE=Path(__file__).resolve().parent
G=runpy.run_path(str(HERE/'guest.py'))
K=G['KERNEL']
OUT,CTRL,need,pin,digest,PRIOR=(K[n] for n in ('OUT','CONTROL','need','pin','digest','PRIOR'))
RESTORED='4d876ebcdbda0b1fdd3d53b305904ec6d475a80080b6ea6d31c4b009bc49e184'
IMAGE='3ca165c720859a621f290f4ec1fca48bd682688854c3a8facadeb663b38bddf6'
KC='e596d7a02de427eb39fa652c65a3d74c25e21333e2310d4b2369101ceafe11b4'
PATCH='2c1f6cc03f8f83ccce4805f054e470e60757b16d2275dc9e45e5d4bbfc1f07c8'


def executable(path):
    data=path.read_bytes()
    need(struct.unpack_from('<4I',data)==(0xfeedfacf,0x100000c,0x80000002,2)
         or struct.unpack_from('<4I',data)==(0xfeedfacf,0x100000c,2,2),'unexpected Mach-O')
    off=32
    sections={}
    for _ in range(struct.unpack_from('<I',data,16)[0]):
        cmd,size=struct.unpack_from('<II',data,off)
        if cmd==25:
            for i in range(struct.unpack_from('<I',data,off+64)[0]):
                name,seg,va,n,pos=struct.unpack_from('<16s16sQQI',data,off+72+i*80)
                if seg.rstrip(b'\0')==b'__TEXT_EXEC':
                    sections[name.rstrip(b'\0')]=(va,data[pos:pos+n])
        off+=size
    return sections


def compare(control):
    pin(CTRL,K['ACTIVE'])
    pin(control,RESTORED)
    a,b=map(executable,(CTRL,control))
    va,x=a[b'__text']
    vb,y=b[b'__text']
    need(va==vb and len(x)==len(y),'changed executable footprint')
    def symbols(path):
        return [l for l in subprocess.check_output(['llvm-nm-21','-n',path],text=True).splitlines()
                if f'{va:016x}'<=l[:16]<f'{va+len(x):016x}']
    syms=symbols(CTRL)
    need(syms==symbols(control) and len(syms)==29212,'changed executable symbols')
    strings=a[b'__cstring'][1]
    need(Counter(strings.replace(b'/fki-submit-20261227/',b'/ports-20261212/').split(bytes(1)))==
         Counter(b[b'__cstring'][1].split(bytes(1))),
         'different executable strings')
    delta=Counter()
    for i,((l,),(r,)) in enumerate(zip(struct.iter_unpack('<I',x),struct.iter_unpack('<I',y))):
        if l==r:
            continue
        if (l&0x9f000000)==0x90000000 and not ((l^r)&0x9f00001f):
            delta['adrp_imm']+=1
        elif l>>22==0x244 and not ((l^r)&~(0xfff<<10)):
            delta['add_imm']+=1
        elif (l&0x7c000000)==0x14000000 and l>>26==r>>26:
            def offset(op,parts):
                dest=va+i*4+((op&0x1ffffff)-(op&0x2000000))*4
                base,buf=parts[b'__hib_text']
                need(base<=dest<base+len(buf),'unexpected branch')
                return dest-base
            need(offset(l,a)==offset(r,b),'different branch in hib_text')
            delta['branch_hib_text']+=1
        else:
            raise ValueError('unexpected instruction delta at '+hex(va+i*4))
    return dict(kernel=RESTORED,symbols=len(syms),changed_words=dict(delta),
                unchanged_text_size=len(x),path_strings=strings.count(b'/fki-submit-20261227/'))


def check_code(image,kc):
    pin(image,IMAGE)
    pin(kc,KC)
    data=G['PARSER'](kc.read_bytes())
    names={l.split()[2]:int(l[:16],16) for l in subprocess.check_output(['llvm-nm-21','-n',image],
            text=True).splitlines() if l.startswith('fffffff') and len(l.split())==3}
    kernel=data.macho('com.apple.kernel')
    file_names={s:v for s,t,_,_,v in data.symbols(kernel) if v and (t&14)==14}
    for key in ('_yudi_halt_stage','_yudi_halt_report','_linux64_fki_holes_v1','_yudi_guest_loan_kick'):
        need(names[key]==file_names[key],'missing diagnostic or FKI symbol '+key)
    need(all(b'YUDI_HALT_TRACE1 '+m in data.data for m in [b'F tid=',b'R reason=']),'trace text missing')
    sections=executable(image)
    for name in (b'__text',b'__cstring'):
        va,words=sections[name]
        at=data.file_offset(va,len(words))
        need(data.data[at:at+len(words)]==words,'kernel payload differs '+str(name))
    seen={}
    for caller,callee,n,expected in [
            ('_proc_shutdown','_task_suspend_internal',350,[281]),
            ('_reboot_kernel','_vfs_unmountall',260,[126,154]),
            ('_handle_user_abort','_vm_fault$XNU_INTERNAL',265,[85]),
            ('_handle_user_abort','_exception_triage',265,[229]),
            (PRIOR['BOOT'],'_ast_taken_user',184,[10])]:
        va=names[caller]
        need(file_names[caller]==va and file_names[callee]==names[callee],'bad fileset symbol')
        off=data.file_offset(va,n*4)
        calls=[i for i,(op,) in enumerate(struct.iter_unpack('<I',data.data[off:off+n*4]))
               if op>>26==0x25 and va+i*4+((op&0x1ffffff)-(op&0x2000000))*4==names[callee]]
        need(calls==expected,'call changed '+callee)
        seen[callee]=calls
    return seen


def probes(probe):
    pin(probe/'launchd.patch',PATCH)
    record=json.loads((probe/'record.json').read_text())
    need(record['base_kc']==PRIOR['HEAD'] and record['ast_recheck'] is False
         and record['patch']==PATCH,'wrong probe source')
    for obj,sha in K['THREE'].items():
        pin(probe/obj,sha)
        need(record['objects'][Path(obj).stem]['sha']==sha,'probe record differs')
    return {key:probe/key for key in K['THREE']}


def output_allowed(dest):
    need(dest.is_absolute() and dest.resolve()==dest and dest.parent==OUT
         and not os.path.lexists(dest),'use a fresh direct child of '+str(OUT))


def deliver(work,dest,probe):
    output_allowed(dest)
    probes(probe)
    old,meta=G['inputs']()
    pin(work/'network/test.kc',PRIOR['HEAD'])
    comparison=compare(work/'fki')
    calls=check_code(work/'trace',work/'trace.kc')
    objects=G['objects'](work,meta)
    audit=G['verify'](work/'trace.kc')
    need(audit['hosted']['kc_sha256']==KC,'KC changed')
    result=dict(schema='rec-halt-trace1',deployed=False,ast_recheck=False,source=K['RELEASE'],
                profile=meta['memory_profile'],patch=PATCH,trace=K['THREE'],baseline_kernel=K['ACTIVE'],
                baseline_kc=PRIOR['HEAD'],replayed_original_kc=True,comparison=comparison,
                delta_objects={p.name:digest(p) for p in sorted(work.glob('*.o'))},
                kernel=IMAGE,kc=KC,calls=calls,drivers=objects,checks=audit)
    stage=work/'ready'
    stage.mkdir(mode=0o700)
    for src,target,sha in [('trace','kernel-k27.macho',IMAGE),('trace.kc','kc.bin',KC)]:
        shutil.copyfile(work/src,stage/target)
        pin(stage/target,sha)
    (stage/'pair.json').write_bytes(G['ROUTE']['encoded'](result))
    (stage/'SHA256SUMS').write_text(''.join(f'{digest(stage/f)}  {f}\n' for f in
                                                 ('kernel-k27.macho','kc.bin','pair.json')))
    output_allowed(dest)
    stage.rename(dest)
    print('PASS offline halt trace1',IMAGE,KC,flush=True)


# ld64 records absolute object names and second-resolution mtimes as N_OSO.
# These only apply to fresh private link inputs. Never retime the old objects.
OSO={'arm_vm_init.o': 1798432156, 'kern_exec.o': 1798432151, 'kern_stackshot.o': 1798432158, 'linux64_host.o': 1798432151, 'pmap.o': 1798432156, 'pmap_data.o': 1798432239, 'version.o': 1798432253, 'vm_resident.o': 1798432161, 'vm_unix.o': 1798432152}


def build(probe,dest):
    output_allowed(dest)
    diag=probes(probe)
    pin(CTRL,K['ACTIVE'])
    old,meta=G['inputs']()
    need(probe==OUT/'probe', 'use the local probe path recorded by ld64')
    work=OUT/'attempt'
    output_allowed(work)
    need(work!=dest,'reserved work path')
    work.mkdir(mode=0o700)
    try:
        os.environ['TMPDIR']=str(work)
        delta=K['compile_delta'](work)
        version=K['version_object'](work)
        need(set(delta)|{version.name}==set(OSO),'unexpected object list')
        for item,stamp in OSO.items():
            obj=work/item
            need(obj.is_file() and obj.resolve()==obj and obj.stat().st_nlink==1,'unsafe scratch file')
            os.utime(obj,(stamp,stamp))
        pin(K['link'](work,'fki',delta,version),RESTORED)
        pin(K['link'](work,'trace',dict(delta,**diag),version),IMAGE)
        G['reproduce'](work)
        original=G['objects'](work,meta)
        G['link'](work,work/'trace',work/'trace.kc')
        need(original==G['objects'](work,meta),'changed driver inputs')
        deliver(work,dest,probe)
    finally:
        # Exclusive scratch directory created above, never the older evidence.
        if work.parent==OUT and work.name=='attempt' and work.resolve()==work:
            shutil.rmtree(work)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output',type=Path)
    cli.add_argument('--probe',type=Path,default=OUT/'probe')
    cli.add_argument('--check',action='store_true')
    args=cli.parse_args()
    folder=args.output.absolute()
    if args.check:
        check_code(folder/'kernel-k27.macho',folder/'kc.bin')
        print('PASS pinned K27 and KC, original AST call count and trace markers')
    else:
        os.umask(0o077)
        build(args.probe.absolute(),folder)
