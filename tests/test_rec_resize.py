#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""New synthetic images only. No disk paths accepted. No mounting or privileges."""
import hashlib
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID
from zlib import crc32

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools/boot-menu/storage/resize'))
import inspect_image as check
fixture = runpy.run_path(str(ROOT/'tests/test_disk_layout.py'))['fixture']
B, S = check.BLOCK, check.SECTOR
COUNTS = (8, 21, 12)
START = (40, 104, 272)
SECTORS = START[2]+8*COUNTS[2]+34
TABLE = 128*128


def checksum(block):
    words = struct.unpack_from('<1022I', block, 8)
    a, b, mod = sum(words), sum((1022-i)*v for i, v in enumerate(words)), 0xffffffff
    low = mod - (a+b) % mod
    struct.pack_into('<II', block, 0, low, mod-(a+low) % mod)


def mirrors(disk):
    # Keep disk UUID, partition IDs, attributes and labels. Duplicate the table
    # and recalculate both headers. Only called on tiny buffers built here.
    n = len(disk)//S
    struct.pack_into('<II', disk, 454, 1, n-1)
    table = disk[2*S:2*S+TABLE]
    disk[(n-33)*S:(n-1)*S] = table
    for here, other, lba in ((1, n-1, 2), (n-1, 1, n-33)):
        header = memoryview(disk)[here*S:(here+1)*S]
        struct.pack_into('<8s4I4Q', header, 0, b'EFI PART', 65536, 92, 0, 0, here, other, 34, n-34)
        header[56:72] = UUID(int=17).bytes_le
        struct.pack_into('<QIII', header, 72, lba, 128, 128, crc32(table))
        struct.pack_into('<I', header, 16, crc32(header[:92]))


def synthetic():
    disk = bytearray(SECTORS*S)
    disk[510:512] = b'\x55\xaa'
    disk[450] = 0xee
    source = fixture()[4*B:25*B]
    for i, (kind, first, count) in enumerate(zip(check.KINDS, START, COUNTS)):
        a = 2*S+128*i
        disk[a:a+16] = kind.bytes_le
        disk[a+16:a+32] = UUID(int=30+i).bytes_le
        struct.pack_into('<3Q', disk, a+32, first, first+count*8-1, i << 48)
        disk[a+56:a+64] = 'TEST'.encode('utf-16-le')
        p = first*S
        disk[p:p+count*B] = source[:count*B]
        for index in (0, 1):
            nx = memoryview(disk)[p+index*B:p+(index+1)*B]
            nx[72:88] = UUID(int=40+i).bytes
            struct.pack_into('<Q', nx, 40, count)
            checksum(nx)
        # Recovery data marker well outside the checkpoint records.
        if i == 2:
            disk[p+11*B:p+12*B] = bytes(range(256))*16
    mirrors(disk)
    return disk


def blank_copy(move=True, gpt_only=False):
    # This lab cannot read a user-supplied disk. It always creates its own
    # 201 KiB sample and a new 1225 KiB zero-initialized target.
    src = synthetic()
    dst = bytearray(len(src)+check.MIB)
    off = START[2]*S
    dst[:off] = src[:off]
    shift = check.MIB if move else 0
    dst[off+shift:off+shift+COUNTS[2]*B] = src[off:off+COUNTS[2]*B]
    start = START[2]+shift//S
    struct.pack_into('<QQ', dst, 2*S+2*128+32, start, start+COUNTS[2]*8-1)
    if gpt_only:
        struct.pack_into('<Q', dst, 2*S+128+40, start-1)
    mirrors(dst)
    return dst


def log_sizes():
    return dict(physical_partition_bytes={n: c*B for n, c in zip(check.NAMES, COUNTS)},
                volume_group_matches=True, sectors=SECTORS, sector_bytes=S, data_total_kib=COUNTS[1]*4,
                data_available_kib=4, host_available_kib=4096, host_required_kib=5)


class Geometry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.path = self.dir/'trial.raw'

    def materialize(self, data):
        with self.path.open('xb') as image:
            image.write(data)

    def inspect(self, data, verify=False):
        self.materialize(data)
        before = hashlib.sha256(data).digest()
        if verify:
            cmd = subprocess.run(['sgdisk', '--verify', str(self.path)], check=True,
                                 capture_output=True, env=dict(os.environ, LC_ALL='C'))
            self.assertIn(b'No problems found', cmd.stdout)
        try:
            return check.inspect(self.path)
        finally:
            self.assertEqual(before, hashlib.sha256(self.path.read_bytes()).digest())

    def test_independent_copy_recovery_relocated(self):
        first = synthetic()
        plan = check.assess(self.inspect(first, True), log_sizes(), 1, 1)
        self.assertFalse(plan['blocked'])
        self.assertFalse(plan['write_authorized'])
        expected = plan['sample_projection']
        original = self.path
        self.path = self.dir/'new.raw'
        copy = blank_copy()
        result = self.inspect(copy, True)
        self.assertEqual(original.read_bytes(), first)
        self.assertEqual(result['raw_bytes'], plan['candidate_bytes'])
        self.assertEqual(result['partitions']['recovery']['first'], expected['recovery_first'])
        self.assertEqual(result['partitions']['recovery']['last'], expected['recovery_last'])
        self.assertEqual(result['gap_before_recovery'], check.MIB)
        self.assertEqual(copy[START[2]*S:START[2]*S+check.MIB], bytes(check.MIB))
        self.assertEqual(copy[2*S:2*S+2*128+32], first[2*S:2*S+2*128+32])
        self.assertEqual(copy[2*S+2*128+48:2*S+TABLE], first[2*S+2*128+48:2*S+TABLE])
        for i, name in enumerate(check.NAMES):
            old = START[i]*S
            new = result['partitions'][name]['first']*S
            size = COUNTS[i]*B
            self.assertEqual(first[old:old+size], copy[new:new+size])
        self.assertEqual(result['partitions']['system_store']['apfs_bytes'], COUNTS[1]*B)
        self.assertEqual(check.layout.read_layout(original)['boot_uuid'],
                         check.layout.read_layout(self.path)['boot_uuid'])

    def test_only_relocate_secondary_no_benefit(self):
        geom = self.inspect(blank_copy(move=False), True)
        self.assertEqual(geom['gap_before_recovery'], 0)
        self.assertGreaterEqual(geom['gap_after_recovery'], check.MIB)
        self.assertEqual(geom['partitions']['system_store']['apfs_bytes'], COUNTS[1]*B)
        self.assertIn('nonbaseline_gap', check.assess(geom, log_sizes(), 1, 0)['blocked'])

    def test_only_larger_gpt_not_larger_apfs(self):
        geom = self.inspect(blank_copy(gpt_only=True), True)
        self.assertEqual(geom['partitions']['system_store']['unclaimed_bytes'], check.MIB)
        self.assertEqual(geom['partitions']['system_store']['apfs_bytes'], COUNTS[1]*B)
        record = dict(log_sizes(),sectors=SECTORS+check.MIB//S)
        record['physical_partition_bytes']['system_store'] += check.MIB
        result = check.assess(geom, record, 1, 0)
        self.assertEqual(result['blocked'], ['gpt_apfs_size_difference'])
        self.assertIsNone(result['future_data_available_kib'])

    def test_raw_tail_without_metadata(self):
        with self.assertRaisesRegex(ValueError, 'protective MBR'):
            self.inspect(synthetic()+bytes(check.MIB))

    def test_bad_secondary_crc(self):
        disk = synthetic()
        disk[-S+16] ^= 1
        with self.assertRaisesRegex(ValueError, 'GPT header checksum'):
            self.inspect(disk)

    def test_conflicting_recovery(self):
        disk = synthetic()
        struct.pack_into('<Q', disk, 2*S+2*128+32, START[2]-8)
        mirrors(disk)
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            self.inspect(disk)

    def test_invalid_recovery_apfs(self):
        disk = synthetic()
        disk[START[2]*S+144] ^= 1
        with self.assertRaisesRegex(ValueError, 'APFS metadata checksum'):
            self.inspect(disk)

    def test_require_complete_or_matching_evidence(self):
        geometry = self.inspect(synthetic())
        for log, reason in ((None, 'no_working_session'),
                            (dict(log_sizes(),sectors=4096), 'size_mismatch'),
                            (dict(log_sizes(),data_total_kib=32), 'size_mismatch'),
                            (dict(log_sizes(),host_available_kib=1900),
                             'insufficient_space_for_separate_copy')):
            with self.subTest(reason=reason):
                result = check.assess(geometry, log, 1, 1)
                self.assertEqual(result['blocked'], [reason])
                self.assertNotIn('sample_projection', result)
        with self.assertRaisesRegex(ValueError, 'invalid MiB'):
            check.assess(geometry, log_sizes(), -1, 0)

    def test_do_not_follow_image_links(self):
        self.materialize(synthetic())
        link = self.dir/'alias'
        link.symlink_to(self.path)
        with self.assertRaisesRegex(ValueError, 'regular offline'):
            check.inspect(link)

    def test_captured_roles_and_sizes(self):
        self.materialize(synthetic())
        anchors = {}
        geometry = check.inspect(self.path, anchors)
        (self.dir/'started').mkdir()
        kernel = self.dir/'started/test.kernel.log'
        lines = ['XnuDisk: 402 blocks of 512 bytes (0 MB)\n']
        for i, count in enumerate(COUNTS, 1):
            lines.append(f'xnu] disk0s{i} device_handle block size 4096 block count {count} features\n')
        for i, key in enumerate(('system', 'preboot', 'data'), 1):
            lines.append(f'xnu] disk9s{i} vol-uuid: {anchors[key]} block size: 4096\n')
        kernel.write_text(''.join(lines))
        (self.dir/'readback.log').write_text('/dev/disk9s3   84 32 4 70% 70 61 12% /System/Volumes/Data\n')
        (self.dir/'select.log').write_text('YUDI_STORAGE1 status=ok reason=none available_kib=4096 required_kib=5 reuse=0\n')
        report = check.snapshot(self.dir, anchors)
        self.assertEqual(report, log_sizes())
        self.assertFalse(check.assess(geometry, report, 1, 1)['blocked'])
        anchors['data'] = UUID(int=44)
        kernel.write_text(''.join(lines).replace('block count 12 ', 'block count 13 '))
        wrong = check.assess(geometry, check.snapshot(self.dir, anchors), 1, 1)
        self.assertEqual(wrong['blocked'], ['physical_partition_mismatch', 'volume_identity_mismatch'])
        self.assertNotIn('sample_projection', wrong)

    def test_foreign_mount_not_data(self):
        (self.dir/'started').mkdir()
        (self.dir/'started/test.kernel.log').write_text('XnuDisk: 402 blocks of 512 bytes (0 MB)\n')
        (self.dir/'readback.log').write_text('/dev/disk3s5   84 32 4 70% 70 61 12% /\n')
        with self.assertRaisesRegex(ValueError, 'missing or conflicting'):
            check.snapshot(self.dir)


if __name__ == '__main__':
    unittest.main()
