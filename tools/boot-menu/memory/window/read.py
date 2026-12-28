#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read three optional recovery-init samples and/or an existing six-stage session."""
import argparse
import json
from pathlib import Path
import re
import runpy

HERE = Path(__file__).resolve().parent
PROJ = runpy.run_path(str(HERE/'project.py'))
ANALYSIS = runpy.run_path(str(HERE.parent/'analysis.py'))
need = PROJ['need']
UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
FIELDS = 'MemTotal MemFree Cached Shmem Slab SReclaimable KReclaimable CmaTotal CmaFree'.split()


def metric(items):
    need(all(type(items.get(key)) is int and 0 <= items[key] <= 16*1024**2 for key in FIELDS),
         'missing or invalid host counters')
    row = {key: items[key] for key in FIELDS}
    need(row['MemTotal'] > 0 and row['MemFree'] <= row['MemTotal'] and
         row['CmaFree'] <= row['CmaTotal'] <= row['MemTotal'] and
         row['SReclaimable'] <= min(row['Slab'], row['KReclaimable']),
         'invalid host accounting')
    row['misc_reclaimable_kib'] = row['KReclaimable']-row['SReclaimable']
    # Do not add CmaFree, KReclaimable or the page cache to MemFree.
    return row


def buddy(text):
    zones = {}
    for line in text.splitlines():
        m = re.fullmatch(r'Node\s+(\d+),\s+zone\s+(\w+)((?:\s+\d+){11})\s*', line)
        need(m and m[1] == '0' and m[2] not in zones, 'unexpected zone or page order')
        orders = list(map(int, m[3].split()))
        need(sum(n << order for order, n in enumerate(orders)) <= 4194304, 'invalid buddy count')
        zones[m[2]] = orders
    need(zones and 'Normal' in zones, 'missing Normal zone')
    n2, n4 = zones['Normal'][9:]
    return dict(order9=n2, order10=n4, normal_ge2m_mib=n2*2+n4*4)


def stamp(text):
    m = re.fullmatch(r'(\d{1,10})\.(\d\d) \d+\.\d\d\n?', text)
    need(m, 'missing boot clock')
    return int(m[1])*1000+int(m[2])*10


def load_samples(folder):
    rows = []
    boot = None
    for stage in PROJ['STAGES']:
        raw = {}
        for key in PROJ['FILES']:
            p = folder/(stage+'.'+key)
            need(not p.is_symlink() and p.is_file() and 0 < p.stat().st_size <= 32768,
                 f'wrong or missing {stage}.{key}')
            raw[key] = p.read_text()
        ident = raw['boot'].strip()
        need(re.fullmatch(UUID, ident) and (not boot or ident == boot), 'mixed recovery boots')
        boot = ident
        begin, end = map(stamp, (raw['begin'], raw['end']))
        need(begin <= end <= begin + 1000 and (not rows or rows[-1]['end_ms'] <= begin),
             'sample too long or out of order')
        sums = {}
        for key in FIELDS:
            values = re.findall(r'^'+key+r': +(\d+) kB$', raw['mem'], re.M)
            need(len(values) == 1, 'ambiguous or absent memory field')
            sums[key] = int(values[0])
        row = dict(stage=stage, boot_ms=begin, end_ms=end, **metric(sums), **buddy(raw['buddy']))
        need(row['normal_ge2m_mib']*1024 <= row['MemTotal'], 'buddy exceeds host')
        rows.append(row)
    return boot, rows


def read(folder=None, memory=None, launch=None):
    need((memory is None) == (launch is None) and (folder or launch), 'need paired log inputs')
    ident, rows = load_samples(folder) if folder else (None, [])
    if launch:
        hits = re.findall(r'^BOOT_START mode=desktop boot_id=('+UUID+')$', launch.read_text(), re.M)
        need(len(hits) == 1 and (not ident or hits[0] == ident)
             and re.fullmatch('zero-diag-recovery-'+hits[0]+r'-[1-9]\d*\.boot\.log', launch.name),
             'different or missing launch identity')
        profile = ANALYSIS['joined'](memory, launch)
        need(not profile['missing_stages'], 'need six paired stages')
        for stage in profile['stages']:
            need(stage['page'] == 4096 and (not rows or
                 rows[-1].get('end_ms', rows[-1]['boot_ms']) <= stage['boot_ms']),
                 'unsupported page size or recovery capture after launch')
            rows.append(dict(stage=stage['stage'], boot_ms=stage['boot_ms'], **metric(stage)))
    need(len({s['MemTotal'] for s in rows}) == 1, 'host total changed')
    for first, last in zip(rows, rows[1:]):
        for key in ('MemFree', 'CmaFree', 'misc_reclaimable_kib', 'normal_ge2m_mib'):
            if key in first and key in last:
                last['change_'+key] = last[key]-first[key]
    return dict(stages=rows, early_observed=bool(folder), loader_observed=bool(launch),
                contiguous_capacity_mib=None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--early', type=Path)
    parser.add_argument('--memory', type=Path)
    parser.add_argument('--boot', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(read(args.early, args.memory, args.boot), indent=2))
    except (OSError, ValueError) as err:
        parser.error(str(err))
