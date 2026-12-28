#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Match only the authorized boot window and anonymize the shutdown timeline."""
from pathlib import Path
import argparse
import json
import re
import runpy

HERE=Path(__file__).resolve().parent
R=runpy.run_path(str(HERE/'replay.py'))
need=R['need']
EXPECTED=('panic_with_options','proc_prepareexit','exit_with_reason','postsig_locked','bsd_ast',
          'ast_taken_user','linux64_thread_bootstrap_return','thread_exception_return',
          'exception_triage_thread','handle_user_abort','sleh_synchronous','linux64_el0_exception','linux64_el0_vectors')
MARKS={'reboot':'reboot: pid 1 launchd opt 0x8 error 0',
       'hold_returned':'xnu] continuing',
       'system':'vfs_unmountall(system) start',
       'data':'unmount(0) /System/Volumes/Data',
       'pid1_exit':'pid 1 exited -- exit reason namespace 2 subcode 0xa',
       'panic':'xnu: XNU panic:'}


def incident(log,stack):
    R['pin'](stack,'c17a50d837c47a13af76d82945a14747bf41a801ecd3090b403bdcf490d60aad')
    names,_,_=R['kernel_test']()
    events={}
    frames=[]
    with log.open('rb') as stream:
        for raw in stream:
            match=re.match(rb'^\[\s*(\d+)\.(\d{6})\]',raw)
            if not match or not 9149<=int(match[1])<=9167:
                continue
            stamp=int(match[1])*1000000+int(match[2])
            for key,marker in MARKS.items():
                if marker.encode() in raw:
                    need(key not in events,'ambiguous marker '+key)
                    events[key]=stamp
            if 'panic' in events and (address:=re.search(rb'xnu:\s+frame (0x[0-9a-f]+)',raw)):
                frames.append(int(address[1],16))
    need(list(events)==list(MARKS) and list(events.values())==sorted(events.values()),'incorrect boot order')
    slots={}
    for row in stack.read_text().splitlines():
        addr,name,delta=row.split()
        need(int(addr,16)==names[name]+int(delta),'different symbol '+name)
        slots[name[1:]]=int(delta)
    need(tuple(slots)==EXPECTED and frames[1:1+len(slots)]==[names['_'+name]+offset for name,offset in slots.items()],
         'stack or boot mismatch')
    return dict(kernelcache=R['HEAD'],events_us=events,offsets=slots,
                return_to_data_us=events['data']-events['hold_returned'],
                data_to_exit_us=events['pid1_exit']-events['data'],
                task_suspend_result=None,abort_timestamp=None,vm_fault_result=None)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('log',type=Path)
    ap.add_argument('stack',type=Path)
    args=ap.parse_args()
    print(json.dumps(incident(args.log.resolve(),args.stack.resolve()),indent=2))
