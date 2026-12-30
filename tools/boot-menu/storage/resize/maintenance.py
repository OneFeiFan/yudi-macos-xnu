#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline capacity comparison and read-only probe template. No release selection."""
from pathlib import Path
import sys
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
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
