#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline e7 REC budget replay. No access to devices, sysctls or a live allocator."""
import argparse
import json
from pathlib import Path
import re
import runpy

MENU = Path(__file__).resolve().parents[1]
PROFILE = runpy.run_path(str(MENU/'ram-profile/profile.py'))
END = runpy.run_path(str(MENU/'memory/end.py'))
SUM = runpy.run_path(str(MENU/'joint-day/report.py'))['summarize']
one = END['REC']['one']
K = 1024
G = 1024*K
# Measured pre-insmod free and FKI owned, not a guess based on installed RAM.
TOTAL, FREE, CMA, HELD, LOW = 15881196, 13093656, 677152, 8192, 181460
BASE = FREE-HELD*K
ORDINARY = BASE-CMA


def check(ok, error):
    if not ok:
        raise ValueError(error)


def project():
    """In-memory, test-only overlay of the exact paired arithmetic."""
    _, guard, _ = PROFILE['inputs']()
    anchor = '    ram=$((rec_goal - 64))'
    check(guard.count(anchor) == 1 and PROFILE['BOOT'] == 94846976, 'bootstrap changed')
    # Keep the existing 256 MiB alignment and all original rejections. Never
    # advertise a candidate that cannot cover the whole measured host share.
    extra = f'''    if [ "$total_kb" -le {8*G} ]; then
        fail "small REC profile unsupported"
    elif [ "$total_kb" -le {12*G} ]; then
        rec_keep=$((rec_cma_kb + {ORDINARY}))
        if [ "$rec_keep" -lt {BASE} ]; then rec_keep={BASE}; fi
        rec_limit=$(( (free_kb - rec_keep) / 262144 * 256 ))
        if [ "$rec_limit" -lt "$rec_goal" ]; then rec_goal=$rec_limit; fi
    fi
'''
    return guard.replace(anchor, extra+anchor)


def compare(total, free, cma):
    """Compare arithmetic only. Never signal boot eligibility."""
    check(all(type(n) is int for n in (total, free, cma)) and
          0 <= cma <= free <= total <= 16*G and free > 0, 'invalid counters (KiB)')
    guard = max(4096, (cma+K-1)//K+3072)
    old = min(9216, (free//K-guard-256)//256*256)
    # In both columns honour the existing REC preflight's small-device exclusion.
    old = old if total > 8*G and old >= 3328 else None
    new = old
    if old and total <= 12*G:
        # Subtract all free CMA pessimistically. No assumption that ordinary
        # KGSL pages can draw from it or that subsequent CMA use is constant.
        new = min(old, (free-max(BASE, ORDINARY+cma))//(256*K)*256)
        if new < 3328:
            new = None
    def entry(target):
        if target is None:
            return None
        retained = free-target*K
        return dict(goal_mib=target, ram_mb=target-64, retained_kib=retained,
                    retained_excluding_cma_kib=retained-cma,
                    fixed_demand_low_kib=retained-BASE+LOW)
    return dict(total_kib=total, free_kib=free, cma_kib=cma, guard_mib=guard,
                profile=entry(old), compact=entry(new))


def read_reference(record):
    """Read just one archived watch and its matching three files. Emit aggregates."""
    lines = (record/'session-watch.log').read_text().splitlines()
    match = re.fullmatch('WATCH ('+END['BOOT']+r'-[1-9][0-9]*) '+PROFILE['LAUNCHER'][:16], lines[0])
    check(match, 'wrong watch')
    session = 'zero-diag-recovery-'+match[1]
    def read(name):
        return (record/'session-live'/(session+'.'+name+'.log')).read_text(errors='replace')
    kernel, boot = END['split_session'](read('boot'), read('kernel'), session)
    stamp, trace = END['read_end'](kernel)
    END['check_counts'](trace, PROFILE['BOOT'])
    report = SUM(lines)
    check(report['end_presented'] and not report['oom_delta'] and
          report['last_clean_min_ratio'] == 0 and report['min_free_kib'] == LOW,
          'not the e7 desktop sample')
    for label in ('FKI_BUDGET', 'FKI_REC_GUARD', 'FKI_REC', 'FKI_REC_CPU'):
        row = one('^'+label+' .+$', boot)
        check({s for s in lines if s.startswith(label+' ')} == {row}, 'probe does not match watch')
    total, free, minimum = map(int, one(
        r'^FKI_BUDGET total_kb=(\d+) free_kb=(\d+) host_guard_mb=\d+ ram_min_mb=(\d+) ram_mb=\d+$', boot))
    pair = one(r'^FKI_REC_GUARD free_kb=(\d+) cma_kb=(\d+) host_guard_mb=(\d+) target_mb=(\d+)$', boot)
    check((total, free, minimum) == (TOTAL, FREE, 3072) and
          tuple(map(int, pair)) == (FREE, CMA, 4096, HELD) and
          'FKI_REC boot_bytes=94846976 margin_mb=256 ram_mb=8128' in boot.splitlines() and
          'FKI_REC_CPU cpus=8 cpu_first=0' in boot.splitlines(), 'budget changed')
    receipts = list(re.finditer(END['FKI'].pattern, kernel, re.M))
    check(len(receipts) == 3, 'ambiguous FKI ownership')
    alloc = {m[2]: int(m[3], 16) for m in receipts}
    check(trace['goal_mib'] == trace['held_mib'] == HELD and trace['stop']=='goal' and
          trace['guard_kib']==4096*K and trace['nr']==16 and
          alloc == dict(owned=HELD<<20, span=HELD<<20, runs=16), 'wrong FKI receipt')
    owned_ms, owned_free = map(int, one(
        r'^REC_MEM1 stage=owned format=YUDI_REC_MEM_ACCOUNT_V1 boot_ms=(\d+) MemTotal=15881196 MemFree=(\d+) ',
        read('memory')))
    check(0 <= owned_ms-1000*float(stamp) < 5000 and owned_free >= 4096*K,
          'unpaired allocation')
    rows = []
    for line in lines:
        if line.startswith('STATE '):
            row = {k:int(v) for k,v in (i.split(':') for i in line.split() if ':' in i)}
            row['shown'] = 'status=presented' in line.split()
        elif line.startswith('VM '):
            row.update({k:int(v) for k,v in (i.split(':') for i in line.split()[1:])})
            row['ordinary'] = row['MemFree']-row['CmaFree']
            rows.append(row)
    low = min(rows, key=lambda r:r['MemFree'])
    ordinary = min(rows, key=lambda r:r['ordinary'])
    peak = max(rows, key=lambda r:r['page_alloc'])
    check(ordinary['ordinary'] >= 0 and low['CmaFree']==0 and all(
          r['shown'] for r in (low,ordinary,peak)) and peak['page_alloc']==report['kgsl_high_bytes'],
          'unexpected peak or low sample')
    imports = re.findall(r'^GPU bridge: imported (source|target) DMA-BUF slot=(\d+) '
                         r'(\d+)x(\d+) stride=(\d+) modifier=0 offset=0$', read('bridge'), re.M)
    expected = {('source', str(i),'1280','800','5120') for i in range(3)}
    expected.update(('target',str(i),'2880','1800','11520') for i in range(2))
    check(set(imports)==expected, 'different screen buffers')
    def counters(r):
        return dict(free_kib=r['MemFree'], cma_kib=r['CmaFree'],
                    excluding_cma_kib=r['ordinary'], kgsl_bytes=r['page_alloc'])
    return dict(report, retained_kib=BASE, owned_free_kib=owned_free,
                handoff_other_kib=BASE-owned_free, low=counters(low),
                low_excluding_cma=counters(ordinary), kgsl_peak_sample=counters(peak),
                scanout_visible_bytes=sum(int(h)*int(stride) for _,_,_,h,stride in expected))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record', type=Path, help='private e7 session directory')
    parser.add_argument('--kib', nargs=3, type=int, metavar=('TOTAL', 'FREE', 'CMA'))
    args = parser.parse_args()
    project()  # Check source pins, even when using only the numeric comparison.
    out = dict(offline_only=True, reference_retained_kib=BASE, reference_excluding_cma_kib=ORDINARY)
    if args.record:
        out['reference'] = read_reference(args.record)
    if args.kib:
        out['model'] = compare(*args.kib)
    else:
        out['same_nonfree_extrapolation'] = {
            str(16-d): compare(TOTAL-d*G, FREE-d*G, CMA) for d in (0, 4, 8)}
        out['synthetic_12'] = [compare(11520*K, f*K, c) for f, c in
                               ((7680, CMA), (7923, CMA), (9000, CMA), (9000, 1536*K))]
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
