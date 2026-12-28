#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Decode a single scoped halt, retaining neither user addresses nor raw lines."""
import argparse
import json
from pathlib import Path
import re
import sys

TOKEN='YUDI_HALT_TRACE1 '
START='reboot: pid 1 launchd opt 0x8 error 0'
EXIT='pid 1 exited -- exit reason namespace 2 subcode 0xa'
FAULT=re.compile(r'F tid=([0-9]{1,20}) begin=([0-5]) end=([1-5]) apc=([012])/([01]) '
                 r'vm=(-1|[0-9]{1,10}) code=([0-9]{1,10}) fsc=([0-9]{1,2}) write=([01])')
REPORT=re.compile(r'R reason=([012]) stage=([1-5]) owner=([0-9]{1,20}) tid=([0-9]{1,20}) kr=(-1|[0-9]{1,10})')
KERN={0:'SUCCESS',1:'INVALID_ADDRESS',2:'PROTECTION_FAILURE',3:'NO_SPACE',
      4:'INVALID_ARGUMENT',5:'FAILURE',6:'RESOURCE_SHORTAGE',9:'MEMORY_FAILURE',
      10:'MEMORY_ERROR',14:'ABORTED'}
STAGE=('before_publication','before_hold','hold_call_window','after_hold',
       'system_unmount_window','system_unmount_returned')


def require(condition, why):
    if not condition:
        raise ValueError(why)


def result(value):
    if value==-1:
        return None
    require(0<=value<2**31,'invalid kernel status')
    return dict(code=value, name='KERN_'+KERN[value] if value in KERN else None)


def fault(m):
    tid,begin,end,a,b,vm,code,fsc,write=map(int,m.groups())
    require(0<tid<2**64 and begin<=end and (begin==0)==(a==2),'bad abort identity or stage')
    # Only the unresolved direct vm_fault path assigns its status to codes[0].
    # SUCCESS and ABORTED returned already. KERN_FAILURE panics earlier.
    require(fsc<64 and code<2**31 and
            (vm==-1 or (vm==code and vm not in (0,5,14))),'impossible direct vm_fault')
    return dict(tid=tid,begin=STAGE[begin],end=STAGE[end],apc_entry=None if a==2 else bool(a),
                apc_triage=bool(b),vm_fault=result(vm),exception_code=code,
                fsc=fsc,write=bool(write))


def decode(lines):
    started=False
    exited=False
    panicked=False
    failed=None
    returned=None
    suspended=None
    faults=[]
    for raw in lines:
        line=raw.decode('utf-8','replace').rstrip('\r\n')
        if 'fki: xnu] reboot: pid ' in line:
            require(not started and line.endswith('fki: xnu] '+START),'not one normal PID 1 halt')
            started=True
            continue
        if TOKEN.strip() in line:
            require(started and not panicked and line.count(TOKEN)==1,'marker outside halt or malformed')
            # Never treat console echo or a partial write as a guest event.
            match=re.fullmatch(r'\[\s*[0-9]+\.[0-9]{6}\]\s+fki: xnu\] '+TOKEN+r'(.+)',line)
            require(match,'invalid guest marker')
            msg=match[1]
            m=FAULT.fullmatch(msg)
            if m:
                require(not failed and len(faults)<16,'late or excessive faults')
                faults.append(fault(m))
                continue
            m=REPORT.fullmatch(msg)
            require(m,'malformed stage record')
            reason,stage,owner,tid,kr=map(int,m.groups())
            require(0<tid<2**64 and owner<2**64 and (owner==0)==(stage<2) and
                    (kr==-1)==(stage<3),'impossible suspension state')
            hold=dict(caller_tid=owner or None, result=result(kr))
            require(suspended is None or suspended==hold,'conflicting owner or result')
            suspended=hold
            if reason==0:
                require(not returned and not failed and stage==5 and tid==owner,
                        'invalid system unmount return')
                returned=tid
            else:
                require(not failed and (not returned or stage==5),'conflicting exit')
                failed=dict(sigbus=reason==1,tid=tid,stage=STAGE[stage])
            continue
        if 'fki: xnu] '+EXIT+',' in line or line.endswith('fki: xnu] '+EXIT):
            require(started and failed and failed['sigbus'] and not exited and not panicked,
                    'unpaired signal evidence')
            exited=True
        if 'fki: xnu: XNU panic:' in line:
            require(started and not panicked,'unpaired panic')
            panicked=True
    require(started and suspended is not None,'no complete diagnostic report')
    if not failed:
        require(returned and not panicked and not faults,'unresolved system unmount')
        return dict(state='unmount_returned',hold=suspended,confirmed_halt=False)
    require(failed['sigbus'] and exited and panicked,'missing PID 1 SIGBUS and panic sequence')
    require(all(STAGE.index(f['end'])<=STAGE.index(failed['stage']) for f in faults),
            'abort after reported exit')
    aligned=len(faults)==1 and faults[0]['tid']==failed['tid']
    same=None
    if aligned and suspended['caller_tid'] is not None:
        same=faults[0]['tid']==suspended['caller_tid']
    return dict(state='one_same_tid' if aligned else 'unresolved',hold=suspended,exit=failed,
                faults=faults,same_as_hold_thread=same,confirmed_cause=False)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('window',type=Path,help='one boot segment, from reboot event through panic or return')
    path=cli.parse_args().window
    try:
        with path.open('rb') as f:
            report=decode(f)
    except ValueError as e:
        print('incomplete: '+str(e),file=sys.stderr)
        return 2
    print(json.dumps(report,sort_keys=True,indent=2))
    return int(report['state']=='unresolved')


if __name__=='__main__':
    raise SystemExit(main())
