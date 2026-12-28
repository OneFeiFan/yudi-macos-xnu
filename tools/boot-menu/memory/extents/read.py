#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate one offline END1 + EXTENTS1 desktop session, without disclosing its tag."""
import argparse
import json
from pathlib import Path
import re
import runpy
import struct
import tarfile

END = runpy.run_path(str(Path(__file__).resolve().parents[1]/'end.py'))
REC, M, require = END['REC'], END['M'], END['require']
SIZES = (32, 16, 8, 4, 2)
CALLS = 1024 + 4 + 5
HANDLES = 64 + CALLS
KEYS = 'base_mib base_nr final_mib nr calls oom low partial n32 n16 n8 n4 n2 gaps'.split()
EXT = re.compile(END['STAMP'] + r'(?:fki: (?:xnu: )?)?YUDI_FKI_EXTENTS1 stop=([a-z0-9_]+)' +
                 ''.join(' '+k+r'=([0-9]{1,5})' for k in KEYS) + '$')


def pending_possible(t, first, last):
    # The receipt deliberately omits uncommitted PAs and sizes. Check that at
    # least one possible 64 MiB group fits. Power-of-two summands can always
    # be sorted in descending order, as required by the monotone allocator.
    stop = t['stop']
    full = stop in ('holes', 'layout')
    returned = full or stop in ('invalid', 'low', 'post_guard')
    count = t['partial'] - int(returned)
    if count < 0 or (stop == 'holes' and t['gaps'] + t['partial'] <= 63):
        return False
    if stop == 'low' and t['low'] != 4:
        return False
    remaining = {64}
    for _ in range(count):
        remaining = {n-size for n in remaining for size in SIZES[first:last+1] if size < n}
    # The last failed/returned call consumes one attempt, but is still
    # pending in the record only if allocation itself succeeded.
    before = t['calls'] - int(returned or stop in ('oom2', 'error'))
    for left in remaining:
        need = left // SIZES[last]
        if full and need != 1:
            continue
        if need > HANDLES - t['nr'] - count:
            if stop == 'slots':
                return True
        elif stop == 'guard':
            return True
        elif stop != 'slots' and (need > CALLS - before) == (stop == 'limit'):
            return True
    return False


def extents(row, trace):
    match = EXT.fullmatch(row)
    require(match, 'damaged EXTENTS1')
    stamp, stop, *fields = match.groups()
    t = dict(zip(KEYS, map(int, fields)), stop=stop)
    require(stop in ('goal', 'oom2', 'error', 'post_guard', 'guard', 'invalid',
                     'low', 'holes', 'layout', 'slots', 'limit'), 'unknown EXTENTS1 stop')
    pieces = [t[f'n{s}'] for s in SIZES]
    extra = sum(n*size for n, size in zip(pieces, SIZES))
    require(t['base_mib'] == trace['held_mib'] and t['base_nr'] == trace['nr'] and
            t['final_mib'] == t['base_mib'] + extra <= trace['goal_mib'] and extra % 64 == 0 and
            (t['final_mib'] == trace['goal_mib']) == (stop == 'goal') and
            t['nr'] == t['base_nr'] + sum(pieces) <= HANDLES and
            t['gaps'] < min(t['nr'], 64), 'inconsistent EXTENTS1 totals')
    depth = max((i for i, n in enumerate(pieces) if n), default=0)
    require(t['calls'] == sum(pieces)+t['low']+t['partial']+t['oom']+int(stop == 'error')
            and t['calls'] <= CALLS and t['low'] <= 4 and t['partial'] <= 32
            and depth <= t['oom'] <= 5 and (t['oom'] == 5) == (stop == 'oom2'),
            'inconsistent EXTENTS1 attempts')
    if stop == 'goal':
        require(not t['partial'] and t['oom'] == depth, 'attempts after goal')
    else:
        require(pending_possible(t, depth, min(t['oom'], 4)), 'impossible pending group')
    t['added_mib'] = extra
    return stamp, t


def analyze(launch, kernel, profile, session=None, *, read_fill=None):
    log, probe = END['split_session'](launch, kernel, session)
    require('YUDI_FKI_TAIL' not in launch + log, 'legacy tail in extent session')
    start, trace = END['read_end'](log)
    rows = [s for s in log.splitlines() if 'YUDI_FKI_EXTENTS' in s]
    copied = [s for s in launch.splitlines() if 'YUDI_FKI_EXTENTS' in s]
    require(not copied or copied == rows, 'mixed EXTENTS1 copies')
    can_fill = not trace['rc'] and trace['bins'][64]['oom']
    if read_fill is None or not can_fill:
        require('YUDI_FKI_FI' not in launch+log, 'unexpected range allocator, check paired reader')
    if not can_fill:
        require(not rows, 'unexpected EXTENTS1')
        result = END['analyze'](launch, kernel, profile, session)
        result['extents'] = None
        return result
    require(len(rows) == 1, 'expected one EXTENTS1 after 64 MiB failure')
    boot, cpus = profile
    account = REC['account'](probe, boot, budget_only=True)
    require(cpus == account.get('requested_cpus', 4) and
            trace['goal_mib'] == account['goal_mib'] and
            trace['guard_kib'] == account['host_guard_mib']*1024 and
            trace['min_free_kib'] <= int(REC['one'](r'^FKI_BUDGET total_kb=(\d+) ', probe)),
            'kit, target or guard mismatch')
    END['check_counts'](trace, boot)
    stamp, original = extents(rows[0], trace)
    fill = read_fill(log,launch,rows[0],original,trace) if read_fill else None
    t = fill or original
    records = [END['FKI'].fullmatch(s) for s in log.splitlines() if 'xnu: FKI ' in s]
    require(all(records) and [m[2] for m in records] == ['runs','owned','span'],
            'missing or mixed FKI readback')
    nr, owned, span = [int(m[3],16) for m in records]
    require(nr == t['nr'] and owned == t['final_mib']*M and span <= END['LIMIT']*M and
            span % (2*M) == 0 and span-owned >= t['gaps']*2*M and
            (span == owned) == (t['gaps'] == 0) and
            boot + max(64*M, span//64) <= max(n for n,b in trace['bins'].items() if b['ok'])*M,
            'wrong FKI span, count or gap budget')
    guest = [m for line in log.splitlines() if (m := END['GUEST'].fullmatch(line))]
    positions = [log.index('YUDI_FKI_END1'), log.index(rows[0])] + [log.index(m[0]) for m in records+guest]
    times = [start, stamp] + [m[1] for m in records+guest]
    if fill:
        times.insert(2, fill['receipt_time'])
    interval = log[positions[0]:positions[-1]]
    require('fki: xnu: guest halted' not in interval and 'fki: xnu: image size ' not in interval
            and positions == sorted(positions) and times == sorted(times, key=float),
            'out of order or mixed guest')
    result = dict(status='guest_unconfirmed', trace=trace, extents=original,
                  bootstrap_bytes=boot, requested_cpus=cpus, owned_mib=owned//M, span_mib=span//M,
                  goal_minus_owned_mib=trace['goal_mib']-owned//M, guest_mib=None,
                  verified_gain_mib=None)
    if fill:
        result["fill"] = fill
    if guest:
        require(len(guest) == 2, 'partial or duplicated guest receipts')
        account['owned_mib'] = owned//M
        REC['guest_receipt'](account, '\n'.join(m[0] for m in guest))
        result.update(status='paired', guest_mib=account['guest_mib'], guest_cpus=account['guest_cpus'])
    return result


def main(*, read_fill=None):
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('boot','kernel','kit'):
        cli.add_argument(name, type=Path)
    cli.add_argument('--session', help='full marker tag for renamed boot files')
    args = cli.parse_args()
    try:
        tag = args.session
        name = args.boot.name
        if name.startswith('zero-diag-recovery-') and name.endswith('.boot.log'):
            tag = name.removesuffix('.boot.log')
            require(args.session in (None, tag), 'session conflicts with filename')
        result = analyze(args.boot.read_text(), args.kernel.read_text(errors='replace'),
                         REC['boot_profile'](args.kit), tag, read_fill=read_fill)
        print(json.dumps(result, indent=2))
        return int(result['status'] != 'paired')
    except (OSError, ValueError, struct.error, tarfile.TarError) as error:
        cli.error(str(error))


if __name__ == '__main__':
    raise SystemExit(main())
