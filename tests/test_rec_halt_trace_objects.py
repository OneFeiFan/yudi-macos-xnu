#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the trace-only object's actual relocations without loading it."""
import argparse
import json
from pathlib import Path
import runpy
import struct

ROOT=Path(__file__).resolve().parents[1]
HALT=ROOT/'tools/boot-menu/cpu-core/halt'
API=runpy.run_path(str(HALT/'replay.py'))
pin=API['pin']
need=API['need']


def calls(obj, start):
    names=API['checked_symbols'](obj)
    base=names['_'+start]
    limit=min((i for i in names.values() if i>base),default=len(API['read_obj'](obj)))
    return [target for a,(tag,target) in sorted(API['relocations'](obj).items())
            if base<=a<limit and tag=='BR26']


def cstring(obj, address):
    # A diagnostic string can shift local Clang symbol numbers. Compare
    # actual NUL-terminated contents, never ignore a relocation.
    data=obj.read_bytes()
    offset=32
    for _ in range(struct.unpack_from('<I',data,16)[0]):
        cmd,size=struct.unpack_from('<II',data,offset)
        if cmd==0x19:
            for n in range(struct.unpack_from('<I',data,offset+64)[0]):
                sec,va,length,start=struct.unpack_from('<16s16xQQI',data,offset+72+n*80)
                if sec.rstrip(b'\0')==b'__cstring' and va<=address<va+length:
                    value,sep,_=data[start+address-va:start+length].partition(b'\0')
                    need(sep,'unterminated string')
                    return value
        offset+=size
    raise ValueError('different literal section')


def audit(folder):
    receipt=json.loads((folder/'record.json').read_bytes())
    pin(folder/'launchd.patch',receipt['patch'])
    need(not receipt['deployed'] and not receipt['linked'] and not receipt['ast_recheck'],'not diagnostic')
    for member,data in receipt['objects'].items():
        pin(folder/(member+'.o'),data['sha'])
    before=API['OBJ']/'sleh.o'
    pin(before,'168bab17ced048db9b065a4712cadb2d213a3828ded1a6eb28537eeebcba17e8')
    after=folder/'sleh.o'
    ret='linux64_thread_bootstrap_return'
    # Compare the entire function plus relocation type/name at each relative offset.
    def routine(obj):
        syms=API['checked_symbols'](obj)
        start,limit=syms['_'+ret],syms['_linux64_tracing']
        def dest(reloc):
            kind,name=reloc
            if name.startswith('l_.str.'):
                return kind,cstring(obj,syms[name])
            return reloc
        return (API['read_obj'](obj)[start:limit],{a-start:dest(v) for a,v in
                API['relocations'](obj).items() if start<=a<limit})
    need(routine(before)==routine(after) and calls(after,ret).count('_ast_taken_user')==1,
         'trace merged into the AST experiment')
    wanted={
        ('sleh','handle_user_abort'):['_vm_fault$XNU_INTERNAL','_proc_selfpid','_thread_tid',
                                      '_printf','_exception_triage'],
        ('kern_shutdown','reboot_kernel'):['_proc_shutdown','_vfs_unmountall']*2,
        ('kern_shutdown','proc_shutdown'):['_thread_tid','_task_suspend_internal'],
        ('kern_exit','proc_prepareexit'):['_yudi_halt_report','_panic_with_options'],
    }
    for (member,fn),targets in wanted.items():
        found=[t for t in calls(folder/(member+'.o'),fn) if t in targets]
        need(found==targets,'unexpected calls in '+fn+': '+str(found))
    return dict(original_return_bytes=len(routine(after)[0]),return_relocations_equal=True,
                calls={k[1]:v for k,v in wanted.items()},deployed=False)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    print(json.dumps(audit(cli.parse_args().folder.resolve()),indent=2))
