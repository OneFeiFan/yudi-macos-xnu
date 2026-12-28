#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair one offline REC capture with its ANCHOR1 receipt. No raw addresses in reports."""
from pathlib import Path
import argparse
from itertools import combinations_with_replacement
import json
import re
import runpy
import struct
import tarfile

HERE = Path(__file__).resolve().parent
EXT = runpy.run_path(str(HERE.parent/'extents/read.py'))
END, M, require, SIZES = (EXT[k] for k in ('END','M','require','SIZES'))
REC = END['REC']
FIELDS = ('first_mib span_mib low_mib largest_mib touch_mib ready_mib kept gaps '
          'n32 n16 n8 n4 n2').split()
LINE = re.compile(END['STAMP']+r'(?:fki: (?:xnu: )?)?YUDI_FKI_ANCHOR1 stop=([a-z]+)'+
                  ''.join(' '+k+r'=([0-9]{1,5})' for k in FIELDS)+'$')


def possible_low(t, a):
    # The fifth low success is at the last size. Older low holds may have
    # started even before the first complete 64 MiB group.
    depth = t['oom']
    size = SIZES[depth]
    total, longest, touch = (a[k] for k in ('low_mib','largest_mib','touch_mib'))
    if not (size <= longest <= total and 0 <= touch <= longest):
        return False
    for old in combinations_with_replacement(SIZES[:depth+1],4):
        lengths = old+(size,)
        if sum(lengths)!=total or max(lengths)>longest:
            continue
        # Only test the disclosed geometry. No PA can be inferred from this.
        states={(0,0)}
        for value in lengths:
            states |= {(m+value,n) for m,n in states} | {(m,n+value) for m,n in states}
        if (longest,0 if touch==longest else touch) in states:
            return True
    return False


def analyze(launch, kernel, profile, session=None):
    log, probe = END['split_session'](launch,kernel,session)
    rows = [s for s in log.splitlines() if 'YUDI_FKI_ANCHOR' in s]
    copies = [s for s in launch.splitlines() if 'YUDI_FKI_ANCHOR' in s]
    require(not copies or copies==rows, 'mixed ANCHOR1 copies')
    require(not any(m in launch+log for m in ('YUDI_FKI_TAIL','YUDI_FKI_LAYOUT')),
            'mixed allocation paths')
    if not rows:
        result=EXT['analyze'](launch,kernel,profile,session)
        require((result['extents'] or {}).get('stop')!='low','missing low receipt')
        result['anchor']=None
        return result
    matches=[LINE.fullmatch(s) for s in rows]
    require(len(matches)==1 and matches[0], 'expected one complete ANCHOR1')
    when, stop, *values=matches[0].groups()
    a=dict(zip(FIELDS,map(int,values)),stop=stop)
    start, trace = END['read_end'](log)
    boot, cpus=profile
    account = REC['account'](probe,boot,budget_only=True)
    require(trace['stop']=='oom64' and not trace['rc'] and trace['bins'][64]['oom']
            and trace['goal_mib']==account['goal_mib'] and cpus==account.get('requested_cpus',4)
            and trace['guard_kib']==account['host_guard_mib']*1024
            and trace['min_free_kib']<=int(REC['one'](r'^FKI_BUDGET total_kb=(\d+) ',probe)),
            'wrong paired budget')
    END['check_counts'](trace,boot)
    extrows=[s for s in log.splitlines() if 'YUDI_FKI_EXTENTS' in s]
    ecopies=[s for s in launch.splitlines() if 'YUDI_FKI_EXTENTS' in s]
    require(len(extrows)==1 and (not ecopies or ecopies==extrows),'wrong EXTENTS1 count')
    stamp,t=EXT['extents'](extrows[0],trace)
    require(t['stop']=='low' and possible_low(t,a), 'impossible low geometry')
    first = a['first_mib']
    lower = max((i for i,s in enumerate(SIZES) if t[f'n{s}']), default=0)
    counts = [a[f'n{s}'] for s in SIZES]
    n, ready = sum(counts), sum(x*s for x,s in zip(counts,SIZES))
    keep = a['kept']
    require(sum(counts[lower:t['oom']+1])==n and n+1==t['partial']
            and ready==a['ready_mib']<64 and (stop=='empty')==(n==0)
            and stop in ('accepted','window','layout','guard','empty')
            and keep==(n if stop=='accepted' else 0), 'impossible retained pieces')
    delta = ready if keep else 0
    span0, gap0 = a['span_mib'], t['gaps']
    require(first in trace['bins'] and trace['bins'][first]['ok']
            and span0<=END['LIMIT'] and span0%2==0
            and span0>=t['final_mib']+2*gap0 and (span0==t['final_mib'])==(not gap0)
            and boot+max(64*M,span0*M//64)<=first*M, 'invalid bootstrap')
    host = [END['FKI'].fullmatch(s) for s in log.splitlines() if 'xnu: FKI ' in s]
    require(all(host) and [r[2] for r in host]==['runs','owned','span'], 'wrong FKI readback')
    nr, owned, span = [int(m[3],16) for m in host]
    require(nr==t['nr']+keep<=EXT['HANDLES']
            and owned==(t['final_mib']+delta)*M<=trace['goal_mib']*M
            and span0*M<=span<=END['LIMIT']*M and not span%(2*M)
            and (keep or span==span0*M) and abs(a['gaps']-gap0)<=keep
            and a['gaps']<min(nr,64) and (span==owned)==(a['gaps']==0)
            and span>=owned+2*M*a['gaps']
            and boot+max(64*M,span//64)<=first*M, 'owner and retained layout disagree')
    guest = [m for s in log.splitlines() if (m:=END['GUEST'].fullmatch(s))]
    idx = [log.index('YUDI_FKI_END1'),log.index(extrows[0]),log.index(rows[0])]
    idx += [log.index(m[0]) for m in host+guest]
    times = [start,stamp,when]+[m[1] for m in host+guest]
    interval=log[idx[0]:idx[-1]]
    require(idx==sorted(idx) and times==sorted(times,key=float) and
            'fki: xnu: guest halted' not in interval and 'fki: xnu: image size ' not in interval,
            'mixed or out-of-order samples')
    result = dict(status='guest_unconfirmed', trace=trace, extents=t, anchor=a, added_mib=delta,
                  owned_mib=owned//M, span_mib=span//M, guest_mib=None,
                  goal_minus_owned_mib=trace['goal_mib']-owned//M, verified_gain_mib=None)
    if guest:
        # Keep the old reader's exact ownership, floor, ceiling and paired CPU
        # checks. This experimental ABI alone permits a partial 2 MiB tail.
        require(len(guest)==2 and guest[0][2]==guest[1][2] and
                [m[3] for m in guest]==['RAM_BYTES','CPU'] and int(guest[0][4])==owned
                and int(guest[1][4])==cpus and owned>=3072*M+boot and not owned%(2*M),
                'unpaired guest receipt')
        result.update(status='paired',guest_mib=owned//M,guest_cpus=cpus)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('boot','kernel','kit'):
        p.add_argument(k,type=Path)
    p.add_argument('--session')
    a=p.parse_args()
    try:
        tag=a.session
        if a.boot.name.startswith('zero-diag-recovery-') and a.boot.name.endswith('.boot.log'):
            name=a.boot.name.removesuffix('.boot.log')
            require(tag in (None,name),'session mismatch')
            tag=name
        r=analyze(a.boot.read_text(),a.kernel.read_text(errors='replace'),REC['boot_profile'](a.kit),tag)
        print(json.dumps(r,indent=2))
        raise SystemExit(int(r['status']!='paired'))
    except (ValueError,OSError,struct.error,tarfile.TarError) as e:
        p.error(str(e))
