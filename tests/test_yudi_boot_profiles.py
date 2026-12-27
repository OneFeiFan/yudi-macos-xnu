# SPDX-License-Identifier: MIT
"""Offline boot-v4 fixtures only. No device or real firmware required."""
from hashlib import sha256
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
try:
    import yudi_boot_profiles as profiles
    import check_yudi_boot_pair as audit
finally:
    sys.path.pop(0)


def pair(kernel, rd):
    head = bytearray(4096)
    head[:8] = b"ANDROID!"
    struct.pack_into("<IIII", head, 8, len(kernel), len(rd), 0, 1584)
    struct.pack_into("<I", head, 40, 4)
    struct.pack_into("<I", head, 1580, 4096)
    data = kernel.ljust(8192, b"\0") + rd.ljust(4096, b"\0") + bytes(8192)
    android = bytes(head) + data
    cmd = b"mem=8G fki.carve_base=0xA0000000 fki.carve_mb=7424 fki.carve_shm_mb=1024"
    head[44:44+len(cmd)] = cmd
    mac = bytes(head) + data
    return mac, android, dict(macos=sha256(mac).hexdigest(), android=sha256(android).hexdigest(),
                              kernel=sha256(kernel).hexdigest())


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src, self.out = self.root / "base.img", self.root / "pair"
        rd = b"ramdisk"
        self.mac, self.android, first = pair(b"A" * 5000, rd)
        _, self.other, second = pair(b"B" * 5000, rd)
        pins = patch.multiple(profiles, SIZE=len(self.mac), PAIRS={"first": first, "second": second},
                              RAMDISK=sha256(rd).hexdigest())
        pins.start()
        self.addCleanup(pins.stop)
        self.src.write_bytes(self.mac)

    def test_only_cmdline_changes_and_no_overwrite(self):
        profiles.build(self.src, self.out)
        profiles.verify(self.out)
        self.assertEqual(self.mac, self.src.read_bytes())
        self.assertEqual(self.mac, (self.out / "macos.img").read_bytes())
        self.assertEqual(self.android, (self.out / "android.img").read_bytes())
        self.assertFalse(self.src.samefile(self.out / "macos.img"))
        self.assertGreater(audit.check_headers(self.out), 0)
        with self.assertRaises(FileExistsError):
            profiles.build(self.src, self.out)

    def test_reject_unrecognized_firmware_and_extra_options(self):
        for sample in (self.mac[:-1], self.android, self.mac[:-1] + b"x",
                       self.mac.replace(b"mem=8G", b"mem=2G"),
                       self.mac.replace(b"1024\0\0\0\0\0", b"1024 test"),
                       self.mac[:16384] + b"x" + self.mac[16385:]):
            self.src.write_bytes(sample)
            with self.assertRaises(ValueError):
                profiles.build(self.src, self.out)
            self.assertFalse(self.out.exists())

    def test_reject_mixed_pair_and_modified_report(self):
        profiles.build(self.src, self.out)
        (self.out / "android.img").write_bytes(self.other)
        with self.assertRaisesRegex(ValueError, "mixed"):
            profiles.verify(self.out)
        with self.assertRaisesRegex(ValueError, "payload"):
            audit.check_headers(self.out)
        (self.out / "android.img").write_bytes(self.android)
        (self.out / "profiles.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "profiles.json"):
            profiles.verify(self.out)

    def test_refuse_symlinks(self):
        link = self.root / "link"
        link.symlink_to(self.src)
        with self.assertRaises(ValueError):
            profiles.build(link, self.out)
        link.unlink()
        link.symlink_to(self.out)
        with self.assertRaises(FileExistsError):
            profiles.build(self.src, link)
