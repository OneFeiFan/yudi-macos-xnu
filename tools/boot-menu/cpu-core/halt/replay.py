#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read matching fileset symbols. Project one translation unit without touching the build."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ART = ROOT/'out'
BUILD = ART/'ports-20261212/kc/out/k27'
PRE = ART/'kc-source-1r38lndr/out/k27/xnu/osfmk/arm64/sleh.c'
REL = Path('osfmk/arm64/sleh.c')
SRC = BUILD/'xnu'/REL
OBJ = BUILD/'obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'
GUEST = ART/'rec-airfix-1228/native/guest/kc.bin'
KIT = ART/'rec-accept-1228/installer/kernel'
PATCHES = ROOT/'source/xnulinux/xnu-patches'
BOOT = '_linux64_thread_bootstrap_return'
HEAD = '65cd6ba2429d4c73fc7c0a6246996bf7c190d490e63325ad27c790745e3a4097'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def pin(file, expected):
    need(file.resolve()==file and file.is_file() and digest(file)==expected, 'wrong input '+str(file))


def patch_one(work, data):
    subprocess.run(['patch','-p1','--fuzz=0','--forward','--batch','--no-backup-if-mismatch'],
                   input=data, check=True, cwd=work)


def project(stage):
    pin(PRE,'49efa58a58ce8835ff621769562bc6caeae0796e3c54a932c6402c4a9aa8d616')
    pin(SRC,'3ea1895337f1ce3f066aea6b80ce0dbdcf33706d64151b74fd91ab46ac0fa9a5')
    dest=stage/REL
    dest.parent.mkdir(parents=True)
    shutil.copyfile(PRE,dest)
    for number,expect in (
            ('0017','268620f70891e11e02b41c51be6f48ff2794666d81c9996c275fe1f4bf1d832e'),
            ('0019','094dfa365b4f2d7e3bc1f4285578e5f65b333b8a3aca15666873a8e3715529b6')):
        filename,=PATCHES.glob(number+'-*.patch')
        pin(filename,expect)
        fragment=filename.read_bytes().split(b'--- a/osfmk/arm64/sleh.c\n')
        need(len(fragment)==2,'missing sleh hunk')
        patch_one(stage,b'--- a/osfmk/arm64/sleh.c\n'+fragment[1].split(b'\n--- a/',1)[0]+b'\n')
    need(dest.read_bytes()==SRC.read_bytes(), 'comparison and reconstructed source differ')
    patch_one(stage,(HERE/'linux64-user-ast.patch').read_bytes())
    return dest


def compile_one(source, output):
    db=OBJ/'sleh.o.json'
    pin(db,'dc6a1f595fa62cdf4e888ebc781e40c401f8d4e9e0eecfb600b59b7957c14bfe')
    info=json.loads(db.read_text().rstrip(',\n'))
    cmd=info['arguments']
    need(Path(info['directory'])==OBJ and cmd[1:5]==['-xc',str(SRC),'-o','sleh.o'],'wrong compile tuple')
    cmd[2],cmd[4]=str(source),str(output)
    cmd.extend(['-iquote',str(SRC.parent),
                '-ffile-prefix-map='+str(ROOT)+'=yudi',
                '-ffile-prefix-map='+str(source.parents[2])+'=XNU',
                '-fdebug-compilation-dir=yudi/obj'])
    env=dict(os.environ,TMPDIR=str(source.parent))
    subprocess.run(cmd,cwd=OBJ,env=env,check=True)


def checked_symbols(file):
    text=subprocess.check_output(['llvm-nm-21','-n',file],text=True)
    return {s:int(a,16) for a,s in re.findall(r'^([0-9a-f]+)\s+[stST]\s+(\S+)$',text,re.M)}


def kernel_test():
    import capstone as cs
    pin(GUEST,HEAD)
    kernel=KIT/'kernel-k27.macho'
    pin(kernel,'f9d26eb3445ab0731a8228fe2fc02f4ce820f75875e5581c1196ea361355691c')
    parser=KIT/'scripts/fileset_kc.py'
    pin(parser,'1ad73dc20e332aaa9712c57f16bb80e525e92513e94e34d77633a271e89d4236')
    k=runpy.run_path(str(parser))['Kernelcache'](GUEST.read_bytes())
    names={s:v for s,t,_,_,v in k.symbols(k.macho('com.apple.kernel')) if v and (t&14)==14}
    standalone=checked_symbols(kernel)
    md=cs.Cs(cs.CS_ARCH_ARM64,cs.CS_MODE_ARM)
    md.skipdata=True
    def code(name, count):
        va=names[name]
        need(va==standalone[name], 'mismatched symbol '+name)
        off=k.file_offset(va)
        data=list(md.disasm(k.data[off:off+count*4],va))
        need(len(data)==count, 'truncated function '+name)
        return data
    edges={
        '_proc_shutdown':{270:'_proc_task',271:'_task_suspend_internal',284:'_proc_rele',287:'_printf'},
        '_task_suspend_internal':{13:'_place_task_hold'},
        '_place_task_hold':{53:'_task_hold_locked',55:'_task_wait_locked'},
        '_task_hold_locked':{28:'_thread_hold'},
        '_thread_hold':{12:'_thread_set_apc_ast'},
        '_thread_set_apc_ast':{26:'_cause_ast_check',29:'_ast_propagate'},
        '_task_wait_locked':{8:'_current_thread',21:'_thread_wait'},
        '_thread_wait':{68:'_cause_ast_check'},
        BOOT:{10:'_ast_taken_user',107:'_recount_enter_user',128:'_linux64_el0_run'},
        '_ast_taken_user':{34:'_ast_pending',41:'_ml_set_interrupts_enabled',59:'_bsd_ast',71:'_thread_apc_ast'},
        '_thread_apc_ast':{36:'_assert_wait',44:'_thread_block'},
        '_sleh_synchronous':{300:'_inspect_data_abort',306:'_handle_user_abort'},
        '_handle_user_abort':{191:'_exception_triage'},
        '_linux64_el0_exception':{266:'_sleh_synchronous'},
        '_linux64_el0_vectors':{610:'_linux64_el0_exception'},
    }
    for name,calls in edges.items():
        data=code(name,max(calls)+1)
        for i,callee in calls.items():
            need(data[i].mnemonic=='bl' and int(data[i].op_str[1:],16)==names[callee]==standalone[callee],
                 'call differs: '+name+' -> '+callee)
    waits=code('_task_wait_locked',22)
    need(waits[17].op_str=='x21, x20' and waits[18].mnemonic=='b.eq' and
         int(waits[18].op_str[1:],16)==waits[14].address and
         waits[20].op_str=='w1, #0','thread_wait policy changed')
    hold=code('_thread_set_apc_ast',15)
    need(hold[12].op_str=='x8, x19, #0x454' and hold[13].op_str=='w9, #0x20' and
         hold[14].mnemonic=='ldset','APC changed')
    fast=code('_linux64_el0_vectors',548)
    need(fast[526].mnemonic=='ccmn' and fast[547].mnemonic=='eret','timer vector changed')
    orig=code(BOOT,184)
    need(sum(i.mnemonic=='bl' and i.op_str=='#'+hex(names['_ast_taken_user']) for i in orig)==1,
         'wrong return sequence')
    return names,orig,edges


def read_obj(path):
    # Mach-O section metadata only. Do not load, mutate or link the object.
    data=path.read_bytes()
    magic,cpu,sub,kind,count=struct.unpack_from('<5I',data)
    need((magic,cpu,sub&255,kind)==(0xfeedfacf,0x100000c,2,1),'arm64e object required')
    offset=32
    for _ in range(count):
        cmd,size=struct.unpack_from('<II',data,offset)
        if cmd==0x19:
            for index in range(struct.unpack_from('<I',data,offset+64)[0]):
                sec,seg,va,n,at=struct.unpack_from('<16s16sQQI',data,offset+72+80*index)
                if sec.rstrip(b'\0')==b'__text' and seg.rstrip(b'\0')==b'__TEXT':
                    need(va==0,'unexpected relocatable section address')
                    return data[at:at+n]
        offset+=size
    raise ValueError('missing __text')


def relocations(file):
    text=subprocess.check_output(['llvm-objdump-21','--macho','--reloc',file],text=True)
    lines=text.split('Relocation information (__TEXT,__text)')[1].split('Relocation information')[0]
    return {int(line[0],16):(line[4],line[6]) for line in
            (r.split() for r in lines.splitlines()) if len(line)==7 and re.fullmatch('[0-9a-f]{8}',line[0])}


def compare(names,original,patched):
    file=OBJ/'sleh.o'
    pin(file,'168bab17ced048db9b065a4712cadb2d213a3828ded1a6eb28537eeebcba17e8')
    local=checked_symbols(file)
    start=local[BOOT]
    raw=read_obj(file)
    rels=relocations(file)
    masks={'BR26':0x03ffffff,'PAGE21':0x60ffffe0,'PAGOF12':0x003ffc00}
    affected=0
    for i,op in enumerate(original):
        index=start+i*4
        word=struct.unpack_from('<I',raw,index)[0]
        mask=0
        if index in rels:
            tag,s=rels[index]
            mask=masks[tag]
            affected+=1
            if tag=='BR26':
                # Local static copies such as _linux64_call2 occur in several
                # translation units. Resolve this object's copy relative to BOOT.
                target=names[BOOT]+local[s]-start if s in local else names[s]
                need(int(op.op_str[1:],16)==target, 'call target changed '+s)
        need(not ((word^int.from_bytes(op.bytes,'little'))&~mask), 'instruction drift '+str(i))
    need(affected==44,'unexpected relocation count')
    raw=read_obj(patched)
    syms=checked_symbols(patched)
    base=syms[BOOT]
    jump=relocations(patched)
    for i,target in ((9,'_ml_set_interrupts_enabled'),(10,'_ast_taken_user'),
                     (12,'_ml_set_interrupts_enabled'),(13,'_ast_pending')):
        need(jump[base+i*4]==('BR26',target),'candidate call changed')
    # Two real backward branches to the same AST service; bit 5 matches
    # the live kernel's thread hold. No extra unverified helper in the gate.
    words=struct.unpack_from('<7I',raw,base+11*4)
    need(words[0]==0x52800000 and words[3:]==(0xb9400008,0x35ffff68,0xb9445668,0x372fff28),
         'candidate AST resample changed')
    return dict(original_instructions=len(original), relocation_fields=affected,
                candidate_instructions=(syms['_linux64_tracing']-base)//4,
                ast_back_edges=2, candidate_function_sha256=sha256(raw[base:syms['_linux64_tracing']]).hexdigest())


def replay(work,changed):
    for mode,src in [('original',SRC),('candidate',changed)]:
        code=src.read_text().split('linux64_thread_bootstrap_return(void)\n{',1)[1]
        prefix=code.split('static int reported;\n',1)[1].split('if (linux64_svc_thread ==',1)[0]
        need(0<len(prefix)<700 and 'ast_taken_user();' in prefix,'return body changed')
        (work/(mode+'.inc')).write_text(prefix)
    cc=work/'replay'
    subprocess.run(['cc','-std=c11','-O1','-Wall','-Wextra','-Werror','-fsanitize=undefined',
                    '-fno-sanitize-recover=all','-I',work,ROOT/'tests/test_rec_halt_ast.c','-o',cc],
                    env=dict(os.environ,TMPDIR=str(work)),check=True)
    return subprocess.check_output([cc],text=True).strip()


def main(output, check_paths=False):
    need(not os.path.lexists(output) and output.resolve()==output.absolute() and
         output.absolute().is_relative_to(ART/'rec-halt-offline'),'use a new folder under out/rec-halt-offline')
    output=output.absolute()
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as t:
        work=Path(t)
        names,orig,edges=kernel_test()
        src=project(work)
        result=work/'result'
        result.mkdir()
        obj=result/'sleh.o'
        compile_one(src,obj)
        need(not any(str(loc).encode() in obj.read_bytes() for loc in (work,ROOT)),
             'local paths embedded in object')
        need(b'out/rec-halt-offline/' not in obj.read_bytes(), 'scratch directory retained')
        info=compare(names,orig,obj)
        if check_paths:
            again=work/'distinct-length'
            again.mkdir()
            cross=again/'second.o'
            compile_one(project(again),cross)
            need(cross.read_bytes()==obj.read_bytes(),'path-dependent arm64e object')
            info['identical_paths']=2
        info.update(kernelcache_sha256=HEAD,paired_kernel=digest(KIT/'kernel-k27.macho'),
                    original_sleh=digest(SRC), patched_sleh=digest(src),
                    candidate_obj=digest(obj), calls=edges, replay=replay(work,src),
                    linked=False, deployed=False)
        (result/'result.json').write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
        need(not os.path.lexists(output),'output occupied')
        result.rename(output)
        print(info['replay'])


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output',type=Path)
    ap.add_argument('--check-paths',action='store_true')
    args=ap.parse_args()
    main(args.output,args.check_paths)
