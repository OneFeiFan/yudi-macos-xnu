from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / "tools/build-guest-trustcache.py"
spec = importlib.util.spec_from_file_location("guest_trustcache", path)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def signed_fixture(path, alternate=False):
    # Minimal Mach-O signature records exercise CodeDirectory hashing, not signing.
    directories = []
    for salt in range(2 if alternate else 1):
        cd = bytearray(44)
        struct.pack_into(">III", cd, 0, 0xFADE0C02, len(cd), 0x20400)
        cd[36:38] = bytes([32, 2])
        cd[40] = salt
        directories.append(bytes(cd))
    index_size = 12 + len(directories) * 8
    signature = struct.pack(">III", 0xFADE0CC0, index_size + sum(map(len, directories)), len(directories))
    offset = index_size
    for i, cd in enumerate(directories):
        signature += struct.pack(">II", 0 if i == 0 else 0x1000, offset)
        offset += len(cd)
    signature += b"".join(directories)
    header = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 2, 6, 1, 16, 0, 0)
    path.write_bytes(header + struct.pack("<4I", 0x1D, 16, 48, len(signature)) + signature)
    return {tool.ENTRY.pack(sha256(cd).digest()[:20], 2, 0, 0) for cd in directories}


class Tests(unittest.TestCase):
    def test_uses_code_directory_and_preserves_base_flags(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            expected = signed_fixture(d / "client", alternate=True)
            original = tool.ENTRY.pack(b"x" * 20, 2, 7, 12)
            (d / "base").write_bytes(tool.HEADER.pack(2, b"b" * 16, 1) + original)
            result = tool.build([d / "client"], d / "out", d / "out.json", d / "base")
            self.assertEqual(result["added_entries"], 2)
            self.assertEqual(tool.base_entries(d / "out")[1], expected | {original})
            self.assertNotEqual(sha256((d / "client").read_bytes()).digest()[:20],
                                next(iter(expected))[:20])
            self.assertEqual(json.loads((d / "out.json").read_text()), result)

    def test_deduplicates_and_is_reproducible(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            signed_fixture(d / "client")
            first = tool.build([d / "client", d / "client"], d / "out", d / "out.json")
            second = tool.build([d / "client"], d / "next", d / "next.json", d / "out")
            self.assertEqual(first["total_entries"], 1)
            self.assertEqual(second["added_entries"], 0)
            self.assertEqual((d / "out").read_bytes(), (d / "next").read_bytes())

    def test_truncated_signature_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "client"
            signed_fixture(p)
            p.write_bytes(p.read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, "truncated code signature"):
                tool.code_hashes(p)

    def test_does_not_leave_unpaired_cache_on_write_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            signed_fixture(d / "client")
            with self.assertRaises(FileNotFoundError):
                tool.build([d / "client"], d / "out", d / "missing/out.json")
            self.assertFalse((d / "out").exists())

    def test_existing_release_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            signed_fixture(d / "client")
            (d / "out").write_bytes(b"previous release")
            with self.assertRaisesRegex(ValueError, "unused output"):
                tool.build([d / "client"], d / "out", d / "out.json")
            self.assertEqual((d / "out").read_bytes(), b"previous release")


if __name__ == "__main__":
    unittest.main()
