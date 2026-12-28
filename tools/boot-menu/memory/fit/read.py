#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Join the post-EXTENTS1 allocation with Linux FIT1 and guest readback."""
from pathlib import Path
import re
import runpy

BASE=runpy.run_path(str(Path(__file__).resolve().parents[1]/'extents/read.py'))
need=BASE['require']
PREFIX=BASE['END']['STAMP']+r'(?:fki: (?:xnu: )?)?YUDI_FKI_'
FIT=re.compile(PREFIX+r'FIT1 rc=(-?\d{1,4}) steps=(\d+) invalid=(\d+) excluded=(\d+) busy=(\d+) tries=(\d+) reclaimed=(\d+) migrated=(\d+)$')
FILL=re.compile(PREFIX+r'FILL1 stop=([a-z_]+) rc=(-?\d{1,4}) calls=(\d+) base_mib=(\d+) final_mib=(\d+) nr=(\d+) gaps=(\d+)$')


def read(log,launch,extrow,t,trace):
    rows=[row for row in log.splitlines() if 'YUDI_FKI_FI' in row]
    copied=[row for row in launch.splitlines() if 'YUDI_FKI_FI' in row]
    need(not copied or copied==rows,'mixed FILL1 copies')
    if t['stop'] not in ('low','oom2'):
        need(not rows,'unexpected fill trigger')
        return None
    need(1<=len(rows)<=257,'missing or excessive fill')
    row=FILL.fullmatch(rows[-1])
    need(row,'damaged FILL1')
    stamp,stop,*values=row.groups()
    rc,calls,before,after,nr,gaps=map(int,values)
    goal=trace['goal_mib']
    need(stop in ('goal','host','slots','guard','span','layout','post_guard') and
         before==t['final_mib']<=after<=goal and (after-before)%64==0 and
         (after==goal)==(stop=='goal'),'impossible FILL1 total')
    kept=(after-before)//64
    rejected=int(stop in ('layout','post_guard'))
    need(nr==t['nr']+kept<=BASE['HANDLES'] and gaps<min(64,nr) and
         abs(t['gaps']-gaps)<=kept and
         calls==kept+rejected+int(stop=='host') and
         (rc<0 if stop=='host' else rc==0),'inconsistent FILL1 result')
    # A guard failure before scanning returns ENOSPC without a FIT1 line.
    records=rows[:-1]
    need(len(records)==calls or (rc==-28 and len(records)==calls-1),'host attempts missing')
    last=float(BASE['EXT'].fullmatch(extrow)[1])
    need(log.index(extrow)<log.index(rows[0]) and
         log.index(rows[-1])<log.index('xnu: FKI runs'),'cross-session fill')
    tries=reclaimed=migrated=0
    for i,line in enumerate(records):
        m=FIT.fullmatch(line)
        need(m,'damaged FIT1')
        when=float(m[1])
        err,steps,invalid,excluded,busy,n,clean,moved=map(int,m.groups()[1:])
        need(last<=when<=float(stamp) and err==(rc if i+1==calls else 0) and
             0<=n<=8 and steps<=4096 and
             steps>=invalid+excluded+busy+16*n and (err or n>0),'inconsistent FIT1')
        tries+=n
        reclaimed+=clean
        migrated+=moved
        last=when
    need(last<=float(stamp),'late EXTENTS1')
    return dict(stop=stop,rc=rc,calls=calls,base_mib=before,final_mib=after,
                nr=nr,gaps=gaps,added_mib=after-before,tries=tries,
                reclaimed_pages=reclaimed,migrated_pages=migrated,
                receipt_time=stamp)


if __name__=='__main__':
    raise SystemExit(BASE['main'](read_fill=read))
