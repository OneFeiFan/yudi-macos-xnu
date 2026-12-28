#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Summarize one private REC observation without copying session IDs or disk paths."""
import argparse
import json
from pathlib import Path
import re


def summarize(lines):
    rows = []
    pending = None
    revision = None
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if parts[0] == 'WATCH':
            if revision is not None or len(parts) != 3 or not re.fullmatch('[0-9a-f]{16}', parts[2]):
                raise ValueError('missing or duplicate header')
            revision = parts[2]
        elif parts[0] == 'STATE':
            if pending or not revision:
                raise ValueError('misaligned VM samples')
            pending = {'t':float(parts[1]), 'presented':'status=presented' in parts}
            pending.update({k:int(v) for k,v in (i.split(':') for i in parts if ':' in i)})
        elif parts[0] == 'VM':
            if not pending:
                raise ValueError('no state')
            pending.update({k:int(v) for k,v in (i.split(':') for i in parts[1:])})
            pending['clean_estimate'] = pending['Active(file)']+pending['Inactive(file)']-pending['Dirty']
            if rows and (pending['t'] <= rows[-1]['t'] or
                         any(pending[k] < rows[-1][k] for k in ('pgsteal_file','oom_kill'))):
                raise ValueError('counter reset or invalid time')
            rows.append(pending)
            pending = None
    if len(rows)<2 or pending:
        raise ValueError('incomplete recording')
    first,last = rows[0], rows[-1]
    shown = [r for r in rows if r['presented']]
    def change(key):
        return last[key]-first[key]
    # The file estimate excludes isolated pages. A counter delta is a volume,
    # never a distinct page count. KGSL counters cover the whole Linux host.
    return dict(revision=revision, samples=len(rows), seconds=round(last['t']-first['t'],2),
                observed_presentation_s=round(last['t']-shown[0]['t'],2) if shown else None,
                end_presented=last['presented'], oom_delta=change('oom_kill'),
                file_pages_reclaimed=change('pgsteal_file'),
                direct_pages_reclaimed=change('pgsteal_direct'),
                last_clean_min_ratio=last['clean_min_ratio'],
                min_presented_clean_estimate_kib=min((r['clean_estimate'] for r in shown),default=None),
                min_free_kib=min(r['MemFree'] for r in rows),
                kgsl_high_bytes=last['page_alloc_max'], kgsl_end_bytes=last['page_alloc'],
                slab_reclaimable_end_kib=last['SReclaimable'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace',type=Path)
    args=parser.parse_args()
    print(json.dumps(summarize(args.trace.read_text().splitlines()),indent=2))
