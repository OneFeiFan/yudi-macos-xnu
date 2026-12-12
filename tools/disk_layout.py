"""Read the boot IDs from an offline yudi raw image. Never mounts or edits it.

Subset of the Apple File System Reference (containers, object maps, volumes).
Only the GPT, container checkpoints and volume metadata are read. Unsupported
formats require explicit IDs from the image builder instead of a guessed UUID.
"""
import json
import os
from pathlib import Path
import struct
import uuid
import zlib

APFS = uuid.UUID('7c3457ef-0000-11aa-aa11-00306543ecac')
BLOCK = 4096
SYSTEM, PREBOOT, DATA = 1, 16, 64


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_at(file, offset, size):
    file.seek(offset)
    result = file.read(size)
    require(len(result) == size, 'Truncated raw disk')
    return result


def partition(file, length):
    for sector in (512, 4096):
        header = read_at(file, sector, sector)
        if header[:8] == b'EFI PART':
            break
    else:
        raise ValueError('Expected a raw GPT image, not an archive or a partition')
    size, crc = struct.unpack_from('<II', header, 12)
    require(92 <= size <= sector and
            zlib.crc32(header[:16] + bytes(4) + header[20:size]) == crc,
            'Invalid GPT header checksum')
    lba, count, stride, table_crc = struct.unpack_from('<QIII', header, 72)
    current, backup, first, last = struct.unpack_from('<4Q', header, 24)
    require(current == 1 and 2 <= lba < first <= last < backup < length // sector
            and stride >= 128 and 0 < count * stride <= min(1 << 20, (first-lba)*sector),
            'Invalid GPT geometry')
    table = read_at(file, lba * sector, count * stride)
    require(zlib.crc32(table) == table_crc, 'Invalid GPT partition table checksum')
    found = []
    for offset in range(0, len(table), stride):
        if table[offset:offset+16] == APFS.bytes_le:
            start, end = struct.unpack_from('<QQ', table, offset+32)
            require(first <= start <= end <= last, 'APFS partition outside GPT bounds')
            found.append((start * sector, (end - start + 1) * sector))
    require(len(found) == 1, 'Expected one GPT Apple_APFS partition')
    return found[0]


def verify(block):
    a = b = 0
    for word in struct.unpack_from('<1022I', block, 8):
        a += word
        b += a
    mod = 0xffffffff
    low = mod - (a+b) % mod
    high = mod - (a+low) % mod
    require(struct.unpack_from('<II', block) == (low, high), 'APFS metadata checksum failed')
    return block


def u64(block, offset):
    return struct.unpack_from('<Q', block, offset)[0]


def volumes(file, start, size):
    def read(index):
        require(0 <= index < size // BLOCK, 'APFS block outside partition')
        return read_at(file, start + index * BLOCK, BLOCK)

    primary = verify(read(0))
    require(primary[32:36] == b'NXSB' and struct.unpack_from('<I', primary, 36)[0] == BLOCK,
            'Only 4096-byte APFS containers are supported')
    count = struct.unpack_from('<I', primary, 104)[0]
    base = u64(primary, 112)
    require(1 <= count <= 4096 and base > 0, 'Unsupported APFS checkpoint layout')
    # A cold copy can contain older checkpoints in this ring. Only accept
    # the latest checksum-valid superblock for this exact container.
    nx = primary
    for index in range(base, base+count):
        block = read(index)
        if (block[32:40] == primary[32:40] and block[72:88] == primary[72:88]
                and u64(block, 16) > u64(nx, 16)):
            nx = verify(block)
    require(0 < u64(nx, 40) <= size // BLOCK, 'Invalid APFS container size')
    xid = u64(nx, 16)
    ids = {oid: i for i, oid in enumerate(struct.unpack_from('<100Q', nx, 184)) if oid}
    omap = verify(read(u64(nx, 160)))
    require(omap[24:26] == b'\x0b\x00' and u64(omap, 16) <= xid, 'Invalid APFS object map')
    tree = verify(read(u64(omap, 48)))
    flags, level, keys, offset, length = struct.unpack_from('<HHIHH', tree, 32)
    end = BLOCK - 40  # root node trailer
    table = 56 + offset
    require(flags == 7 and level == 0 and 0 < keys * 4 <= length and table+length <= end
            and u64(tree, 16) <= xid and tree[28:30] == b'\x0b\x00',
            'Expected a single fixed-size APFS container object-map leaf')
    latest = {}
    for index in range(keys):
        key, value = struct.unpack_from('<HH', tree, table + 4*index)
        pos = table + length + key
        require(pos + 16 <= end - value and value >= 16, 'Invalid APFS key/value offsets')
        oid, version = struct.unpack_from('<QQ', tree, pos)
        if oid in ids and latest.get(oid, (0,))[0] < version <= xid:
            latest[oid] = (version, *struct.unpack_from('<IIQ', tree, end-value))
    require(latest.keys() == ids.keys(), 'Incomplete APFS volume map')
    for oid, (version, flags, length, address) in latest.items():
        require(not flags & 13 and length == BLOCK, 'Unsupported APFS volume mapping')
        vol = verify(read(address))
        require(vol[32:36] == b'APSB' and (u64(vol, 8), u64(vol, 16)) == (oid, version)
                and struct.unpack_from('<I', vol, 36)[0] == ids[oid], 'APFS volume identity mismatch')
        role = struct.unpack_from('<H', vol, 964)[0]
        yield role, uuid.UUID(bytes=vol[240:256]), uuid.UUID(bytes=vol[1008:1024])


def read_layout(path, expected_size=None):
    path = Path(path)
    require(path.is_file(), 'Expected a local raw image file')
    with path.open('rb') as file:
        length = os.fstat(file.fileno()).st_size
        require(expected_size is None or expected_size == length, 'Local and device disk sizes differ')
        items = list(volumes(file, *partition(file, length)))
    def unique(role):
        matches = [(v, group) for kind, v, group in items if kind == role]
        require(len(matches) == 1 and matches[0][0].int, 'Missing or ambiguous System, Data or Preboot')
        return matches[0]
    root, group = unique(SYSTEM)
    data, other = unique(DATA)
    preboot, _ = unique(PREBOOT)
    require(group.int and group == other and len({root, data, preboot}) == 3,
            'No unique matching APFS System and Data volume group')
    # The hosted loader uses the Preboot directory name (the group ID),
    # not the UUID of the Preboot filesystem itself.
    return dict(root_uuid=str(root).upper(), boot_uuid=str(group).upper(),
                preboot_uuid=str(group).upper(), disk_bytes=length)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('raw', type=Path)
    try:
        print(json.dumps(read_layout(parser.parse_args().raw), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
