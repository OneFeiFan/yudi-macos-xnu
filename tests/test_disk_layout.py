"""Offline GPT/APFS fixtures. No system image, root or device required."""
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from uuid import UUID
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from disk_layout import APFS, BLOCK, read_layout


def fixture(sector=512, groups=(10, 10, 0), roles=(1, 64, 16), damage=None):
    image = bytearray(32*BLOCK)
    base = 4*BLOCK
    gpt = memoryview(image)[sector:2*sector]
    part = memoryview(image)[2*sector:2*sector+128]
    part[:16] = APFS.bytes_le
    struct.pack_into('<QQ', part, 32, base//sector, 25*BLOCK//sector-1)
    last = len(image)//sector-1
    struct.pack_into('<8s4I4Q', gpt, 0, b'EFI PART', 65536, 92, 0, 0, 1, last, 3, last-2)
    struct.pack_into('<QIII', gpt, 72, 2, 1, 128, crc32(part))
    struct.pack_into('<I', gpt, 16, crc32(gpt[:92]))

    def block(index, oid, kind, version=9):
        b = memoryview(image)[base+index*BLOCK:base+(index+1)*BLOCK]
        struct.pack_into('<QQI', b, 8, oid, version, kind)
        return b

    for i in (0, 1):
        nx = block(i, 1, 0x80000001, 8+i)
        struct.pack_into('<4sIQ', nx, 32, b'NXSB', BLOCK, 21)
        struct.pack_into('<IIQ', nx, 104, 1, 0, 1)
        # Only the later checkpoint has a usable object map.
        struct.pack_into('<Q', nx, 160, 2 if i else 20)
        struct.pack_into('<3Q', nx, 184, 100, 101, 102)
    struct.pack_into('<Q', block(2, 2, 0x4000000b), 48, 3)
    node = block(3, 3, 0x40000002)
    struct.pack_into('<IHHIHH', node, 28, 11, 7, 0, 3, 0, 16)
    for i in range(3):
        struct.pack_into('<HH', node, 56+4*i, i*16, 16*(i+1))
        struct.pack_into('<QQ', node, 72+16*i, 100+i, 9)
        struct.pack_into('<IIQ', node, BLOCK-40-16*(i+1), 0, BLOCK, 4+i)
        vol = block(4+i, 100+i, 13)
        struct.pack_into('<4sI', vol, 32, b'APSB', i)
        vol[240:256] = UUID(int=i+1).bytes
        struct.pack_into('<H', vol, 964, roles[i])
        vol[1008:1024] = UUID(int=groups[i]).bytes
    for i in range(7):
        b = memoryview(image)[base+i*BLOCK:base+(i+1)*BLOCK]
        words = struct.unpack_from('<1022I', b, 8)
        m = 0xffffffff
        s = sum(words)
        t = sum((1022-k)*v for k, v in enumerate(words))
        low = m - (s+t) % m
        struct.pack_into('<II', b, 0, low, m-(s+low) % m)
    if damage is not None:
        image[damage] ^= 1
    return image


class Layout(unittest.TestCase):
    def read(self, expected=None, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'local.img'
            before = fixture(**kwargs)
            raw.write_bytes(before)
            try:
                return read_layout(raw, expected)
            finally:
                self.assertEqual(raw.read_bytes(), before)

    def test_sector_sizes_and_volume_group(self):
        for sector in (512, 4096):
            with self.subTest(sector=sector):
                result = self.read(sector=sector)
                self.assertEqual(result['root_uuid'], str(UUID(int=1)).upper())
                self.assertEqual(result['boot_uuid'], str(UUID(int=10)).upper())
                self.assertEqual(result['preboot_uuid'], result['boot_uuid'])

    def test_wrong_copy(self):
        with self.assertRaisesRegex(ValueError, 'sizes differ'):
            self.read(expected=123)

    def test_not_a_pair(self):
        for bad in [dict(groups=(10, 11, 0)), dict(roles=(1, 1, 16)), dict(roles=(1, 64, 4))]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.read(**bad)

    def test_corrupt_metadata(self):
        for pos in (512+56, 1024+16, 4*BLOCK+104, 6*BLOCK+48, 8*BLOCK+240):
            with self.subTest(pos=pos), self.assertRaisesRegex(ValueError, 'checksum'):
                self.read(damage=pos)


if __name__ == '__main__':
    unittest.main()
