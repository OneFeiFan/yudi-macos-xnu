"""Check an existing production-hostcall trace against one gated client run.

Read strace's -ttt -xx -s 40 -P /dev/xnu-hostcall -e trace=read,write stream on
stdin. Only a receipt for one unambiguously identified client is printed.
"""
import argparse
import json
import re
import struct
import sys
from decimal import Decimal
from pathlib import Path


MAGIC = 0x4D52444E
OPEN, CLOSE, MAP, UNMAP = 1, 2, 4, 5
HEADER = struct.Struct("<QIIIiQQ")
SYSCALL = re.compile(
    r'^([0-9]+\.[0-9]+)\s+(read|write)\(\d+(?:</dev/xnu-hostcall>)?, "((?:\\x[0-9a-fA-F]{2})+)"'
    r'(?:\.\.\.)?, (\d+)\)\s+=\s+(\d+)\s*$'
)


def transactions(lines, capture=None):
    pending = {}
    previous = last_lifecycle = None
    detached = False
    for row in lines:
        if detached:
            raise ValueError("Unexpected trace after terminal detach")
        m = SYSCALL.match(row.strip())
        if not m:
            # strace can be stopped while the daemon is *waiting* for the
            # next request. There must be no header, no pending reply, a
            # completed CLOSE and a completed write before the final read.
            tail = re.fullmatch(r'(\d+\.\d+)\s+read\((\d+)(?:</dev/xnu-hostcall>)?,\s+<detached \.\.\.>', row.strip())
            if (tail and not pending and last_lifecycle == (CLOSE, 0) and previous
                    and previous[0] == 'write' and tail[2] == previous[1]
                    and Decimal(tail[1]) >= previous[2]):
                detached = True
                if capture is not None:
                    capture['terminal_idle_read'] = tail[1]
                continue
            if re.search(r'\b(read|write)\(', row) or 'resumed>' in row or 'Operation not permitted' in row:
                raise ValueError("Incomplete or undecodable hostcall trace")
            continue
        clock, call, quoted, requested, returned = m.groups()
        buf = bytes.fromhex(quoted.replace("\\x", ""))
        if len(buf) != HEADER.size or int(returned) < 48:
            raise ValueError("Incomplete hostcall header")
        seq, magic, op, client, status, arg0, arg1 = HEADER.unpack(buf)
        previous = (call, re.search(r'\((\d+)', m[0])[1], Decimal(clock))
        if magic != MAGIC:
            raise ValueError("Unexpected hostcall protocol")
        if op not in (OPEN, CLOSE, MAP, UNMAP):
            continue
        time = Decimal(clock)
        if call == 'read':
            if seq in pending:
                raise ValueError("Duplicate request sequence")
            pending[seq] = (time, op, client, arg0, arg1)
            continue
        req = pending.pop(seq, None)
        if int(returned) != int(requested) or not req or req[1] != op or (op != OPEN and client != req[2]):
            raise ValueError("Incomplete or unmatched host reply")
        last_lifecycle = (op, status)
        yield dict(seq=seq, begin=req[0], end=time, op=op, client=client,
                   handle=req[3], size=req[4], reply_id=arg0, rc=status)
    if pending:
        raise ValueError("Missing hostcall reply")


def check(events, windows, output):
    # The harness records Android realtime immediately before each command is
    # delivered to the waiting guest. 'end' is captured after the guest exits.
    times = {key: Decimal(str(windows[key])) for key in
             ('begin', 'connect', 'allocate', 'release', 'finish', 'end')}
    if list(times.values()) != sorted(set(times.values())):
        raise ValueError("Invalid Android time boundaries")
    if windows['transport'] != 'xnu-hostcall' or not windows['session'] or not windows['host_starttime']:
        raise ValueError("Missing verified transport or process identity")
    if not re.fullmatch('[0-9a-f]{64}', windows['kc_sha256']):
        raise ValueError("Missing candidate KC identity")
    def stage(lo, hi, row):
        return times[lo] <= row['begin'] <= row['end'] <= times[hi]
    lines = output.splitlines()
    pid = int(windows['guest_pid'])
    own = [line[len(f'pid={pid} '):] for line in lines if line.startswith(f'pid={pid} ')]
    required = ['awaiting=connect', 'awaiting=allocate', 'step=MAP vk_result=0',
                'step=readback matched_bytes=16384', 'awaiting=release', 'step=UNMAP vk_result=0',
                'awaiting=finish', 'user_api=PASS']
    if [line for line in own if line in required] != required:
        raise ValueError("Missing or unordered application receipts")
    sizes = [int(m[1]) for line in own if (m := re.fullmatch(r'bytes=16384 allocation_bytes=(\d+) type=\d+', line))]
    if len(sizes) != 1 or sizes[0] < 16384:
        raise ValueError("Missing Vulkan allocation size")
    if any(row['begin'] < times['begin'] <= row['end'] or
           row['begin'] <= times['end'] < row['end'] for row in events):
        raise ValueError("Lifecycle request crosses the capture boundary")
    live = [row for row in events if stage('begin', 'end', row)]
    # ICD enumeration can open and close a probe connection, then reuse its
    # numeric client ID. Track each OPEN-to-CLOSE generation independently.
    active, generations = {}, []
    for row in live:
        client = row['client']
        if row['op'] == OPEN and row['rc'] == 0:
            if not client or client in active or not stage('connect', 'allocate', row):
                raise ValueError("New client identity is ambiguous")
            generation = {'open': row, 'events': [row], 'close': None}
            active[client] = generation
            generations.append(generation)
        elif client in active:
            generation = active[client]
            generation['events'].append(row)
            if row['op'] == CLOSE:
                generation['close'] = row
                del active[client]
    if active:
        raise ValueError("New client lifecycle is incomplete")
    candidates = [g for g in generations if g['close'] is not None
                  and stage('finish', 'end', g['close'])]
    if len(candidates) != 1:
        raise ValueError("New client identity is ambiguous")
    target_generation = candidates[0]
    for generation in generations:
        if generation is target_generation:
            continue
        if (generation['close'] is None
                or not stage('connect', 'allocate', generation['close'])
                or any(row['rc'] != 0 for row in generation['events'])):
            raise ValueError("Another new client overlaps the target lifecycle")
    client = target_generation['open']['client']
    own_events = target_generation['events']
    if any(row['rc'] != 0 for row in own_events):
        raise ValueError("Host reported an operation failure")
    closed = [row for row in own_events if row['op'] == CLOSE]
    if len(closed) != 1 or not stage('finish', 'end', closed[0]):
        raise ValueError("Target client lifecycle does not match")
    mapped = [row for row in own_events if row['op'] == MAP and stage('allocate', 'release', row)]
    if len(mapped) != 1 or not mapped[0]['reply_id'] or mapped[0]['size'] != sizes[0]:
        raise ValueError("Target allocation did not produce one matching host MAP")
    target = mapped[0]
    later = [row for row in own_events if row['begin'] >= target['end'] and
             ((row['op'] == UNMAP and row['handle'] == target['reply_id']) or
              (row['op'] == MAP and row['reply_id'] == target['reply_id']))]
    if not later or later[0]['op'] != UNMAP or not stage('release', 'finish', later[0]):
        raise ValueError("No matching explicit UNMAP acknowledgement before device teardown")
    return dict(result='PASS', session=windows['session'], kc_sha256=windows['kc_sha256'],
                host_starttime=windows['host_starttime'], guest_pid=pid, client=client,
                open_seq=target_generation['open']['seq'], close_seq=closed[0]['seq'],
                closed_probe_generations=len(generations) - 1,
                handle=target['handle'], map_id=target['reply_id'], bytes=target['size'],
                map_seq=target['seq'], unmap_seq=later[0]['seq'], map_rc=0, unmap_rc=0)


def require_split_frames(receipt, lines):
    """A 16 KiB transfer alone could have used the original grouped path."""
    prefix = (f"YUDI_ALIAS_MAP seq={receipt['map_seq']} client={receipt['client']} "
              f"map={receipt['map_id']} h={receipt['handle']} bytes=16384 ranges=")
    rows = [line.strip() for line in lines if line.startswith(prefix)]
    if receipt['bytes'] != 16384 or rows != [prefix + '4']:
        raise ValueError("No unique four-run MAP for the gated 16 KiB allocation")
    return dict(receipt, alias_frames=4, physical_runs=4)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('windows', type=Path)
    parser.add_argument('guest_output', type=Path)
    parser.add_argument('--alias-host-log', type=Path,
                        help="Require four 4 KiB runs in the same session's verbose daemon log")
    args = parser.parse_args()
    try:
        capture = {}
        events = list(transactions(sys.stdin, capture))
        receipt = check(events, json.loads(args.windows.read_text()), args.guest_output.read_text())
        receipt.update(capture)
        if args.alias_host_log:
            with args.alias_host_log.open(errors='replace') as stream:
                receipt = require_split_frames(receipt, stream)
    except (KeyError, ValueError, OSError) as err:
        print(json.dumps({'result': 'INCOMPLETE', 'reason': str(err)}))
        sys.exit(1)
    print(json.dumps(receipt))
