#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline, create-only yudi maintenance copy. Moves Recovery; never edits APFS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import struct
import sys
from zlib import crc32

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inspect_image as scan
from disk_layout import require, read_at

OUTPUT = HERE.parents[3]/'out/rec-grow-1228'
S, M = scan.SECTOR, scan.MIB
FRONT, BACK = 34*S, 33*S


def plan(path, add_mib):
    data = scan.inspect(path)
    parts = data['partitions']
    require(0 < add_mib <= 1048576 and (data['raw_bytes']+add_mib*M)//S < 2**32,
            'invalid or unsupported new size')
    require(not any(p['unclaimed_bytes'] for p in parts.values()) and
            data['gap_after_recovery'] < scan.BLOCK and not data['gap_before_recovery'],
            'expected three original full containers in the reviewed order')
    return data


def revised(f, old_length, delta):
    """Preserve both headers and padding, changing only defined GPT fields."""
    n = (old_length+delta)//S
    front = bytearray(read_at(f, 0, FRONT))
    tail = bytearray(read_at(f, old_length-BACK, BACK))
    struct.pack_into('<I', front, 454+4, n-1)
    table = memoryview(front)[2*S:]
    third = 2*128+32
    start, end = struct.unpack_from('<QQ', table, third)
    struct.pack_into('<QQ', table, third, start+delta//S, end+delta//S)
    tail[:32*S] = table
    for header, here, other, entries in ((memoryview(front)[S:2*S], 1, n-1, 2),
                                         (memoryview(tail)[32*S:], n-1, 1, n-33)):
        struct.pack_into('<QQ', header, 24, here, other)
        struct.pack_into('<Q', header, 48, n-34)
        struct.pack_into('<Q', header, 72, entries)
        struct.pack_into('<I', header, 88, crc32(table))
        struct.pack_into('<I', header, 16, 0)
        struct.pack_into('<I', header, 16, crc32(header[:92]))
    return front, tail


def push(fd, block):
    while block:
        count = os.write(fd, block)
        require(count > 0, 'short write')
        block = memoryview(block)[count:]


def projected(f, geometry, delta, fd=None):
    """Hash original and expected modified stream in the same pass."""
    size = geometry['raw_bytes']
    first = geometry['partitions']['recovery']['first']*S
    front, tail = revised(f, size, delta)
    original, expected = hashlib.sha256(), hashlib.sha256()

    def send(block):
        expected.update(block)
        if fd is not None:
            push(fd, block)

    def copy(count):
        while count:
            block = f.read(min(count, M))
            require(block, 'incomplete source')
            count -= len(block)
            original.update(block)
            send(block)

    original.update(read_at(f, 0, FRONT))
    send(front)
    copy(first-FRONT)
    zeros = bytes(M)
    for _ in range(delta//M):
        send(zeros)
    copy(size-first-BACK)
    original.update(read_at(f, size-BACK, BACK))
    send(tail)
    return original.hexdigest(), expected.hexdigest()


def verify_candidate(candidate, geometry, delta, expected):
    with scan.source(candidate) as (f, length):
        require(length == geometry['raw_bytes']+delta and os.fstat(f.fileno()).st_nlink == 1,
                'candidate length or link count changed')
        data = scan.inspect(candidate)
        source = geometry['partitions']
        target = data['partitions']
        require(source['isc'] == target['isc'] and source['system_store'] == target['system_store']
                and data['gap_before_recovery'] == delta
                and target['recovery']['first'] == source['recovery']['first']+delta//S
                and target['recovery']['bytes'] == source['recovery']['bytes'],
                'candidate partition geometry mismatch')
        h = hashlib.sha256()
        while block := f.read(M):
            h.update(block)
        require(h.hexdigest() == expected, 'candidate differs from exact relocation')
    return data


def prepare(raw, destination, old_sha, add_mib, reserve_mib):
    """Only publish after fsync and full read-back. No replace semantics."""
    require(re.fullmatch('[0-9a-f]{64}', old_sha) and 0 <= reserve_mib <= 1048576,
            'expected independent cold digest and nonnegative reserve')
    dest = destination.absolute()
    base = dest.parent
    st = base.lstat()
    require(dest == dest.resolve() and base.is_relative_to(OUTPUT) and
            st.st_uid == os.geteuid() and not st.st_mode & 0o077,
            'use a private directory under out/rec-grow-1228')
    require(not dest.exists() and not dest.is_symlink(), 'target exists')
    folder = os.open(base, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    temp = '.grow-'+secrets.token_hex(16)
    created = None
    try:
        require(os.path.samestat(st, os.fstat(folder)), 'destination directory changed')
        with scan.source(raw) as (src, old_length):
            geometry = plan(raw, add_mib)
            delta = add_mib*M
            space = os.fstatvfs(folder)
            require(space.f_frsize > 0 and space.f_bavail*space.f_frsize >=
                    old_length+delta+reserve_mib*M, 'insufficient room for independent full candidate')
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            try:
                created = os.fstat(fd)
                os.posix_fallocate(fd, 0, old_length+delta)
                actual, expected = projected(src, geometry, delta, fd)
                require(actual == old_sha, 'original digest mismatch')
                os.fsync(fd)
            finally:
                os.close(fd)
            data = verify_candidate(base/temp, geometry, delta, expected)
        require(os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False))
                and os.path.samestat(st, base.lstat()), 'staging inode replaced')
        os.link(temp, dest.name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        os.fsync(folder)
    finally:
        try:
            if created is not None and os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False)):
                os.unlink(temp, dir_fd=folder)
                os.fsync(folder)
        finally:
            os.close(folder)
    return {'phase':'gpt_only', 'sha256':expected, 'candidate_bytes':data['raw_bytes'],
            'unallocated_bytes':delta, 'apfs_bytes':data['partitions']['system_store']['apfs_bytes'],
            'data_available_kib':None}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('cold', type=Path)
    cli.add_argument('--new-copy', type=Path, required=True)
    cli.add_argument('--cold-sha256', required=True)
    cli.add_argument('--add-mib', type=int, required=True)
    cli.add_argument('--reserve-mib', type=int, required=True)
    a = cli.parse_args()
    try:
        print(json.dumps(prepare(a.cold, a.new_copy, a.cold_sha256, a.add_mib, a.reserve_mib)))
    except (OSError, ValueError, struct.error) as e:
        cli.error(e.strerror if isinstance(e, OSError) else str(e))


if __name__ == '__main__':
    main()
