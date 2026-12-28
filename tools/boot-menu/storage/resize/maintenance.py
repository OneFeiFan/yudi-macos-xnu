#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair exactly one pre-growth maintenance copy, not a daily release."""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import tarfile
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pair
import grow
from grow import scan, require


def compare(before, after, src, staged):
    require(before['normalized'] == after['normalized'] and before['uuids'] == after['uuids'],
            'expected the same software and boot identities')
    require(before['disk'] != after['disk'] and before['inode'] != after['inode']
            and before['launcher'][:16] != after['launcher'][:16], 'need a separate binding')
    delta = after['length']-before['length']
    require(delta >= grow.M and delta % grow.M == 0, 'expected an integral MiB increase')
    with scan.source(src) as (f, size):
        require(size == before['length'], 'source length mismatch')
        geometry = grow.plan(src, delta//grow.M)
        parts = geometry['partitions']
        main = parts['system_store']
        roles = list(scan.layout.volumes(f, main['first']*grow.S, main['apfs_bytes']))
        root, group = next((u, g) for role, u, g in roles if role == scan.layout.SYSTEM)
        require(before['uuids'] == (root, group, group), 'wrong guest boot UUIDs')
        data = next(u for role, u, _ in roles if role == scan.layout.DATA)
        part_id = UUID(bytes_le=scan.read_at(f, 2*grow.S+128+16, 16))
        orig, expected = grow.projected(f, geometry, delta)
        target = grow.verify_candidate(staged, geometry, delta, expected)
    return (dict(before, checksum=orig), dict(after, checksum=expected),
            dict(data=str(data).upper(), store=str(part_id).upper(), whole=target['raw_bytes'],
                 current=main['bytes'], maximum=main['bytes']+delta,
                 recovery=parts['recovery']['bytes'],
                 recovery_start=target['partitions']['recovery']['first'],
                 main_start=main['first']))


def selector(a, b):
    # Use the same reviewed selector and copy gate. Never change the normal
    # select-resized requirement for a completed APFS operation.
    stock = pair.SELECT.read_bytes()
    require(pair.sha(stock) == pair.SELECT_SHA, 'unsupported selector')
    gate = (HERE/'gate.sh.in').read_bytes()
    require(pair.sha(gate) == 'ea65575ea482a5106b8dcac4e521ec8d5f5e59d8e2575a99d4f9a1adc9f319c1',
            'unsupported copy gate')
    gate = gate.decode()
    for name, record in [('OLD',a),('NEW',b)]:
        for key in ('disk','inode','length','checksum'):
            gate = gate.replace('@'+name+'_'+key.upper()+'@',str(record[key]))
    require('@' not in gate, 'unbound selector')
    header = f'''test "$#" = 3
case "$1" in
    select-maintenance) mode=select ;;
    restore-original) mode=restore ;;
    *) exit 2 ;;
esac
sha=$2
reviewed=$3
test "$sha" = {b['launcher']}
test "$reviewed" = {a['launcher']}
'''
    body = stock.decode()
    body = body[:body.index('reviewed=\n')]+header+body[body.index('case "$sha"'):]
    body = body.replace('tmp=$(mktemp -d', gate+'\ntmp=$(mktemp -d')
    body = body.replace('    for item in WORK-DISK GRAPHICS','    check_disks\n    for item in GRAPHICS')
    body = body.replace('        cmp -s "$active" "$tmp/new"\n',
                        '        cmp -s "$active" "$tmp/new" || cmp -s "$active" "$slot/before.conf"\n')
    require(body.count('    check_disks\n') == 1 and body.count('check_disks()') == 1,
            'copy checks missing')
    return body


def capacity_plan(before, after, params):
    # Keep identity material in the private host directory, not the transcript
    # or the guest. A serializable plan does not grant permission to write.
    def identity(record):
        return {key:record[key] for key in ('launcher','disk','inode','length','checksum')}

    delta = after['length']-before['length']
    require(params['whole']==after['length'] and params['maximum']-params['current']==delta
            and (params['recovery_start']-params['main_start'])*scan.SECTOR==params['maximum'],
            'inconsistent capacity plan')
    return dict(format='yudi-maintenance-plan-1', source=identity(before), candidate=identity(after),
                host_check='preboot_only', current_apfs_bytes=params['current'],
                target_apfs_bytes=params['maximum'], recovery_bytes=params['recovery'],
                recovery_lba=params['recovery_start'], main_lba=params['main_start'],
                sector_bytes=scan.SECTOR, new_unallocated_bytes=delta, confirmed_guest_copy=False,
                guest_probe='read_only', grow_authorized=False, future_data_available_kib=None)


def probe(parameters):
    text = (HERE/'guest-probe.sh.in').read_text()
    for key in ('data','store','whole','current','maximum','recovery'):
        value = parameters[key]
        name = '@'+key.upper()+'@'
        require(text.count(name) == 1, 'unexpected probe template')
        text = text.replace(name, str(value))
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installer', type=Path)
    for option in ('image', 'old-kit', 'new-kit', 'old-raw', 'new-raw', 'output'):
        parser.add_argument('--'+option, type=Path, required=True)
    args = parser.parse_args()
    try:
        out = args.output.absolute()
        require(out == out.resolve() and out.is_relative_to(grow.OUTPUT)
                and not out.exists() and not out.is_symlink(), 'use a new private output directory')
        verify = pair.checker(args.installer)
        for folder in (args.old_kit, args.new_kit):
            verify(args.image, folder)
        a, b, params = compare(pair.release(args.old_kit),pair.release(args.new_kit),
                               args.old_raw,args.new_raw)
        files = {'select-maintenance.sh': selector(a,b), 'guest-probe.sh': probe(params),
                 'capacity.json': json.dumps(capacity_plan(a,b,params),sort_keys=True,indent=2)+'\n'}
        os.umask(0o077)
        out.mkdir(mode=0o700)
        manifest = []
        for name, text in files.items():
            with (out/name).open('xb') as f:
                f.write(text.encode())
                f.flush()
                os.fsync(f.fileno())
            manifest.append(pair.sha(text.encode())+'  '+name+'\n')
        with (out/'SHA256SUMS').open('xb') as f:
            f.write(''.join(manifest).encode())
            f.flush()
            os.fsync(f.fileno())
        print('YUDI_MAINTENANCE_ONLY pair_sha256='+pair.sha(''.join(manifest).encode()))
    except (KeyError,OSError,ValueError,EOFError,struct.error,tarfile.TarError) as e:
        parser.error(e.strerror if isinstance(e,OSError) else str(e))


if __name__ == '__main__':
    main()
