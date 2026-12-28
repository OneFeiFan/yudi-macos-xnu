#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check parent start and the 26B123 debounce path without running a device."""
from hashlib import sha256
import argparse
import json
from pathlib import Path
import runpy

SOURCE=Path(__file__).resolve().parents[1]/'tools/boot-menu/wifi/queue/logger'


def check(kernel, publication, logger):
    import capstone as cs
    def need(ok, what):
        if not ok: raise ValueError(what)
    old=(publication/'publish.json').read_bytes()
    need(sha256(old).hexdigest()=='c54d8704b77df7973180135fa52763edfeef05b73d7d262f3ca705c6dd6ae86c',
         'publication receipt changed')
    previous=json.loads(old)
    receipt=json.loads((logger/'logger.json').read_bytes())
    raw=(logger/'kc.bin').read_bytes()
    need(previous['kc']==sha256((publication/'kc.bin').read_bytes()).hexdigest()==receipt['publish']
         and receipt['schema']=='rec-queue-logger-v1' and receipt['kc']==sha256(raw).hexdigest() and
         receipt['inputs']==runpy.run_path(str(SOURCE/'link.py'))['inputs'](), 'mismatched candidate')
    need({k for k in previous if receipt.get(k)!=previous[k]}=={'schema','inputs','objects','kc'} and
         previous['objects'].keys()==receipt['objects'].keys() and
         {k for k,v in previous['objects'].items() if receipt['objects'][k]!=v}=={'controller-probe.o'},
         'unexpected object delta')
    kc=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache'](raw)
    names={s:v for group in ('com.apple.kernel','com.apple.iokit.IO80211Family')
           for s,k,_,_,v in kc.symbols(kc.macho(group)) if v and k & 14==14}
    md=cs.Cs(cs.CS_ARCH_ARM64,cs.CS_MODE_ARM)

    def code(name,count):
        a=names[name]
        p=kc.file_offset(a)
        ops=list(md.disasm(kc.data[p:p+4*count],a))
        need(len(ops)==count, 'truncated '+name)
        return ops

    def op(ops,position,expected):
        item=ops[position]
        need(item.mnemonic+' '+item.op_str==expected,f'changed instruction {position}: {expected}')

    def target(ops,position,branch):
        need(ops[position].mnemonic==branch,f'different instruction {position}')
        return int(ops[position].op_str.rsplit('#',1)[1],16)

    # The error from allocating the monitor must actually prevent parent
    # start. A mere null check on a logging/debug path would not prove that.
    monitor='__ZN24IO80211ControllerMonitor'
    wlan='__ZN17IO80211Controller'
    ctor=monitor+'25withControllerAndProviderEP17IO80211ControllerP9IOService'
    factory=code(ctor,58)
    op(factory,36,'ldr x9, [x16, #0x138]')
    op(factory,52,'mov x19, #0')
    op(factory,53,'mov x0, x19')
    create=wlan+'17createIOReportersEP9IOService'
    report=code(create,51)
    need(target(report,35,'bl')==names[ctor] and target(report,38,'cbz')==report[41].address,
         'changed monitor result')
    op(report,45,'mov w0, #0x2bc')
    op(report,46,'movk w0, #0xe000, lsl #16')
    parent=code(wlan+'5startEP9IOService',154)
    need(target(parent,137,'bl')==names[create] and target(parent,138,'cbz')==parent[152].address
         and target(parent,141,'b')==parent[144].address,'different parent result')
    op(parent,145,'mov w20, #0')
    op(parent,146,'mov x0, x20')

    # Conditions under which the family cannot allocate its linkdown timer.
    t='__ZN18IO80211TimerSource'
    args='E26IO80211TimerSourcePriorityP8OSObjectP16IO80211WorkQueuePFvS2_PS_E'
    alloc=code(t+'15allocWithParams'+args,64)
    op(alloc,39,'ldr x9, [x16, #0x298]')
    op(alloc,43,'mov x3, x21')
    op(alloc,44,'mov x4, x20')
    op(alloc,57,'mov x19, #0')
    init=code(t+'4init'+args,36)
    for pos in (7,8,22):
        need(target(init,pos,'cbz')==init[33].address,'changed timer validation')
    op(init,10,'tst w1, #0xfffffffd')
    op(init,11,'mov w8, #0xff')
    op(init,12,'csinc w1, w8, wzr, ne')
    op(init,16,'ldr x8, [x8, #0x250]')
    op(init,26,'ldr x8, [x8, #0x170]')
    op(init,31,'blraa x8, x17')
    op(init,32,'mov w0, #1')
    base='__ZN18IOTimerEventSource'
    # This is the hosted kernel, not the earlier stock root image.
    # Driver instructions stay paired, the root IOKit build has its own offsets.
    op(code(base+'4initEjP8OSObjectPFvS1_PS_E',18),12,'ldr x5, [x16, #0x1e0]')
    real=code(base+'4initEP8OSObjectPFvS1_PS_E',52)
    op(real,35,'ldr x9, [x16, #0x1d8]')
    op(real,40,'ldr x8, [x19, #0x48]')
    need(target(real,41,'cbz')==real[48].address,'changed timer allocation failure')
    op(real,48,'mov w0, #0')
    call=code(base+'14setTimeoutFuncEv',95)
    op(call,41,'cmp w11, #0xff')
    need(target(call,78,'bl')==names['_thread_call_allocate_with_options'],'changed timer allocator')
    op(call,79,'str x0, [x19, #0x48]')
    slots={
        names['__ZTV24IO80211ControllerMonitor']+16+0x138:
            names[monitor+'29initWithControllerAndProviderEP17IO80211ControllerP9IOService'],
        names['__ZTV18IO80211TimerSource']+16+0x298:names[t+'4init'+args],
        names['__ZTV18IO80211TimerSource']+16+0x1e0:names[base+'4initEP8OSObjectPFvS1_PS_E'],
        names['__ZTV18IO80211TimerSource']+16+0x1d8:names[base+'14setTimeoutFuncEv'],
        names['__ZTV18IOTimerEventSource']+0x250:names[base+'4initEjP8OSObjectPFvS1_PS_E'],
        names['__ZTV10IOWorkLoop']+0x170:names['__ZN10IOWorkLoop14addEventSourceEP13IOEventSource'],
    }
    need({s:d for s,_,d,*_ in kc.chained_sites() if s in slots}==slots, 'timer or monitor ABI changed')
    return dict(kc=receipt['kc'],changed=['controller-probe.o'],null_logger_monitor_error='0xe00002bc',
                log_imports=receipt['logger']['imports'],timer_needs=['queue','callback','timer init','thread call'],
                timer_attach_result_checked=False,runtime_checked=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('kernel','publication','logger'):
        parser.add_argument(name,type=Path)
    print(json.dumps(check(**vars(parser.parse_args())),sort_keys=True))
