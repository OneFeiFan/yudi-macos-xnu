#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Correlate one native controller init failure with the paired 26B123 KC.

Read only. Emit named contracts and booleans, no physical addresses or raw logs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

HERE=Path(__file__).resolve().parent
OLD='2ee97748d8a84378edb7e9dca4ccf3012b1883bc6309c09d62729bfb7d284f07'
NEW=runpy.run_path(str(HERE/'check.py'))['lock']()['kc_sha256']


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def trace(log, base, pc, frames):
    # Accept exactly one relevant fault, a matching image base and the
    # entire observed unwind. Never infer the fault from the last log line.
    text=log.read_text(errors='replace')
    tag='fki: xnu: XNU took a fault it cannot handle; ending the run'
    need(text.count(tag)==1, 'ambiguous or missing kernel fault')
    pre,post=text.split(tag)
    images=re.findall(r'fki: xnu: image vmlow (0x[0-9a-fA-F]+)',pre)
    need(images and int(images[-1],16)==base, 'not a matching unslid image')
    part=post.split('fki: xnu: run stopped',1)[0]
    def rows(label):
        return [int(x,16) for x in re.findall(r'fki: xnu:\s+'+label+r'\s+(0x[0-9a-fA-F]+)',part)]
    need(rows('pc')==[pc] and rows('lr')==[pc-12] and rows('far')==rows('x0')==[0]
         and rows('esr')==[0x96000004] and rows('frame')==frames, 'fault or stack differs')


def verify(parser, path, fixed, log=None):
    data=path.read_bytes()
    need(hashlib.sha256(data).hexdigest()==(NEW if fixed else OLD),'incorrect image')
    image=parser(data)
    md=Cs(CS_ARCH_ARM64,CS_MODE_ARM)
    groups=('com.apple.driver.corecapture','com.apple.iokit.IO80211Family','com.apple.kernel')
    names={n:v for name in groups for n,k,_,_,v in image.symbols(image.macho(name)) if v and k&14==14}
    segments=image.macho('org.xnulinux.driver.XnuEthernet')['segments']
    const,=[s for g in segments if g['name']=='__DATA_CONST' for s in g['sections'] if s['name']=='__const']
    local=range(const['va'],const['va']+const['size'],8)
    expected={
        names['__ZTV9CCLogPipe']+16+0x930:names['__ZN6CCPipe11getProviderEv'],
        names['__ZTV9CCLogPipe']+16+0x5f0:names['__ZN9CCLogPipe5startEP9IOService'],
        names['__ZTV10IOWorkLoop']+16+0x160:names['__ZN10IOWorkLoop14addEventSourceEP13IOEventSource']}
    sites={s:t for s,_,t,*_ in image.chained_sites() if s in local or s in expected}
    need(all(sites.get(s)==t for s,t in expected.items()), 'changed CoreCapture receiver')
    get=names['__ZNK17IO80211Controller11getWorkLoopEv']
    origin,=[s-0x6b8 for s,t in sites.items() if s in local and t==get]

    def ins(address):
        off=image.file_offset(address,4)
        return next(md.disasm(data[off:off+4],address))

    def check(entry, rules):
        for off,rule in rules.items():
            op=ins(entry+off)
            need(op.mnemonic+' '+op.op_str==rule, 'instruction differs at function offset '+hex(off))

    def target(call):
        op=ins(call)
        need(op.mnemonic=='bl','direct call expected')
        return int(op.op_str.lstrip('#'),16)

    log_start=names['__ZN9CCLogPipe5startEP9IOService']
    pc=log_start+0x1d0
    check(pc,{-72:'mov x17, #0x930',-52:'blraa x8, x16',-32:'mov x17, #0x6b8',
              -16:'blraa x8, x16',-12:'mov x17, x0',-8:'ldr x8, [x19, #0x90]',
              -4:'ldr x1, [x8, #0x18]',0:'ldr x16, [x0]',32:'add x8, x16, #0x160'})
    pipe=names['__ZN6CCPipe9startPipeEv']
    check(pipe,{0xcc:'mov x17, #0x5f0',0xe0:'blraa x8, x16'})
    check(get,{20:'mov x17, #0xc98',48:'braa x16, x17'})
    make=sites[origin+8*401]
    check(sites[origin+8*403],{0:'add x8, x0, #0x150',4:'ldapr x0, [x8]',8:'ret '})
    need(target(make+64)==names['__ZN16IO80211WorkQueue9workQueueEv'],'unrelated queue factory')
    check(make,{4:'add x9, x0, #0x150',8:'ldapr x9, [x9]',20:'ret ',
                72:'add x8, x20, #0x150',76:'stlr x0, [x8]'})
    controller=sites[origin+8*190]
    call=controller+(0x1bc if fixed else 0x140)
    open_pipe=target(call)+0x158
    need(target(open_pipe)==pipe,'unrelated logger start call')
    if fixed:
        check(controller,{0x148:'ldr x9, [x16, #0xc88]',0x158:'blraa x9, x17',
                          0x15c:'cbz w0, #'+hex(controller+0x7c),
                          0x180:'ldr x9, [x16, #0x6b8]',0x190:'blraa x9, x17',
                          0x194:'add x8, x19, #0x150',0x198:'ldapr x8, [x8]',
                          0x19c:'cmp x0, x8',0x1a0:'b.ne #'+hex(controller+0x78)})
    elif log:
        tail=[('__ZN9IOService14startCandidateEPS_',0x2d4),
              ('__ZN9IOService15probeCandidatesEP12OSOrderedSet',0x1938),
              ('__ZN9IOService14doServiceMatchEj',0x568),
              ('__ZN15_IOConfigThread4mainEPvi',0x2a4),('_Call_continuation',0x70)]
        frames=[pipe+0xe4,open_pipe+4,call+4]+[names[s]+delta for s,delta in tail]
        trace(log,image.base,pc,frames)
    return dict(kc=NEW if fixed else OLD, implementation='IO80211Controller::getWorkLoop',
                queue_create=401, queue_get=403, provider_workloop=215, receiver='IOWorkLoop::addEventSource',
                explicit_create_and_compare=fixed, observed_matching_null_receiver=bool(log and not fixed))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('kernel','old','new'):
        p.add_argument(key,type=Path)
    p.add_argument('--log',type=Path)
    a=p.parse_args()
    parser=runpy.run_path(str(a.kernel/'scripts/fileset_kc.py'))['Kernelcache']
    print(json.dumps(dict(before=verify(parser,a.old,False,a.log),
                          after=verify(parser,a.new,True)),indent=2))
