#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Conditional conclusions from the pinned pre-trace guest. No raw device log output."""
import json
from pathlib import Path
import runpy

import capstone as cs

R=runpy.run_path(str(Path(__file__).resolve().with_name('runtime.py')))
pin,need=R['pin'],R['need']


def evidence():
    prior=R['TRACE']['PRIOR']
    cache=prior['GUEST']
    pin(cache,R['OLD_KC'])
    report=R['ROOT']/'out/rec-halt-offline/incident.json'
    pin(report,'19fd081c87df8bb66209eeb9c4982209bc0721a8eed4dc86a68449e79d2c204e')
    incident=json.loads(report.read_bytes())
    need(incident['kernelcache']==R['OLD_KC'] and incident['offsets']['handle_user_abort']==768
         and incident['offsets']['exception_triage_thread']==2352 and
         incident['offsets']['ast_taken_user']==240 and incident['vm_fault_result'] is None,
         'not the old shutdown')
    kc=R['TRACE']['G']['PARSER'](cache.read_bytes())
    syms={s:v for s,t,_,_,v in kc.symbols(kc.macho('com.apple.kernel')) if v and t&14==14}
    decoder=cs.Cs(cs.CS_ARCH_ARM64,cs.CS_MODE_ARM)
    by_addr={v:k for k,v in syms.items()}

    def at(name,start,rows):
        n=len(rows)
        pos=syms[name]+4*start
        raw=kc.file_offset(pos,n*4)
        inst=list(decoder.disasm(kc.data[raw:raw+n*4],pos))
        need(len(inst)==n,'missing instruction')
        for i,(op,want) in enumerate(zip(inst,rows)):
            got=(op.mnemonic,op.op_str)
            if isinstance(want,str):
                need(op.mnemonic=='bl' and by_addr[int(op.op_str[1:],16)]==want,
                     'different call '+name)
            else:
                code,arg=want
                if isinstance(arg,int):
                    arg='#'+hex(syms[name]+4*arg)
                need(got==(code,arg),'different edge '+name+' '+str(start+i))

    fault='_handle_user_abort'
    at(fault,78,['_vm_fault$XNU_INTERNAL',('mov','x23, x0')])
    at(fault,84,[('cmp','w23, #0xd'),('b.le',98),('cmp','w23, #0xe'),('b.eq',99),
                 ('cmp','w23, #0x39'),('b.ne',172)])
    at(fault,96,['_exit_with_fatal_exception_and_notify','_thread_exception_return',
                ('cbnz','w23, #'+hex(syms[fault]+4*127))])
    at(fault,111,[('retab','')])
    at(fault,127,[('cmp','w23, #5'),('b.ne',172)])
    at(fault,136,['_panic'])
    at(fault,172,[('sxtw','x8, w23'),('stp','x8, x19, [sp, #0x18]')])
    at(fault,187,[('mov','w8, #0x201'),('csinc','w0, w8, wzr, ne'),
                  ('add','x1, sp, #0x18'),('mov','w2, #2'),'_exception_triage'])
    at('_exception_triage_thread',587,['_thread_exception_return'])
    ux='_handle_ux_exception'
    at(ux,17,['_machine_exception'])
    at('_machine_exception',0,[('cmp','w0, #3'),('mov','w8, #8'),('csel','w8, w8, wzr, eq'),
                                ('cmp','w0, #2'),('mov','w9, #4'),('csel','w0, w9, w8, eq'),('ret','')])
    at(ux,94,[('cmp','w23, #1'),('b.eq',112)])
    at(ux,112,[('cmp','x19, #1'),('mov','w8, #0xa'),('cinc','w24, w8, eq'),('b',20)])
    at(ux,22,[('cmp','x19, #2'),('b.ne',62),('cmp','w24, #0xa'),('b.ne',62)])
    at(ux,49,[('mov','w24, #0xb')])
    at(ux,66,[('mov','x1, x24'),('mov','x2, x19'),('mov','w3, #1'),'_threadsignal'])
    return dict(kc=incident['kernelcache'],direct_fault_seen=None,ux_delivery_seen=None,
                return_codes_excluded_if_direct=[0,5,14,57],first_pass_bad_access={
                    'code_1':11,'other_codes':10,'protection_error_on_stack_can_become':11},
                seen_fatal_signal=10,actual_code=None,actual_thread=None,
                cannot_distinguish=['object_error','protection','alignment','other_delivery'])


if __name__=='__main__':
    print(json.dumps(evidence(),sort_keys=True,indent=2))
