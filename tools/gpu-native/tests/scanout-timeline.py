#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Join REC scanout samples to desktop KGSL batches. Offline, no surface attribution."""
import argparse
import json
from pathlib import Path
import re
from statistics import median

# Both counter domains on yudi are 19.2 MHz. printk local_clock and ftrace
# boot are NOT the same clock. Use KGSL's own counter sample and sec.usec
# (an integer microsecond field which is not padded to six places).
HZ = 19.2  # ticks/us


def batches(trace):
    runs = {}
    # Confirm the submitting process in this capture. The bridge owns a
    # separate context. KGSL may issue some of the jobs via its dispatcher.
    desktop = set()
    for row in trace.splitlines():
        if 'kgsl_issueibcmds:' in row and 'yudi-gpu-' in row and 'result=0 type=VK' in row:
            desktop.add(int(re.search(r' ctx=(\d+) ', row).group(1)))
        event = re.search(r' (\d+\.\d+): adreno_cmdbatch_(submitted|retired): (.*)', row)
        if not event:
            continue
        boot, what, rest = event.groups()
        fields = dict(re.findall(r'(\w+)=([^ ,]+)', rest))
        if fields['ctx_prio'] != '4':
            continue
        key = (int(fields['ctx']), int(fields['ts']))
        if what == 'submitted':
            sec, usec = fields['time'].split('.')
            when = int(sec)*1000000 + int(usec)
            if key in runs:
                raise ValueError('ambiguous submission after reset')
            runs[key] = {'id': key, 'ticks': int(fields['ticks']), 'printk_us': when,
                         'boot_us': round(float(boot)*1e6)}
        elif key in runs:
            entry = runs[key]
            tick = entry['ticks']
            start, end = int(fields['start']), int(fields['retire'])
            if not tick <= start <= end or fields.get('recovery') != 'none':
                continue
            entry.update(begin=entry['printk_us']+(start-tick)/HZ,
                         end=entry['printk_us']+(end-tick)/HZ,
                         done_us=round(float(boot)*1e6))
    jobs = [r for r in runs.values() if 'end' in r]
    if any(j['id'][0] not in desktop for j in jobs):
        raise ValueError('unconfirmed desktop context')
    return sorted(jobs, key=lambda j: j['printk_us'])


def samples(kernel):
    for row in kernel.splitlines():
        hit = re.match(r'\[\s*(\d+\.\d+)\].*YUDI_SCANOUT_(READ|OVERLAP) sid=(\d+) (.*)', row)
        if not hit:
            continue
        clock, kind, sid, rest = hit.groups()
        a, b = re.search(r' t=(\d+)/(\d+)', rest).groups()
        if kind == 'READ':
            kind = 'rejected' if 'serial=0 ' in rest else 'published'
        else:
            kind = 'conflict'
        yield kind, int(sid), round(float(clock)*1e6), int(a)/HZ, int(b)/HZ


def analyse(folder):
    kernel = (folder/'kernel.tail').read_text(errors='replace')
    trace = (folder/'kgsl.trace').read_text(errors='replace')
    if not re.search(r'entries-in-buffer/entries-written: (\d+)/\1\b', trace):
        raise ValueError('incomplete KGSL trace')
    if '[boot]' not in (folder/'baseline.log').read_text():
        raise ValueError('unknown trace clock')
    rows = list(samples(kernel))
    timeline = batches(trace)
    if not rows or not timeline:
        raise ValueError('no samples or desktop jobs')
    rejects = [row for row in rows if row[0]=='rejected']
    if not rejects:
        raise ValueError('need a rejected READ in this tail')
    clocks = [t-end for kind,sid,t,start,end in rows if kind=='published']
    if len(clocks)<8:
        raise ValueError('insufficient matched clocks')
    # printk follows copyEnd, with variable scheduling and diagnostic latency.
    # The lower envelope estimates clock offset. The median probes sensitivity.
    offset = min(clocks)
    mid = median(clocks)
    deltas = [j['printk_us']-j['boot_us'] for j in timeline]
    adjust = median(deltas)
    trace_end = max(j['done_us'] for j in timeline)+adjust
    if abs(mid-offset)>200:
        raise ValueError('unstable guest clock anchors')
    result = dict(boot_to_printk_us=adjust, anchor_spread_us=round(mid-offset,2),
                  clock_samples=len(clocks), trials=[], rejects=[])
    for shift in (-100, 0, mid-offset, 100):
        stats = {k:[0,0] for k in ('rejected','conflict','published')}
        for kind,sid,t,start,end in rows:
            x,y=start+offset+shift,end+offset+shift
            if x < timeline[0]['printk_us'] or y > trace_end:
                continue
            active=[j for j in timeline if max(x,j['begin'])<min(y,j['end'])]
            stats[kind][0] += bool(active)
            stats[kind][1] += 1
            if kind == 'rejected' and shift==0:
                result['rejects'].append(dict(sid=sid, printk_us=t, copy=[round(x),round(y)],
                   jobs=[dict(ctx=j['id'][0],seq=j['id'][1],active=[round(j['begin']),round(j['end'])],
                              submitted_us=j['printk_us'], lead_us=round(x-j['printk_us']),
                              overlap_us=round(min(y,j['end'])-max(x,j['begin'])),
                              retire_notification_us=round(j['done_us']+adjust)) for j in active]))
        result['trials'].append(dict(shift_us=round(shift,2),overlap_and_total=stats))
    if len(result['rejects'])!=len(rejects):
        raise ValueError('trace does not cover rejection')
    witnesses = [dict(re.findall(r'(\w+)=(\w+)',x)) for x in kernel.splitlines() if 'YUDI_SCANOUT_BYTES sid=' in x]
    result['bytes'] = dict(records=len(witnesses),
        changed_source=sum(r['first']!=r['after'] for r in witnesses),
        changed_slot=sum(r['first']!=r['readback'] for r in witnesses),
        transient=sum(r['found']=='0' and r['equal']=='0' and r['first']==r['readback']==r['after'] for r in witnesses))
    return result


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures',nargs='+',type=Path)
    args=parser.parse_args()
    for folder in args.captures:
        print(json.dumps(analyse(folder),sort_keys=True))
