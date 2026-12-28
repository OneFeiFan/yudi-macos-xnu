#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read only. Check yudi cold raw geometry against a captured REC session."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
from uuid import UUID
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import disk_layout as layout
from disk_layout import BLOCK, read_at, require, u64, verify

SECTOR = 512
MIB = 1 << 20
KINDS = (UUID('69646961-6700-11aa-aa11-00306543ecac'), layout.APFS,
         UUID('52637672-7900-11aa-aa11-00306543ecac'))
NAMES = ('isc', 'system_store', 'recovery')


@contextlib.contextmanager
def source(path):
    # Never open a block device, FIFO, symlink or writable descriptor. No
    # fallback that might update the access time on an archived cold copy.
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode), 'regular offline input required')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NOATIME | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb', buffering=0) as f:
        def identity(s):
            return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
        require(identity(before) == identity(os.fstat(fd)), 'input replaced')
        yield f, before.st_size
        require(identity(before) == identity(os.fstat(fd)) == identity(path.lstat()),
                'input changed during read')


def gpt(f, length):
    n, rem = divmod(length, SECTOR)
    require(not rem and 128 < n < 2**32, 'unsupported disk size')
    mbr = read_at(f, 0, SECTOR)
    require(mbr[510:] == b'\x55\xaa' and mbr[450] == 0xee and mbr[462:510] == bytes(48)
            and struct.unpack_from('<II', mbr, 454) == (1, n-1), 'invalid protective MBR')

    def side(current, other, where):
        h = read_at(f, current*SECTOR, SECTOR)
        require(struct.unpack_from('<8sII', h) == (b'EFI PART', 65536, 92)
                and h[20:24] == bytes(4) and any(h[56:72]), 'unsupported GPT header')
        require(crc32(h[:16] + bytes(4) + h[20:92]) == struct.unpack_from('<I', h, 16)[0],
                'GPT header checksum')
        require(struct.unpack_from('<4Q', h, 24) == (current, other, 34, n-34)
                and struct.unpack_from('<QII', h, 72) == (where, 128, 128),
                'GPT end or layout mismatch')
        entries = read_at(f, where*SECTOR, 128*128)
        require(crc32(entries) == struct.unpack_from('<I', h, 88)[0], 'GPT table checksum')
        return h[56:72], entries

    disk, table = side(1, n-1, 2)
    require((disk, table) == side(n-1, 1, n-33), 'GPT mirrors disagree')
    require(not any(table[384:]), 'unexpected additional GPT entries')
    used = {disk, bytes(16)}
    end = 33
    result = {}
    for index, name in enumerate(NAMES):
        entry = table[index*128:(index+1)*128]
        guid = entry[16:32]
        require(entry[:16] == KINDS[index].bytes_le and guid not in used,
                'expected unique ISC, APFS, Recovery in this order')
        used.add(guid)
        start, stop = struct.unpack_from('<QQ', entry, 32)
        require(end < start <= stop <= n-34 and start % 8 == (stop+1) % 8 == 0,
                'overlapping or unaligned partition')
        end = stop
        result[name] = {'first': start, 'last': stop, 'bytes': (stop-start+1)*SECTOR}
    return result


def container(f, part):
    offset = part['first']*SECTOR
    nx = verify(read_at(f, offset, BLOCK))
    require(nx[32:40] == struct.pack('<4sI', b'NXSB', BLOCK)
            and any(nx[72:88]), 'unsupported APFS header')
    count = struct.unpack_from('<I', nx, 104)[0]
    base = u64(nx, 112)
    require(0 < count <= 4096 and base > 0 and (base+count)*BLOCK <= part['bytes'],
            'unsupported APFS descriptor ring')
    for i in range(base, base+count):
        b = read_at(f, offset+i*BLOCK, BLOCK)
        if b[32:40] == nx[32:40] and b[72:88] == nx[72:88] and u64(b, 16) > u64(nx, 16):
            nx = verify(b)
    size = u64(nx, 40)*BLOCK
    require((base+count)*BLOCK <= size <= part['bytes'], 'impossible APFS container size')
    part['apfs_bytes'] = size
    part['unclaimed_bytes'] = part['bytes']-size


def inspect(path, anchors=None):
    with source(path) as (f, length):
        parts = gpt(f, length)
        for part in parts.values():
            container(f, part)
        main, recovery = parts['system_store'], parts['recovery']
        volumes = list(layout.volumes(f, main['first']*SECTOR, main['apfs_bytes']))

        def unique(role):
            found = [(v, g) for r, v, g in volumes if r == role]
            require(len(found) == 1 and found[0][0].int, 'missing or ambiguous APFS role')
            return found[0]

        system, group = unique(layout.SYSTEM)
        data, other = unique(layout.DATA)
        preboot, _ = unique(layout.PREBOOT)
        require(group == other and group.int and len({system, data, preboot}) == 3,
                'APFS system and data group mismatch')
    if anchors is not None:
        anchors.update(system=system, preboot=preboot, data=data)
    return {'raw_bytes': length, 'sector_bytes': SECTOR, 'partitions': parts,
            'gap_before_recovery': (recovery['first']-main['last']-1)*SECTOR,
            'gap_after_recovery': length-(recovery['last']+34)*SECTOR}


def log_bytes(path):
    with source(path) as (f, length):
        require(0 < length <= 32*MIB, 'unexpected log size')
        return read_at(f, 0, length)


def measure(log, expression):
    rows = set(re.findall(expression, log, re.M))
    require(len(rows) == 1, 'missing or conflicting captured measurement')
    return tuple(int(x) for x in rows.pop())


def snapshot(session, anchors=None):
    boots = list((session/'started').glob('*.kernel.log'))
    require(len(boots) == 1, 'select exactly one recorded kernel session')
    kernel = log_bytes(boots[0])
    sectors, sector = measure(kernel, rb'XnuDisk: (\d{1,11}) blocks of (\d{3,4}) bytes ')
    container_id, data_id, total, free = measure(log_bytes(session/'readback.log'),
        rb'/dev/disk([0-9]{1,3})s([0-9]{1,3})[ \t]+(\d{1,12})[ \t]+\d+[ \t]+(\d{1,12})[ \t]+'
        rb'\d+%[ \t]+\d+[ \t]+\d+[ \t]+\d+%[ \t]+/System/Volumes/Data[ \t]*\r?$')
    host, need = measure(log_bytes(session/'select.log'),
        rb'^YUDI_STORAGE1 status=(?:ok|warn) reason=[^ ]+ available_kib=(\d{1,12}) required_kib=(\d{1,12}) ')
    require(0 <= free <= total and total > 0 and host >= need, 'invalid captured sizes')
    # Match the three partition extents exposed by XNU and the three
    # mounted role identities. Never publish even partial UUIDs in reports.
    parts = {}
    for index, name in enumerate(NAMES, 1):
        block, count = measure(kernel, rb' disk0s%d device_handle block size (\d{1,6}) block count (\d{1,11}) ' % index)
        require(block == BLOCK and count, 'unrecognized guest block geometry')
        parts[name] = block*count
    ids = {}
    for number, token in re.findall(rb' disk%ds(\d{1,3}) vol-uuid: ([0-9a-fA-F-]{36}) ' % container_id, kernel):
        dev = int(number)
        value = UUID(token.decode('ascii'))
        require(ids.setdefault(dev, value) == value, 'conflicting APFS identities')
    matched = bool(anchors and ids.get(data_id) == anchors['data'] and
                   anchors['system'] in ids.values() and anchors['preboot'] in ids.values())
    return dict(physical_partition_bytes=parts, volume_group_matches=matched,
                sectors=sectors, sector_bytes=sector, data_total_kib=total,
                data_available_kib=free, host_available_kib=host, host_required_kib=need)


def assess(geometry, evidence, add_mib, reserve_mib):
    """Count room for a separate full candidate while retaining the original."""
    require(0 < add_mib <= 1048576 and 0 <= reserve_mib <= 1048576, 'invalid MiB values')
    parts = geometry['partitions']
    main = parts['system_store']
    rec = parts['recovery']
    delta = add_mib*MIB
    new_size = geometry['raw_bytes']+delta
    require(new_size//SECTOR < 2**32, 'new disk beyond protective MBR range')
    result = {'mode': 'read_only', 'geometry': geometry, 'captured': evidence,
              'added_bytes': delta, 'candidate_bytes': new_size,
              'extra_reserve_bytes': reserve_mib*MIB,
              'future_data_available_kib': None, 'write_authorized': False}
    reasons = []
    if geometry['gap_before_recovery'] or geometry['gap_after_recovery'] >= BLOCK:
        reasons.append('nonbaseline_gap')
    if any(p['unclaimed_bytes'] for p in parts.values()):
        reasons.append('gpt_apfs_size_difference')
    if evidence is None:
        reasons.append('no_working_session')
    else:
        if (evidence['sector_bytes'] != SECTOR or evidence['sectors']*SECTOR != geometry['raw_bytes']
                or evidence['data_total_kib']*1024 != main['apfs_bytes']):
            reasons.append('size_mismatch')
        if evidence['physical_partition_bytes'] != {k: p['bytes'] for k, p in parts.items()}:
            reasons.append('physical_partition_mismatch')
        if not evidence['volume_group_matches']:
            reasons.append('volume_identity_mismatch')
        remaining = ((evidence['host_available_kib']-evidence['host_required_kib'])*1024
                     - new_size - reserve_mib*MIB)
        result['historical_host_margin_bytes'] = remaining
        if remaining < 0:
            reasons.append('insufficient_space_for_separate_copy')
    result['blocked'] = reasons
    if not reasons:
        result['sample_projection'] = {
            'recovery_first': rec['first']+delta//SECTOR,
            'recovery_last': rec['last']+delta//SECTOR,
            'backup_gpt_lba': new_size//SECTOR-1,
            'gap_before_recovery_bytes': delta,
            'apfs_bytes_after_relocation': main['apfs_bytes'],
            'partition_ceiling_bytes': main['bytes']+delta,
        }
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('raw', type=Path)
    p.add_argument('--session', type=Path)
    p.add_argument('--add-mib', type=int, required=True)
    p.add_argument('--reserve-mib', type=int, required=True)
    args = p.parse_args()
    try:
        anchors = {}
        geometry = inspect(args.raw, anchors)
        report = assess(geometry, snapshot(args.session, anchors) if args.session else None,
                        args.add_mib, args.reserve_mib)
    except (OSError, ValueError, struct.error) as exc:
        print(json.dumps({'invalid': exc.strerror if isinstance(exc, OSError) else str(exc)}))
        return 2
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(bool(report['blocked']))


if __name__ == '__main__':
    sys.exit(main())
