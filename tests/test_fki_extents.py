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
    def run_loader(self, budgets=None, mode="--budget"):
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
                subprocess.run([binary, mode], input=budgets, text=True, check=True)

    def test_loader_and_guest(self):
        self.run_loader()

    def test_independent_budget(self):
        # Last case is a field reading. Smaller SKUs are simulations.
        samples = [(8192*1024, 5700*1024), (12288*1024, 8700*1024), (15881200, 11057084)]
        script = (ROOT / "tools/device-launch/fki-budget.sh").read_text()
        cases = []
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "cmdline").write_text("androidboot.slot_suffix=_a\n")
            (p / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8)))
            for name in ("carve_mb", "reserve_mb", "mapped_carve_size"):
                (p / name).write_text("0\n")
            for total_kb, free_kb in samples:
                (p / "meminfo").write_text(f"MemTotal: {total_kb} kB\nMemFree: {free_kb} kB\n")
                result = subprocess.check_output(["sh", "-c", script +
                    '\nyudi_fki_budget desktop "$1" "$1"', "budget", tmp], text=True)
                row = dict(x.split("=") for x in result.split()[1:])
                cases.append(f"{free_kb//1024} {row['host_guard_mb']} {row['ram_mb']}\n")
        self.run_loader("".join(cases), "--recovery")

    def test_rec_tuned_budget(self):
        import struct
        audit = runpy.run_path(str(ROOT / "tools/boot-menu/rec-memory.py"))
        folder = ROOT / "tools/device-launch"
        binder = runpy.run_path(str(folder / "bind-candidate.py"))
        template = (folder / "boot-probe.sh").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "firmware").mkdir()
            (root / "bin").mkdir()
            (root / "cmdline").write_text("androidboot.slot_suffix=_a\n")
            (root / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8)))
            for name in ("carve_mb", "reserve_mb", "mapped_carve_size"):
                (root / name).write_text("0\n")
            host = root / "bin/xm2v-hostcall"
            host.write_bytes(b"YUDI_M2V_TUNE\0m2v_coop pid=")
            cache = root / "firmware/trustcache.bin"
            cache.write_bytes(b"x")
            kc = root / "firmware/kc.bin"
            kc.write_bytes(struct.pack("<8I", 0xfeedfacf, 0x100000c, 2, 12, 1, 72, 0, 0)
                           + struct.pack("<II16sQQ32x", 0x19, 72, b"__TEXT",
                                         0xffffffe000000000, 85 << 20))
            code = audit["desktop_adjustment"](root, template)
            plan = binder["memory_plan"](folder, True, True, code)
            self.assertIn("fki_loan=1", plan)
            self.assertNotIn("FKI_REC", binder["memory_plan"](folder, True, True))
            # Exercise the emitted shell including the real order of the two calls.
            plan = plan.replace("/proc /sys/module/fki/parameters", '"$2" "$2"')
            for total, free in [(8192*1024, 5700), (12288*1024, 8700), (15881200, 10502),
                                (15881200, 10687), (15881200, 10688), (15881200, 10773)]:
                (root / "meminfo").write_text(f"MemTotal: {total} kB\nMemFree: {free*1024} kB\n")
                for mode in ("desktop", "install", "restore"):
                    env = 'single=' + ('' if mode == 'desktop' else '-s') + '\n'
                    log = subprocess.check_output(["sh", "-ec", env + plan +
                        '\nprintf "BOOT_INSMOD disk=mock %s shared_copy_only=1\\n" "$1"',
                        "budget", mode, tmp], text=True)
                    if mode != "desktop":
                        self.assertNotIn("FKI_REC", log)
                        continue
                    measured = int(re.search(r"FKI_REC boot_bytes=(\d+)", log)[1])
                    observed = audit["account"](log, measured, budget_only=True)
                    if total == 15881200:
                        self.assertEqual(observed["goal_mib"], 8448 if free >= 10688 else 8192)
                    self.assertGreaterEqual(observed["room_mib"] - observed["goal_mib"], 256)
                    with self.assertRaises(ValueError):
                        audit["account"](log, measured + 8, budget_only=True)
            with self.assertRaises(ValueError):
                audit["desktop_adjustment"](root, template.replace("cpus=4", "cpus=8"))
            host.write_bytes(b"old")
            with self.assertRaises(ValueError):
                audit["desktop_adjustment"](root, template)

    def test_recovery_margins(self):
        """Try changing bootstrap sizes, fragmentation and a late host allocation."""
        import errno
        audit = runpy.run_path(str(ROOT / "tools/boot-menu/rec-memory.py"))
        propose, mib = audit["proposed_ram"], 1 << 20
        measured = 94846976
        boot = measured
        samples = []
        def case(free, guard, current, want, *, limit=512, step=0, drain=0, stride=None):
            goal = propose(free*1024, guard, current, boot)
            self.assertGreaterEqual(goal, current)
            self.assertLessEqual(goal + (boot // (64*mib))*64, free - guard - 64)
            samples.append(f"{free} {guard} {goal} {boot//1024} {limit} {stride or limit} "
                           f"{step} {drain} {want}\n")

        # Extra allocation just before or during the last chunk. A low-water
        # violation releases the candidate. The next row uses the new MemFree.
        case(10797, 1984, 8256, 8448, step=2, drain=110)
        case(10797, 1984, 8256, -errno.ENOMEM, step=17, drain=110)
        case(10687, 1984, 8128, 8448)
        case(10797, 1984, 8256, 8704, limit=256)
        case(10797, 1984, 8256, -errno.ERANGE, limit=128)
        case(5700, 1024, 4160, 4352, step=2, drain=69)
        case(8700, 1536, 6592, 6912)
        # A far-away low 256 MiB tail has insufficient metadata space.
        case(8700, 1536, 6592, 6656, stride=800)
        case(8700, 1536, 6592, 6656, step=2, drain=253)
        for boot in (64*mib-16384, 192*mib+16384):
            case(10797, 1984, 8256, 8704)
        self.assertEqual(propose(10797*1024, 1984, 8256, 256*mib+1), 8256)
        self.run_loader("".join(samples), "--recovery-margins")

    def test_rec_account(self):
        import io
        import struct
        audit = runpy.run_path(str(ROOT / "tools/boot-menu/rec-memory.py"))
        # The collection has __PAGEZERO, a 16 KiB image offset, and a
        # sparse virtual segment. Neither file size nor segment sum works.
        header = struct.pack("<8I", 0xfeedfacf, 0x100000c, 2, 12, 3, 216, 0, 0)
        def segment(name, addr, size):
            return struct.pack("<II16sQQ32x", 25, 72, name, addr, size)
        base = 0xfffffff007000000
        data = (header + segment(b"__PAGEZERO", 0, 0x4000) +
                segment(b"__TEXT", base+0x4000, 0x4000) +
                segment(b"__DATA", base+0x55b4000, 0x4000))
        self.assertEqual(audit["kc_span"](io.BytesIO(data)), (0x4000, 0x55b4000))
        with self.assertRaises(ValueError):
            audit["kc_span"](io.BytesIO(data[:-1]))
        text = ("FKI_BUDGET total_kb=15881200 free_kb=11057084 host_guard_mb=1984 "
                "ram_min_mb=3072 ram_mb=8256\n"
                "xnu: FKI runs 0x10\nxnu: FKI owned 0x200000000\n")
        result = audit["account"](text, 94846976)
        self.assertNotIn("offline_only", result)
        self.assertEqual(result["unexplained_tail_mib"], 128)
        self.assertEqual(result["room_mib"], sum(result[k] for k in (
            "boot_cushion_mib", "launcher_adjustment_mib", "loader_rounding_mib",
            "unexplained_tail_mib", "owned_mib")))
        model = audit["account"](text, 94846976, True)["offline_only"]
        self.assertEqual((model["request_mib"], model["goal_mib"]), (8640, 8704))
        for invalid in (text+text, text.replace("1984", "1024"), text.replace("0x10", "0xf")):
            with self.assertRaises(ValueError):
                audit["account"](invalid, 94846976)

    def test_recovery_live_scan(self):
        """The second cold log contains an insmod budget, but no FKI receipts."""
        import errno
        audit = runpy.run_path(str(ROOT / "tools/boot-menu/rec-memory.py"))
        text = ("FKI_BUDGET total_kb=15881200 free_kb=11032296 host_guard_mb=1984 "
                "ram_min_mb=3072 ram_mb=8256\n"
                "BOOT_INSMOD disk=mock ram_mb=8256 shared_copy_only=1\n")
        def report(margin=64, raw=text):
            return audit["account"](raw, 94846976, propose=True, budget_only=True, margin=margin)
        self.assertIsNone(report()["owned_mib"])
        with self.assertRaises(ValueError):
            audit["account"](text, 94846976)
        with self.assertRaises(ValueError):
            report(raw=text.replace("mock ram_mb=8256", "mock ram_mb=8448"))
        with self.assertRaises(ValueError):
            report(raw=text + "xnu: FKI runs 0x10\n")
        for invalid in (0, 63, 65, -64):
            with self.assertRaises(ValueError):
                report(invalid)
        samples = []
        for margin, room, goal in ((64, 85, 8704), (256, 341, 8448)):
            model = report(margin)["offline_only"]
            self.assertEqual(model["goal_mib"], goal)
            target = model["request_mib"]
            self.assertEqual(int(model["projected_over_guard_mib"]), room)
            for drain, expect in ((room, goal), (room+1, -errno.ENOMEM)):
                samples.append(f"10773 1984 {target} 92624 512 512 17 {drain} {expect}\n")
            if margin == 256:
                # Wider gaps use up the bootstrap area of a low 256 MiB run.
                samples.append(f"10773 1984 {target} 92624 512 672 0 0 8192\n")
        self.run_loader("".join(samples), "--recovery-margins")

    def test_recovery_guest_receipt(self):
        receipt = runpy.run_path(str(ROOT / "tools/boot-menu/rec-memory.py"))["guest_receipt"]
        summary = dict(bootstrap_bytes=94846976, goal_mib=8320, owned_mib=None, runs=None)
        log = "darwin console: SAMPLE_RAM_BYTES 8589934592\ndarwin console: SAMPLE_CPU 4\n"
        receipt(summary, log)
        self.assertEqual((summary["guest_mib"], summary["goal_minus_guest_mib"]), (8192, 128))
        self.assertIsNone(summary["runs"])
        for invalid in (log+log, log.replace("SAMPLE_CPU", "OTHER_CPU"), log.replace("CPU 4", "CPU 2")):
            with self.assertRaises(ValueError):
                receipt(summary, invalid)
        with self.assertRaises(ValueError):
            receipt(dict(summary, owned_mib=8320), log)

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
