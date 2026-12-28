#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read one REC desktop allocation from saved boot, kernel and kit files."""
import argparse
import json
from pathlib import Path
import re
import runpy
import struct
import tarfile

REC = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'rec-memory.py'))
M = REC['M']
SIZES = (512, 256, 128, 64)
LIMIT = 16384
BOOT = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
STAMP = r'^(?:<[0-7]>)?\[ *(\d+\.\d{6})\] +'
MARK = re.compile(STAMP+r'YUDI_STARTUP_CAPTURE_READY (\S+)$')
FKI = re.compile(STAMP+r'fki: xnu: FKI (runs|owned|span) (0x[0-9a-fA-F]+)$')
GUEST = re.compile(STAMP+r'fki: darwin console: ([A-Za-z0-9]+)_(RAM_BYTES|CPU) (\d+)$')
END = re.compile(STAMP+r'(?:fki: (?:xnu: )?)?YUDI_FKI_END1 stop=([a-z0-9_]+) rc=(-?[0-9]{1,5})' +
                 ''.join(f' {key}='+r'([0-9]{1,16})' for key in
                         'goal_mib held_mib nr min_free_kib guard_kib reject_kib gap_kib proposed_kib'.split()) +
                 ''.join(f' s{s}='+r'(\d{1,3})/(\d{1,3})/(\d{1,3})' for s in SIZES) + '$')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def split_session(launch, kernel, session):
    boot = REC['one'](r'^BOOT_START mode=desktop boot_id=('+BOOT+r')$', launch)
    require(launch.count('BOOT_START ') == 1, 'multiple boot probes')
    fields = [s.partition(' ')[0] for s in launch.splitlines()
              if s.startswith(('BOOT_START ', 'FKI_BUDGET ', 'FKI_REC ', 'FKI_REC_CPU ', 'BOOT_INSMOD '))]
    require(fields in (['BOOT_START', 'FKI_BUDGET', 'FKI_REC', 'FKI_REC_CPU', 'BOOT_INSMOD'],
                       ['BOOT_START', 'FKI_BUDGET', 'FKI_REC', 'BOOT_INSMOD']),
            'incomplete or mixed REC boot probe')
    markers = list(re.finditer(MARK.pattern, kernel, re.M))
    require(markers, 'missing startup marker')
    last = markers[-1]
    current = last[2]
    require(re.fullmatch('zero-diag-recovery-'+boot+r'-[1-9][0-9]*', current) and
            sum(m[2] == current for m in markers) == 1 and
            (session is None or session == current), 'wrong or duplicated REC startup marker')
    current_log = kernel[last.end():]
    require('YUDI_STARTUP_CAPTURE_READY' not in current_log, 'damaged startup marker')
    # A renamed boot file lost its PID. An older composite memory.log can
    # instead carry all three original timestamped kernel records.
    copied = [s for s in launch.splitlines() if 'xnu: FKI ' in s]
    if copied:
        require(len(copied) == 3 and copied == [s for s in current_log.splitlines()
                                                if 'xnu: FKI ' in s], 'mixed FKI session copies')
    summary = [s for s in launch.splitlines() if 'YUDI_FKI_END1' in s]
    if summary:
        require(summary == [s for s in current_log.splitlines() if 'YUDI_FKI_END1' in s],
                'mixed allocation summaries')
    require(session or copied, 'preserve the session filename or specify --session')
    return current_log, '\n'.join(s for s in launch.splitlines() if 'xnu: FKI ' not in s)


def read_end(log):
    hits = [s for s in log.splitlines() if 'YUDI_FKI_END1' in s]
    require(len(hits) == 1, 'expected one YUDI_FKI_END1 in the current session')
    match = END.fullmatch(hits[0])
    require(match, 'damaged YUDI_FKI_END1')
    stamp, stop, *numbers = match.groups()
    rc, goal, held, nr, low, guard, reject, gap, proposed, *counts = map(int, numbers)
    bins = {s: dict(zip(('calls', 'ok', 'oom'), counts[i:i+3]))
            for i, s in zip(range(0, 12, 3), SIZES)}
    return stamp, dict(stop=stop, rc=rc, goal_mib=goal, held_mib=held, nr=nr,
                       min_free_kib=low, guard_kib=guard, reject_kib=reject,
                       gap_kib=gap, proposed_kib=proposed, bins=bins)


def check_counts(t, boot):
    stop, rc, bins = t['stop'], t['rc'], t['bins']
    goal, held, nr = t['goal_mib'], t['held_mib'], t['nr']
    slack = t['min_free_kib'] - t['guard_kib']
    # Calls decrease monotonically in size. A rejected allocation or a
    # non-ENOMEM failure consumes the last call but is never in ok or oom.
    pending = bool(t['reject_kib']) or stop in ('allocator', 'insert')
    last = min((n for n in bins if bins[n]['calls']), default=0)
    remaining, maximum = goal, SIZES[0]
    for size, group in bins.items():
        calls, ok, oom = group['calls'], group['ok'], group['oom']
        tail = int(pending and size == last)
        require(oom + tail <= 1 and ok + oom + tail == calls, 'inconsistent allocation bin')
        if calls:
            require(size <= maximum and calls*size <= remaining, 'attempt beyond goal')
            if size < maximum:
                require(remaining < 2*size or slack < 2*size*1024, 'unexplained size downgrade')
            remaining -= ok * size
            maximum = size >> oom
    require(0 <= nr <= 64 and (not pending or nr < 64) and sum(b['ok'] for b in bins.values()) == nr and
            goal - remaining == held and (not pending or last), 'wrong run count or held bytes')
    require(not bins[64]['oom'] or stop in ('oom64', 'reserve', 'layout'), 'unexpected 64 MiB failure')
    viable = held*M >= 3072*M + boot
    require(-4095 <= rc <= 0 and (rc or viable), 'wrong floor or errno')
    if stop in ('reserve', 'below_unit', 'oom64'):
        require(nr < 64 and remaining and rc == (0 if viable else -12), 'invalid partial result')
        require({'reserve': slack <= 0, 'below_unit': 0 <= slack < 64*1024,
                 'oom64': bins[64]['oom'] == 1}[stop], 'wrong terminal pressure or ENOMEM')
    elif stop == 'goal':
        require(not remaining and not rc, 'unmet goal')
    elif stop == 'run_limit':
        require(nr == 64 and remaining and not rc, 'wrong run limit')
    elif stop == 'low_boot':
        require(not rc and t['reject_kib'] and nr < 64, 'missing low candidate')
    elif stop == 'guard_after':
        require(rc == -12 and nr and slack < 0, 'missing post-allocation breach')
    elif stop in ('allocator', 'insert'):
        require(nr < 64 and (rc == -22 if stop == 'insert' else rc not in (0, -12)),
                'wrong allocation failure')
    else:
        require(stop == 'layout' and rc == -34 and viable, 'unknown stop or layout failure')
    require(slack >= 0 or stop in ('reserve', 'guard_after', 'layout'), 'guard contradiction')


def low_candidate(t, boot, span):
    reject, gap, proposed = t['reject_kib'], t['gap_kib'], t['proposed_kib']
    if not reject:
        require(not gap and not proposed, 'geometry without rejected extent')
        return None
    previous = proposed - gap - reject
    require(t['stop'] in ('low_boot', 'layout') and
            reject == min(n for n, b in t['bins'].items() if b['calls']) * 1024 and
            previous >= t['held_mib']*1024 and (span is None or previous*1024 == span),
            'wrong proposed span or rejected size')
    early = max(64*M, proposed*1024//64)
    require(reject*1024 < boot + early, 'candidate fits bootstrap guard')
    # Only the adjacent-prefix hypothesis. No claim about actual page
    # mappings, subsequent allocations, release, usable RAM or speed.
    adjacent = gap == 0 and proposed <= LIMIT*1024 and reject*1024 >= boot and not t['rc']
    return dict(required_bytes=boot+early, adjacent=gap == 0, within_span=proposed <= LIMIT*1024,
                holds_image=reject*1024 >= boot,
                prefix_only_upper_mib=reject//1024 if adjacent else 0)


TAIL = re.compile(STAMP+r'(?:fki: (?:xnu: )?)?YUDI_FKI_TAIL1 stop=([a-z0-9_]+)' +
                  ''.join(' '+field+r'=(\d{1,5})' for field in
                          'base_mib base_nr final_mib nr calls oom low partial n32 n16 n8'.split())+'$')


def read_tail(log, trace):
    rows = [s for s in log.splitlines() if 'YUDI_FKI_TAIL1' in s]
    if not rows:
        return None
    m = TAIL.fullmatch(rows[0])
    require(len(rows) == 1 and m and not trace['rc'] and trace['bins'][64]['oom'] == 1,
            'unexpected tail record')
    stamp, stop, *fields = m.groups()
    base, before, final, nr, calls, oom, low, partial, a, b, c = map(int, fields)
    require(stop in ('goal', 'slots', 'guard', 'limit', 'oom8', 'error', 'post_guard',
                     'invalid', 'low', 'layout'), 'unknown tail stop')
    require(base == trace['held_mib'] and before == trace['nr'] and nr == before+a+b+c and
            nr <= 64 and final == base+32*a+16*b+8*c and not (final % 64) and
            final <= trace['goal_mib'] and (stop == 'goal') == (final == trace['goal_mib']),
            'tail totals mismatch')
    require(low <= 4 and partial <= 8 and calls <= 71 and
            calls == a+b+c+low+partial+oom+int(stop == 'error') and
            2*bool(c) <= oom <= 3 and (not b or oom >= 1) and (oom == 3) == (stop == 'oom8')
            and (stop != 'goal' or not partial) and (stop != 'low' or (low == 4 and partial))
            and (stop not in ('post_guard', 'invalid', 'layout') or partial),
            'impossible tail attempts')
    return dict(stop=stop, base_mib=base, final_mib=final, runs=nr,
                added_mib=final-base, calls=calls, oom=oom, low=low, partial=partial,
                n32=a, n16=b, n8=c, stamp=stamp)


def analyze(launch, kernel, profile, session=None, *, expect_tail=False):
    boot, cpus = profile
    log, probe = split_session(launch, kernel, session)
    stamp, trace = read_end(log)
    account = REC['account'](probe, boot, budget_only=True)
    require(cpus == account.get('requested_cpus', 4) and
            trace['goal_mib'] == account['goal_mib'] and
            trace['guard_kib'] == account['host_guard_mib']*1024,
            'kit, request, goal or guard mismatch')
    require(trace['min_free_kib'] <= int(REC['one'](r'^FKI_BUDGET total_kb=(\d+) ', probe)),
            'minimum free exceeds total')
    check_counts(trace, boot)
    tail = read_tail(log, trace)
    if expect_tail and not trace['rc'] and trace['bins'][64]['oom']:
        require(tail, 'tail result missing after minimum allocation failure')
    copied = [s for s in launch.splitlines() if 'YUDI_FKI_TAIL1' in s]
    if copied:
        require(copied == [s for s in log.splitlines() if 'YUDI_FKI_TAIL1' in s],
                'mixed tail summaries')
    rows = [s for s in log.splitlines() if 'xnu: FKI ' in s]
    guest = [hit for s in log.splitlines() if (hit := GUEST.fullmatch(s))]
    out = dict(trace=trace, bootstrap_bytes=boot, requested_cpus=cpus,
               min_guard_slack_kib=trace['min_free_kib']-trace['guard_kib'],
               owned_mib=None, guest_mib=None, verified_gain_mib=None)
    if trace['rc']:
        require(not rows and not guest, 'FKI or guest success after allocation error')
        out.update(status='allocation_failed', release_confirmed=False,
                   low_candidate=low_candidate(trace, boot, None))
        return out
    records = [FKI.fullmatch(s) for s in rows]
    require(all(records) and [m[2] for m in records] == ['runs', 'owned', 'span'],
            'missing, duplicate or reordered FKI receipts')
    nr, owned, span = [int(m[3], 16) for m in records]
    expected_runs, expected_mib = trace['nr'], trace['held_mib']
    if tail:
        expected_runs, expected_mib = tail['runs'], tail['final_mib']
        out['tail'] = tail
    require(nr == expected_runs and owned == expected_mib*M and
            owned <= span <= LIMIT*M and span % (2*M) == 0 and
            (nr != 1 or owned == span) and
            boot + max(64*M, span//64) <= max(n for n, b in trace['bins'].items() if b['ok'])*M,
            'FKI ownership or span mismatch')
    positions = [log.index('YUDI_FKI_END1')] + [log.index(m[0]) for m in records+guest]
    interval = log[positions[0]:positions[-1]]
    require('fki: xnu: guest halted' not in interval and 'fki: xnu: image size ' not in interval,
            'guest changed inside an allocation window')
    times = [stamp] + [m[1] for m in records+guest]
    if tail:
        positions.insert(1, log.index('YUDI_FKI_TAIL1'))
        times.insert(1, tail['stamp'])
    require(positions == sorted(positions) and times == sorted(times, key=float),
            'out-of-order allocation or guest records')
    out.update(status='guest_unconfirmed', owned_mib=owned//M, span_mib=span//M,
               goal_minus_owned_mib=trace['goal_mib']-owned//M,
               low_candidate=low_candidate(trace, boot, span))
    if guest:
        require(len(guest) == 2 and {m[3] for m in guest} == {'RAM_BYTES', 'CPU'},
                'incomplete guest readback')
        account['owned_mib'] = owned//M
        REC['guest_receipt'](account, '\n'.join(m[0] for m in guest))
        out.update(status='paired', guest_mib=account['guest_mib'], guest_cpus=account['guest_cpus'])
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('boot', 'kernel', 'kit'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--expect-tail', action='store_true', help='require fallback record on oom64')
    parser.add_argument('--session', help='full zero-diag-recovery-... marker tag for renamed files')
    args = parser.parse_args()
    try:
        session = args.session
        if args.boot.name.startswith('zero-diag-recovery-') and args.boot.name.endswith('.boot.log'):
            tag = args.boot.name.removesuffix('.boot.log')
            require(session in (None, tag), 'session argument conflicts with launch filename')
            session = tag
        report = analyze(args.boot.read_text(), args.kernel.read_text(errors='replace'),
                         REC['boot_profile'](args.kit), session, expect_tail=args.expect_tail)
        print(json.dumps(report, indent=2))
        return int(report['status'] != 'paired')
    except (OSError, ValueError, tarfile.TarError, struct.error) as error:
        parser.error(str(error))


if __name__ == '__main__':
    raise SystemExit(main())
