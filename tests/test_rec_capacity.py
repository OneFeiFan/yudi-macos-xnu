# SPDX-License-Identifier: MIT
"""REC opt-ins. Exercise the actual emitted shell without loading any module."""
import hashlib
import os
import tarfile
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "tools/device-launch"
MEM = runpy.run_path(str(ROOT/"tools/boot-menu/rec-memory.py"))
SHA = runpy.run_path(str(ROOT/"tools/prepare-kit.py"))["sha"]
TEMPLATE = (LAUNCH/"boot-probe.sh").read_text()
PARAMS = b"parmtype=cpus:int\0parmtype=cpu_first:int\0parmtype=park_secondaries:int\0"


class Capacity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for d in ("modules", "bin", "lib", "account"):
            (self.root/d).mkdir()
        self.module = self.root/"modules/xnu.ko"
        self.module.write_bytes(PARAMS)

    def test_desktop_only(self):
        probe = MEM["all_cpu_probe"](self.root, TEMPLATE)
        self.assertIn(MEM["FOUR"], TEMPLATE)
        self.assertNotIn("rec_cpus=", TEMPLATE)
        # Exercise just the mode selector and the argv produced for insmod.
        mode = probe[probe.index('case "'):probe.index("check_memory=0")]
        selector = probe[probe.index("phase=insmod"):probe.index("printf 'BOOT_INSMOD")]
        argv = probe.split('exec insmod "$here/modules/xnu.ko" ', 1)[1].split(" image=", 1)[0]
        for action, expected in (("desktop", (8, 0)), ("install", (4, 4)), ("restore", (4, 4))):
            script = mode + 'set -- ram_mb=7872 rec_wifi=1\n' + selector + "printf '%s\\n' " + argv
            lines = subprocess.check_output(["sh", "-eu", "-c", script, "boot", action], text=True).splitlines()
            self.assertEqual(lines[0], "FKI_REC_CPU cpus=%d cpu_first=%d" % expected)
            self.assertEqual(lines[1:], ["mode=3", "yudi_copy_no_syscfg=1", f"cpus={expected[0]}",
                                         f"cpu_first={expected[1]}", "park_secondaries=0",
                                         "ram_mb=7872", "rec_wifi=1"])

    def test_layout_and_module_mismatch(self):
        for bad in (TEMPLATE.replace("cpu_first=4", "cpu_first=1"),
                    TEMPLATE + "\ncpus=4\n", TEMPLATE.replace("mode=3", "mode=3 park_secondaries=1")):
            with self.assertRaises(ValueError):
                MEM["all_cpu_probe"](self.root, bad)
        self.module.write_bytes(PARAMS.replace(b"cpus:int", b"cpus:short"))
        with self.assertRaises(ValueError):
            MEM["all_cpu_probe"](self.root, TEMPLATE)

    def test_cpu_and_ram_receipts(self):
        log = ("FKI_BUDGET total_kb=15881200 free_kb=10627752 host_guard_mb=1984 ram_min_mb=3072 ram_mb=7872\n"
               "FKI_REC boot_bytes=94846976 margin_mb=256 ram_mb=7872\n"
               "FKI_REC_CPU cpus=8 cpu_first=0\n"
               "xnu: FKI runs 0x10\nxnu: FKI owned 0x1f0000000\n")
        report = MEM["account"](log, 94846976)
        guest = "darwin console: S_RAM_BYTES 8321499136\ndarwin console: S_CPU 8\n"
        MEM["guest_receipt"](report, guest)
        self.assertEqual((report["guest_mib"], report["guest_cpus"]), (7936, 8))
        with self.assertRaises(ValueError):
            MEM["guest_receipt"](report, guest.replace("CPU 8", "CPU 4"))
        with self.assertRaises(ValueError):
            MEM["account"](log.replace("first=0", "first=4"), 94846976)
        with self.assertRaises(ValueError):
            MEM["account"](log + "FKI_REC_CPU cpus=8 cpu_first=0\n", 94846976)

    def test_reclaim_is_once_after_lock_and_never_on_check(self):
        start = (LAUNCH/"start.sh").read_text()
        main, probe = MEM["account_hooks"](start, MEM["all_cpu_probe"](self.root, TEMPLATE))
        for body in (main, probe.replace("@MEMORY_PLAN@", "ram=1234")):
            subprocess.run(["sh", "-n"], input=body, text=True, check=True)
        self.assertEqual((main+probe).count("--release-tail"), 1)
        self.assertLess(main.index("flock -n"), main.index("--release-tail"))
        self.assertLess(main.index("--release-tail"), main.index("start_host before_insmod"))
        self.assertLess(probe.index("yudi-rec-mem\" budget"), probe.index("@MEMORY_PLAN@"))
        self.assertLess(probe.index("phase=insmod"), probe.index("yudi-rec-mem\" prepared"))
        for bad in (start + "\nstage=trace\n", start.replace("stage=trace", "stage=unknown")):
            with self.assertRaises(ValueError):
                MEM["account_hooks"](bad, TEMPLATE)
        cmd = probe[probe.index("phase=memory"):probe.index("@MEMORY_PLAN@")]
        meter = self.root/"bin/yudi-rec-mem"
        meter.write_text('#!/bin/sh\necho "$1"\nexit 1\n')
        meter.chmod(0o700)
        for params, output in (("0 0 desktop", "budget\n"), ("1 0 desktop", ""),
                               ("0 1 desktop", ""), ("0 0 -s", "")):
            run = 'here=$0; check_host=$1; check_memory=$2; single=$3; [ "$3" != desktop ] || single=\n'
            self.assertEqual(subprocess.check_output(["sh", "-eu", "-c", run+cmd,
                                                       self.root, *params.split()], text=True), output)

    def test_unpaired_helper_refused(self):
        account = self.root/"account"
        (account/"yudi-rec-mem").write_bytes(b"not-an-elf")
        (self.root/"lib/libxnu_m2v.so").write_bytes(b"renderer")
        (account/"memory.json").write_text(json.dumps({"sha256": SHA(account/"yudi-rec-mem")}))
        with self.assertRaises(ValueError):
            MEM["stage_account"](self.root, account, ROOT, SHA)
        self.assertFalse((self.root/"bin/yudi-rec-mem").exists())

    def test_reclaim_threshold(self):
        # Changing the amount of resident cache doesn't grant RAM. Changing
        # sampled MemFree does, and only above a complete allocation step.
        for gain, wanted in ((0, 7936), (54615, 7936), (54616, 8192), (228528, 8192)):
            kb = 10627752 + gain
            base = (kb//1024 - 1984 - 512)//64*64
            ram = MEM["proposed_ram"](kb, 1984, base, 94846976, 256)
            self.assertEqual(ram + 64, wanted)

    @unittest.skipUnless(os.getenv("REC_FOUR_KIT") and os.getenv("REC_EIGHT_KIT"),
                         "requires locally prepared four-core and eight-core releases")
    def test_real_pair(self):
        def inventory(root, cpus):
            kit, = root.glob("kit-*.tar.gz")
            boot, requested = MEM["boot_profile"](kit)
            self.assertEqual((boot, requested), (94846976, cpus))
            hashes, text = {}, {}
            with tarfile.open(kit, "r|gz") as stream:
                for member in stream:
                    if member.isdir():
                        continue
                    self.assertTrue(member.isfile())
                    name = member.name.removeprefix("./")
                    self.assertNotIn(name, hashes)
                    file = stream.extractfile(member)
                    digest = hashlib.sha256()
                    if name in {"start.sh", "start-main.sh", "boot-probe.sh", "sha256.installed"}:
                        body = file.read()
                        digest.update(body)
                        text[name] = body.decode()
                        if name.endswith(".sh"):
                            subprocess.run(["sh", "-n"], input=body, check=True)
                    else:
                        for block in iter(lambda: file.read(1 << 20), b""):
                            digest.update(block)
                    hashes[name] = (digest.hexdigest(), member.mode, member.uid, member.gid)
            rows = text["sha256.installed"].splitlines()
            expected = {name: h for h, name in (line.split("  ", 1) for line in rows)}
            self.assertEqual(len(rows), len(expected))
            self.assertEqual(expected, {k: v[0] for k, v in hashes.items()
                                        if k not in {"start.sh", "sha256.installed"}})
            print(kit.name, len(hashes), cpus, "cores, boot", boot)
            return hashes, text

        old, original = inventory(Path(os.environ["REC_FOUR_KIT"]), 4)
        new, candidate = inventory(Path(os.environ["REC_EIGHT_KIT"]), 8)
        changed = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
        print("changes", changed)
        self.assertEqual(changed, ["bin/yudi-rec-mem", "boot-probe.sh", "sha256.installed",
                                   "start-main.sh", "start.sh"])
        self.assertEqual(new["bin/yudi-rec-mem"][1:], (0o700, 0, 0))
        self.assertEqual(original["start.sh"].replace(old["sha256.installed"][0], new["sha256.installed"][0]),
                         candidate["start.sh"])
        probe = MEM["normalize_budget"](original["boot-probe.sh"]).replace(MEM["FOUR"], MEM["ALL"])
        probe = probe.replace("phase=insmod\n", "phase=insmod\n" + MEM["CPU_SELECT"])
        main, probe = MEM["account_hooks"](original["start-main.sh"], probe)
        self.assertEqual((main, probe), (candidate["start-main.sh"], candidate["boot-probe.sh"]))
        print("Exact opt-in hooks, identical remaining members", len(new)-len(changed))
        print("Baseline KC, module, renderer", *[new[n][0][:12] for n in (
            "firmware/kc.bin", "modules/xnu.ko", "lib/libxnu_m2v.so")])


if __name__ == "__main__":
    unittest.main()
