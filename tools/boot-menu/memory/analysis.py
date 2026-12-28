#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read one private REC log, emitting only memory counters and optional kit totals."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import tarfile

HERE = Path(__file__).resolve().parent
STAGES = "enter verified storage native launch wifi host budget prepared owned returned".split()
FIELDS = ("MemTotal MemFree MemAvailable Buffers Cached Shmem AnonPages Slab SReclaimable "
          "SUnreclaim KernelStack PageTables Percpu Unevictable Mapped Dirty Writeback "
          "SwapCached CmaTotal CmaFree Active(file) Inactive(file) KReclaimable SwapFree SwapTotal "
          "boot_ms page kc_kib m2v_kib debug_kib rc after_debug_kib after_free_kib cost_ms").split()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def profile(path):
    # Read only the matching runtime build, never an installed library or a disk.
    definitions = dict(re.findall(r'^#define (RENDERER|M2V_BYTES|DEBUG_FIRST|DEBUG_END) "?([a-f0-9]+)"?$',
                                  (HERE/'account.c').read_text(), re.M))
    names = {}
    name = 'lib/libxnu_m2v.so'
    with tarfile.open(path, 'r|gz') as archive:
        for item in archive:
            if not item.isfile():
                continue
            key = item.name.removeprefix('./')
            require(key not in names, 'duplicate regular archive member')
            names[key] = item.size
            if key != name:
                continue
            require(item.size == int(definitions['M2V_BYTES']), 'unexpected M2V length')
            data = archive.extractfile(item)
            head = data.read(4096)
            digest = sha256(head)
            last = b''
            while block := data.read(1 << 20):
                digest.update(block)
                last = (last[-4096:] + block)[-4096:]
            require(digest.hexdigest() == definitions['RENDERER'], 'unpaired M2V')
    require(name in names, 'missing renderer')
    hdr = struct.unpack_from('<16sHHIQQQIHHHHHH', head)
    segments = [struct.unpack_from('<IIQQQQQQ', head, hdr[5]+i*hdr[9]) for i in range(hdr[10])]
    high = max(s[2]+s[5] for s in segments)
    base = names[name]-len(last)
    sections = [struct.unpack_from('<IIQQQQIIQQ', last, hdr[6]-base+i*hdr[11]) for i in range(hdr[12])]
    strings = sections[hdr[13]][4]-base
    require(strings >= 0, 'missing section name table')
    debug = [(s[4], s[4]+s[5]) for s in sections
             if last[strings+s[0]:].startswith(b'.debug_') and not s[2] & 2 and s[1] == 1]
    start, end = int(definitions['DEBUG_FIRST']), int(definitions['DEBUG_END'])
    symbols = [s[4] for s in sections if last[strings+s[0]:].startswith(b'.symtab\0')]
    # The symbol table follows six padding bytes. No complete page may
    # include even these padding bytes.
    require(len(debug) == 6 and high <= start == debug[0][0] and symbols == [end] and
            debug[-1][1] <= end and debug[-1][1]//4096 == end//4096 and
            all(a[1] == b[0] for a, b in zip(debug, debug[1:])), 'unexpected debug layout')
    return dict(regular_count=len(names), regular_bytes=sum(names.values()), renderer_bytes=names[name],
                renderer_sha256=digest.hexdigest(), program_end=high, debug_first=start, debug_end=debug[-1][1], symtab_start=end,
                full_pages_kib={size: (end//size-(start+size-1)//size)*size//1024
                                for size in (4096, 16384, 65536)})


def sample(line):
    columns = [s.partition('=') for s in line.split()[1:]]
    fields = {k: v for k, _, v in columns}
    require(len(columns) == len(fields) and set(fields) == set(FIELDS) | {'stage', 'advice', 'format'} and
            fields.pop('format') == 'YUDI_REC_MEM_ACCOUNT_V1' and fields['stage'] in STAGES and
            fields['advice'] in ('off', 'unpaired', 'unknown', 'cold', 'advised', 'error'),
            'unexpected REC memory record')
    for k in FIELDS:
        require(re.fullmatch(r'-1|[0-9]{1,16}', fields[k]), 'invalid memory counter')
        fields[k] = None if fields[k] == '-1' else int(fields[k])
    require(fields['boot_ms'] is not None and fields['MemFree'] is not None and
            fields['MemTotal'] is not None and fields['MemFree'] <= fields['MemTotal'],
            'incomplete memory sample')
    values = fields
    values['nonfree_kib'] = values['MemTotal']-values['MemFree']
    # Indicative only. Mapped, active/inactive, CMA, dirty, and reclaimable
    # counters overlap the broad classes below. Never sum them into free RAM.
    if values['Cached'] is not None and values['Shmem'] is not None:
        values['file_cache_estimate_kib'] = max(0, values['Cached']-values['Shmem'])
    broad = ('Cached', 'Buffers', 'AnonPages', 'Slab', 'KernelStack', 'PageTables', 'Percpu')
    if all(values[k] is not None for k in broad):
        values['residual_estimate_kib'] = values['nonfree_kib']-sum(values[k] for k in broad)
    if fields['advice'] != 'off':
        require(values['stage'] == 'launch', 'advice outside the startup window')
    if fields['advice'] == 'advised':
        require(values['rc'] == 0 and values['debug_kib'], 'invalid advice result')
        if values['after_debug_kib'] is not None:
            values['observed_debug_drop_kib'] = values['debug_kib']-values['after_debug_kib']
        if values['after_free_kib'] is not None:
            values['concurrent_free_delta_kib'] = values['after_free_kib']-values['MemFree']
    return fields


def report(log):
    measurements = []
    result = {'stages': measurements}
    for line in log.splitlines():
        if line.startswith('FKI_BUDGET '):
            budget = re.fullmatch(r'FKI_BUDGET total_kb=(\d+) free_kb=(\d+) host_guard_mb=(\d+) '
                                  r'ram_min_mb=(\d+) ram_mb=(\d+)', line)
            require(budget and 'budget' not in result, 'select one allocation budget')
            total, free, guard, floor, ram = map(int, budget.groups())
            require(0 < free <= total and guard and 0 < floor <= ram, 'invalid allocation budget')
            result['budget'] = dict(total_kib=total, free_kib=free, nonfree_kib=total-free,
                                    guard_mib=guard, floor_mib=floor, initial_request_mib=ram)
        elif line.startswith('REC_MEM1 '):
            now = sample(line)
            if measurements:
                previous = measurements[-1]
                require(STAGES.index(now['stage']) > STAGES.index(previous['stage']) and
                        now['boot_ms'] >= previous['boot_ms'] and now['MemTotal'] == previous['MemTotal'],
                        'duplicate, unordered or mixed sessions')
                for k in ('MemFree', 'Cached', 'Shmem', 'AnonPages', 'Slab', 'debug_kib'):
                    if now[k] is not None and previous[k] is not None:
                        now['delta_'+k] = now[k]-previous[k]
            measurements.append(now)
    require(measurements or 'budget' in result, 'no memory data')
    if measurements and 'budget' in result:
        require(result['budget']['total_kib'] == measurements[0]['MemTotal'], 'different memory totals')
    return result



def joined(main, boot):
    """The child probe logs its two samples between host readiness and owned."""
    main, boot = Path(main), Path(boot)
    require(main.name.endswith('.memory.log') and
            main.name[:-len('.memory.log')] == boot.name[:-len('.boot.log')] and
            boot.name.endswith('.boot.log') and main.parent.resolve() == boot.parent.resolve(),
            'use one session prefix and directory')
    before, after, middle = [], [], []
    for line in main.read_text().splitlines():
        if not line.startswith('REC_MEM1 '):
            continue
        stage = sample(line)['stage']
        require(stage in ('launch', 'wifi', 'host', 'owned'), 'unexpected launcher stage')
        if stage == 'owned':
            after.append(line)
        else:
            require(not after, 'launcher data appended after owned')
            before.append(line)
    for line in boot.read_text().splitlines():
        if line.startswith('REC_MEM1 '):
            require(sample(line)['stage'] in ('budget', 'prepared'), 'unexpected probe stage')
        elif not line.startswith('FKI_BUDGET '):
            continue
        middle.append(line)
    combined = report('\n'.join(before+middle+after))
    require(before and middle and 'budget' in combined, 'missing launcher or probe readings')
    combined['missing_stages'] = [s for s in ('launch', 'wifi', 'host', 'budget', 'prepared', 'owned')
                                  if not any(r['stage'] == s for r in combined['stages'])]
    return combined


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    parser.add_argument('--kit', type=Path)
    parser.add_argument('--boot', type=Path, help='同一会话的 .boot.log，同目录同前缀')
    args = parser.parse_args()
    result = joined(args.log, args.boot) if args.boot else report(args.log.read_text())
    if args.kit:
        result['release'] = profile(args.kit)
    print(json.dumps(result, indent=2, sort_keys=True))
