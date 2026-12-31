# SPDX-License-Identifier: MIT
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import importlib.util
from io import StringIO
import os
import shutil
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zlib import crc32

root = Path(__file__).resolve().parents[1]
vendor = root / "vendor" / "macos27"

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

tool = load("assemble_image", root / "tools" / "assemble_image.py")
verify_disk = load("verify_disk", vendor / "lib" / "verify_disk.py")
check_asif = load("check_asif", vendor / "lib" / "check_asif.py")
sector = 512
disk_sectors = 128
parts = [("iBootSystemContainer", 16, 8), ("Container", 24, 24), ("RecoveryOSContainer", 64, 32)]


def mock_disk(path, partitions=parts, damage=None):
    data = bytearray(sector * disk_sectors)
    entries = bytearray(sector)
    for index, (name, start, size) in enumerate(partitions):
        offset = index * 128
        entries[offset:offset + 32] = bytes(range(1, 33))
        struct.pack_into("<QQ", entries, offset + 32, start, start + size - 1)
        encoded = name.encode("utf-16-le")
        entries[offset + 56:offset + 56 + len(encoded)] = encoded

    for here, peer, tab in ((1, 127, 2), (127, 1, 126)):
        header = bytearray(verify_disk.GPT_HEADER.pack(
            b"EFI PART", 0x10000, 92, 0, 0, here, peer, 8, 125, b"f" * 16,
            tab, 4, 128, crc32(entries),
        ))
        struct.pack_into("<I", header, 16, crc32(header))
        data[here * sector:here * sector + len(header)] = header
        data[tab * sector:(tab + 1) * sector] = entries
    marker = parts[1][1] * sector + 32
    data[marker:marker + 4] = b"NXSB"
    if damage is not None:
        data[damage] ^= 1
    path.write_bytes(data)


class Tests(unittest.TestCase):
    def test_real_manifest_shape(self):
        data = tool.read_manifest()
        self.assertEqual(len(data), 66)
        self.assertEqual(sum(row[1] for row in data), 29_930_705_251)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            private = base / "private"
            layers = private / "layers"
            layers.mkdir(parents=True)
            output = base / "out"
            for index in range(1, 67):
                (layers / f"{index:02d}.bin").write_bytes(bytes([index]) * 16)
            manifest = [(i, 16, sha256(bytes([i]) * 16).hexdigest(), 16) for i in range(1, 67)]
            argv = ["assemble_image", "--inputs", str(private), "--output", str(output), "--check-only"]
            with patch.object(sys, "argv", argv), patch.object(tool, "read_manifest", return_value=manifest), \
                 patch.object(tool, "check_space") as space, patch.object(tool, "build") as build:
                with redirect_stdout(StringIO()):
                    self.assertEqual(tool.main(), 0)
                space.assert_called_once_with(base)
                build.assert_not_called()
                self.assertFalse(output.exists())

                wrong = layers / "41.bin"
                wrong.write_bytes(b"x" * 16)
                errors = StringIO()
                with redirect_stderr(errors):
                    self.assertEqual(tool.main(), 1)
                self.assertIn("layer 41: SHA-256 mismatch", errors.getvalue())
                self.assertFalse(output.exists())

                wrong.write_bytes(b"short")
                errors = StringIO()
                with redirect_stderr(errors):
                    self.assertEqual(tool.main(), 1)
                self.assertIn("layer 41: size 5, expected 16", errors.getvalue())

                output.mkdir()
                marker = output / "sentinel"
                marker.write_bytes(b"unchanged")
                with redirect_stderr(StringIO()):
                    self.assertEqual(tool.main(), 1)
                self.assertEqual(marker.read_bytes(), b"unchanged")

            bad_argv = ["assemble_image", "--inputs", "relative", "--output", str(output)]
            with patch.object(sys, "argv", bad_argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure:
                tool.main()
            self.assertEqual(failure.exception.code, 2)

    def test_disk_space_and_failed_stage_cleanup(self):
        with patch.object(tool.shutil, "disk_usage", return_value=type("Storage", (), {"free": 1024})()):
            with self.assertRaisesRegex(ValueError, "85,056,099,328 required"):
                tool.check_space(Path("/tmp"))
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            output = base / "out"
            with patch.object(tool, "check_dependencies"), \
                    patch.object(tool, "run_stage", side_effect=ValueError("test stage failed")):
                with self.assertRaisesRegex(ValueError, "test stage failed"):
                    tool.build(base, output)
                self.assertEqual(list(base.iterdir()), [])

    def test_partial_physical_chunk_in_middle(self):
        decoder = load("asif2raw", vendor / "bin" / "asif2raw.py")
        with tempfile.TemporaryFile() as backing:
            backing.write(b"abcdefghxy")
            backing.seek(8)
            short = decoder.read_chunk(backing, backing, 8, 8)
            backing.seek(0)
            full = decoder.read_chunk(backing, backing, 8, 8)
            self.assertEqual(short+full, b"xy"+bytes(6)+b"abcdefgh")
            backing.seek(9)
            with self.assertRaisesRegex(ValueError, "short ASIF"):
                decoder.read_chunk(backing, backing, 8, 8)

    def test_asif(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            rows = base / "layers.tsv"
            image = base / "asif.img"
            plain = [b"example", b"end!"]
            rows.write_text("".join(f"{i} 8 unused {len(data)} {sha256(data).hexdigest()}\n"
                                    for i, data in enumerate(plain, 1)))
            image.write_bytes(b"".join(plain))
            check_asif.validate(rows, image)
            image.write_bytes(b"example" + b"BAD!")
            with self.assertRaisesRegex(ValueError, "mismatch in layer 2"):
                check_asif.validate(rows, image)
            image.write_bytes(b"example")
            with self.assertRaisesRegex(ValueError, "truncated in layer 2"):
                check_asif.validate(rows, image)

    def test_disk_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            disk = Path(temp) / "disk.raw"
            mock_disk(disk)
            verify_disk.verify(disk, disk_sectors * sector, parts)
            for invalid in (parts[:-1], [parts[0], ("Container", 25, 24), parts[2]]):
                mock_disk(disk, invalid)
                with self.assertRaisesRegex(ValueError, "unexpected GPT partitions"):
                    verify_disk.verify(disk, disk_sectors * sector, parts)

            for damage, error in ((127 * sector + 16, "header CRC"),
                                  (126 * sector + 30, "entries CRC"),
                                  (parts[1][1] * sector + 32, "APFS")):
                mock_disk(disk, damage=damage)
                with self.assertRaisesRegex(ValueError, error):
                    verify_disk.verify(disk, disk_sectors * sector, parts)

    def test_verify_stage_propagates_sgdisk_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            sandbox = base / "vendor"
            shutil.copytree(vendor, sandbox)
            (sandbox / "lib" / "verify_disk.py").write_text("# success substitute\n")
            sgdisk = base / "sgdisk"
            sgdisk.write_text("#!/bin/sh\nexit 5\n")
            sgdisk.chmod(0o700)
            command = ["bash", sandbox / "scripts" / "04-verify.sh", base / "not-a-real-disk", sys.executable]
            result = subprocess.run(command, env={**os.environ, "PATH": f"{base}:{os.environ['PATH']}"})
            self.assertEqual(result.returncode, 5)

    def test_assembly_stage(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            sandbox = base / "vendor"
            shutil.copytree(vendor, sandbox)
            layers = base / "layers"
            work = base / "work"
            layers.mkdir()
            work.mkdir()
            plain = [b"FIRST", b"SECOND"]
            rows = []
            for index, raw in enumerate(plain, 1):
                encoded = b"bv4-" + struct.pack("<I", len(raw)) + raw + b"bv4$"
                (layers / f"{index:02d}.bin").write_bytes(encoded)
                rows.append(f"{index}\t{len(encoded)}\t{sha256(encoded).hexdigest()}\t{len(raw)}\t{sha256(raw).hexdigest()}\n")
            (sandbox / "data" / "layers.tsv").write_text("".join(rows))
            command = ["bash", sandbox / "scripts" / "02-assemble.sh", layers, work, sys.executable]
            subprocess.run(command, check=True, capture_output=True)
            self.assertEqual((work / "asif.img").read_bytes(), b"".join(plain))
            (layers / "02.bin").write_bytes(b"invalid")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Layer 02 failed to decode", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
