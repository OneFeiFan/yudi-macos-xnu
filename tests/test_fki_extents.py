"""Compile the real loader allocator and k27 exclusion parser against a fake FKI."""
import os
import re
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "source/xnulinux"
SERIES = SRC / "fki-memory"


def guest_contract():
    """Recover the changed lines at their source offsets, checking patch order."""
    paths = {}
    for patch in sorted(SERIES.glob("00*.patch")):
        for file in patch.read_text().split("+++ b/")[1:]:
            name = file.splitlines()[0]
            lines = paths.setdefault(name, [])
            for hunk in file.split("\n@@ -")[1:]:
                header, body = hunk.split("\n", 1)
                match = re.match(r"\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", header)
                offset = int(match[2]) - 1
                count = int(match[1] or 1)
                old = [line[1:] for line in body.splitlines() if line.startswith((" ", "-"))][:count]
                new = [line[1:] for line in body.splitlines() if line.startswith((" ", "+"))]
                assert len(old) == count and len(new) == int(match[3] or 1)
                if len(lines) < offset + count:
                    lines.extend([None] * (offset + count - len(lines)))
                assert all(live is None or live == text for live, text in zip(lines[offset:], old))
                lines[offset:offset + count] = new
    def source(name):
        lines = paths[name]
        return "\n".join(line or "" for line in lines)
    arm = source("osfmk/arm64/arm_vm_init.c")
    header = source("osfmk/arm/pmap/pmap.h")
    bitmap = header[header.index("#define YUDI_FKI_SHIFT"):header.index("extern boolean_t pmap_is_empty")]
    low = source("osfmk/arm/pmap/pmap_data.h")
    predicate = low[low.index("static inline bool"):low.index("\n}", low.index("pa_valid(")) + 2]
    start = arm.index("#define ARM_VM_EXCLUDED_RESERVE")
    decl = arm[start:arm.index("arm_vm_excluded_size;", start) + len("arm_vm_excluded_size;")]
    start = arm.index("bool\narm_vm_excluded_range(")
    end = arm.index('panic("linux64: FKI exclusion size mismatch");', start)
    return "\n".join([bitmap, predicate, decl, arm[start:arm.index("\n}", end) + 2]])


class FkiExtentsTest(unittest.TestCase):
    def run_loader(self, budgets=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "guest.inc").write_text(guest_contract())
            binary = path / "contract"
            subprocess.run([
                os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                "-no-pie", "-I", tmp, "-I", SRC / "xnu-ko",
                ROOT / "tests/fki_extents.c", "-o", binary,
            ], check=True)
            if budgets is None:
                subprocess.run([binary], check=True)
            else:
                subprocess.run([binary, "--budget"], input=budgets, text=True, check=True)

    def test_loader_and_guest(self):
        self.run_loader()

    def test_budget_to_loader(self):
        script = (ROOT / "tools/device-launch/fki-budget.sh").read_text()
        cases = []
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc / "cmdline").write_text("androidboot.slot_suffix=_a\n")
            (proc / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8)))
            for name in ("carve_mb", "reserve_mb", "mapped_carve_size"):
                (proc / name).write_text("0\n")
            for total, guard in ((8192, 1024), (12288, 1536), (16384, 2048)):
                for mode in ("desktop", "install", "restore"):
                    minimum = 3072 if mode == "desktop" else 2048
                    for slack in (0, 63, 64):
                        free = minimum + guard + 512 + slack
                        (proc / "meminfo").write_text(f"MemTotal: {total*1024} kB\nMemFree: {free*1024} kB\n")
                        text = subprocess.check_output([
                            "sh", "-c", script + '\nyudi_fki_budget "$1" "$2" "$2"', "budget", mode, tmp
                        ], text=True)
                        data = dict(x.split("=") for x in text.split()[1:])
                        self.assertEqual(int(data["ram_min_mb"]), minimum)
                        self.assertEqual(int(data["host_guard_mb"]), guard)
                        cases.append(f"{free} {guard} {minimum} {int(data['ram_mb'])}\n")
        self.run_loader("".join(cases))

    def test_guest_loan(self):
        self.compile_loan("fki_loan.c")

    def test_gpu_submit(self):
        self.compile_loan("fki_submit.c")

    @unittest.skipUnless(shutil.which("rustc"), "Rust is needed for the B13 renderer experiment")
    def test_renderer_receipts(self):
        source = (SERIES / "fki_render.rs").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipts.rs"
            path.write_text("mod renderer {\n" + (ROOT / "tests/fki_receipts.rs").read_text()
                            + "\n" + source[source.index("struct Receipt {"):] + "\n}\n")
            out = path.with_suffix("")
            subprocess.run(["rustc", "--test", "--edition=2021", path, "-o", out], check=True)
            subprocess.run([out], check=True)

    def compile_loan(self, filename):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "loan"
            subprocess.run([
                os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                "-no-pie", "-pthread", "-I", SRC / "xnu-ko", "-I", SERIES,
                ROOT / "tests" / filename, "-o", binary,
            ], check=True)
            subprocess.run([binary], check=True)

    def test_kc_memory_contract(self):
        verify = runpy.run_path(str(SRC / "scripts/verify-hosted-kc.py"))["verify_memory_contract"]

        class FakeKC:
            entries = []

            def macho(self, name):
                return name

            def symbols(self, image):
                return self.entries

            def file_offset(self, address, size):
                return address

        kc = FakeKC()
        data = bytes([255]) * 16
        verify(kc, data, False)
        with self.assertRaises(ValueError):
            verify(kc, data, True)
        kc.entries = [("_linux64_fki_holes_v1", 0x0f, 1, 0, 8)]
        verify(kc, data, True)
        with self.assertRaises(ValueError):
            verify(kc, data, False)
        with self.assertRaises(ValueError):
            verify(kc, bytes(16), True)
        with self.assertRaises(ValueError):
            verify(kc, data, True, True)
        kc.entries.append(("_yudi_guest_loan_kick", 0x0f, 1, 0, 16))
        verify(kc, data, True, True)
        with self.assertRaises(ValueError):
            verify(kc, data, True)
        kc.entries.pop()
        kc.entries *= 2
        with self.assertRaises(ValueError):
            verify(kc, data, True)

    def test_cannot_reuse_split_tree_for_a_standard_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            arm = Path(tmp, "osfmk/arm64/arm_vm_init.c")
            arm.parent.mkdir(parents=True)
            arm.write_text("uint64_t linux64_fki_holes_v1;")
            proc = subprocess.run(["python3", SRC / "scripts/apply-hosted-patches.py",
                                   tmp, SRC / "xnu-patches"], capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("clean standard build tree", proc.stderr)


if __name__ == "__main__":
    unittest.main()
