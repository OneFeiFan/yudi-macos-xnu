#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Verify the raw base layout, including both GPT copies and the main APFS marker."""

from pathlib import Path
import struct
import sys
import zlib

SECTOR = 512
RAW_BYTES = 50_000_000_000
GPT_HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
PARTITIONS = (
    ("iBootSystemContainer", 40, 1_024_000),
    ("Container", 1_024_040, 86_146_488),
    ("RecoveryOSContainer", 87_170_528, 10_485_688),
)


def read_at(disk, offset, count):
    disk.seek(offset)
    data = disk.read(count)
    if len(data) != count:
        raise ValueError(f"short disk read at byte {offset}")
    return data


def read_table(disk, total_sectors, primary):
    header_lba, peer_lba = (1, total_sectors - 1) if primary else (total_sectors - 1, 1)
    header = read_at(disk, header_lba * SECTOR, SECTOR)
    (sig, revision, size, crc, reserved, current, alternate, first, last, guid,
     entries_lba, count, entry_size, entries_crc) = GPT_HEADER.unpack_from(header)
    if (sig != b"EFI PART" or revision != 0x0001_0000 or reserved
            or not GPT_HEADER.size <= size <= SECTOR or not guid.strip(b"\0")
            or (current, alternate) != (header_lba, peer_lba)):
        raise ValueError(f"invalid GPT header at LBA {header_lba}")
    zeroed_crc = header[:16] + bytes(4) + header[20:size]
    if zlib.crc32(zeroed_crc) != crc:
        raise ValueError(f"GPT header CRC mismatch at LBA {header_lba}")
    if not (0 < count <= 4096 and 128 <= entry_size <= SECTOR and entry_size % 8 == 0):
        raise ValueError(f"unexpected GPT entry layout at LBA {header_lba}")
    table_bytes = count * entry_size
    table_end = entries_lba + (table_bytes + SECTOR - 1) // SECTOR
    if not (1 < first <= last < total_sectors - 1):
        raise ValueError(f"invalid GPT usable range at LBA {header_lba}")
    if not (1 < entries_lba < table_end <= first if primary else last < entries_lba < table_end <= header_lba):
        raise ValueError(f"GPT entries overlap disk data at LBA {header_lba}")
    entries = read_at(disk, entries_lba * SECTOR, table_bytes)
    if zlib.crc32(entries) != entries_crc:
        raise ValueError(f"GPT entries CRC mismatch at LBA {header_lba}")
    return first, last, guid, entry_size, entries


def verify(path, expected_size, partitions):
    size = path.stat().st_size
    if size != expected_size:
        raise ValueError(f"raw disk size {size:,}, expected {expected_size:,}")
    with path.open("rb") as disk:
        total_sectors = expected_size // SECTOR
        primary = read_table(disk, total_sectors, True)
        backup = read_table(disk, total_sectors, False)
        if primary != backup:
            raise ValueError("primary and backup GPT tables differ")

        first, last, _, entry_size, entries = primary
        present = []
        for offset in range(0, len(entries), entry_size):
            entry = entries[offset:offset + entry_size]
            if entry[:16] == bytes(16):
                continue
            start, end = struct.unpack_from("<QQ", entry, 32)
            if not first <= start <= end <= last:
                raise ValueError(f"partition {offset // entry_size} lies outside the usable GPT range")
            name = entry[56:128].decode("utf-16-le").rstrip("\0")
            present.append((offset // entry_size, name, start, end - start + 1))
        expected = [(index, *fields) for index, fields in enumerate(partitions)]
        if present != expected:
            raise ValueError(f"unexpected GPT partitions: {present}; expected {expected}")
        container_offset = partitions[1][1] * SECTOR
        if read_at(disk, container_offset + 32, 4) != b"NXSB":
            raise ValueError(f"missing APFS container marker at byte {container_offset + 32}")


if __name__ == "__main__":
    try:
        verify(Path(sys.argv[1]), RAW_BYTES, PARTITIONS)
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print("Verified disk size, both GPT copies, all three partition offsets and sizes, and the main APFS container marker")
