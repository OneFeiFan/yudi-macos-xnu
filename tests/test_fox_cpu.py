# SPDX-License-Identifier: MIT
"""Run the read-only REC CPU diagnostic on a pair of synthetic procfs trees."""
from pathlib import Path
import os
import shutil
import subprocess as sp
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/boot-menu/read-cpu.sh"
BOOT = "12345678-abcd-abcd-abcd-0123456789ab"
KIT = "/data/adb/yudi-native/releases/kit-1234567890abcdef"
BASE = f"data/test.img.yudi/visible-ab/zero-diag-recovery-{BOOT}-201"
LIVE = "tmp/yudi-recovery-live"


def put(root, path, value):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{value}\n")


def task(root, step, pid, name, parent, cpu, allowed, command="", tid=None):
    tid = tid or pid
    fields = [0] * 40
    fields[3:5] = ["S", parent]
    fields[14], fields[15], fields[22], fields[39] = 31 + 4 * step, 17, tid + 100, cpu
    stat = f"{tid} ({name}) " + " ".join(map(str, fields[3:]))
    if pid == tid:
        put(root, f"proc/{pid}/stat", stat)
        (root / f"proc/{pid}/cmdline").write_bytes((command + "\0").encode())
    path = f"proc/{pid}/task/{tid}"
    put(root, f"{path}/stat", stat)
    put(root, f"{path}/status", f"Name:\t{name}\nCpus_allowed_list:\t{allowed}")
    put(root, f"{path}/schedstat", f"{12345678900 + step*5100} {33000 + step*1200} {8 + step}")


def tree(root, step, first=4):
    put(root, "proc/sys/kernel/random/boot_id", BOOT)
    put(root, "proc/sys/kernel/sched_schedstats", 1)
    put(root, "proc/uptime", f"{20+step}.05 120.5")
    put(root, "sys/devices/system/cpu/online", "0-7")
    put(root, "sys/module/firmware_class/parameters/path", KIT + "/firmware")
    for key, value in dict(cpus=8-first, cpu_first=first, park_secondaries=0, disk="/data/test.img").items():
        put(root, f"sys/module/xnu/parameters/{key}", value)
    put(root, BASE+".boot-id", BOOT)
    for role, pid, name in (("insmod", 30, "modules/xnu.ko"), ("host", 40, "bin/yudi-gpu"),
                            ("bridge", 50, "bin/display-bridge")):
        put(root, BASE+f".{role}.pid", pid)
        put(root, BASE+f".{role}.starttime", pid+100)
        task(root, step, pid, "test ) worker", 1, first, str(first) if role == "insmod" else "0-7",
             f"loader\0{KIT}/{name}")
    put(root, f"{LIVE}/native.pid", 60)
    task(root, step, 60, "yudi-native-dis", 1, 2, "0-3", f"{KIT}/rec/yudi-native-display\0/{LIVE}/display.sock")
    for cpu in range(first+1, 8):
        task(root, step, 30+cpu, "xnu-cpu", 2, cpu, str(cpu))
    host_exe = root / "proc/40/exe"
    if not host_exe.is_symlink():
        host_exe.symlink_to(f"{KIT}/bin/yudi-gpu")
    task(root, step, 40, "gpu worker", 1, 1+step, "0-2,4-7", tid=71)
    task(root, step, 72, "ld-linux", 40, 7, "0-7", "unrelated")


class RecoveryCpu(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.a, self.b = Path(td.name) / "first", Path(td.name) / "second"
        tree(self.a, 0)
        tree(self.b, 1)

    def run_tool(self, success=True, busy=False):
        env = os.environ.copy()
        command = ["sh"]
        if busy:
            binary = shutil.which("busybox")
            if not binary:
                self.skipTest("no BusyBox")
            tools = self.a.parent / "tools"
            tools.mkdir()
            for name in ("awk", "cat", "tr", "grep", "readlink", "dd"):
                (tools / name).symlink_to(binary)
            env["PATH"] = str(tools)
            command = [binary, "sh"]
        result = sp.run(command + [SCRIPT, "--fixture", self.a, self.b],
                        text=True, capture_output=True, timeout=8, env=env)
        self.assertEqual(result.returncode, 0 if success else 2, result.stdout + result.stderr)
        if not success:
            self.assertNotRegex(result.stdout, r"binding=[0-9]")
        return result.stdout + result.stderr

    def test_cpu_and_workers(self):
        output = self.run_tool()
        self.assertIn("binding=4,5,6,7 gpu_threads=1", output)
        self.assertIn("allowed=0-3->0-3 overlap=no", output)
        self.assertIn("last_cpu=1->2 ticks=4 run_ns=5100 wait_ns=1200 slices=1", output)
        self.assertIn("role=host pid=40 tid=71 main=0", output)
        self.assertNotIn("pid=72", output)

    def test_all_cpus(self):
        tree(self.a, 0, first=0)
        tree(self.b, 1, first=0)
        out = self.run_tool()
        self.assertIn("binding=0,1,2,3,4,5,6,7 gpu_threads=1", out)
        self.assertIn("fixed=11->11 progressed=8", out)
        self.assertIn("allowed=0-3->0-3 overlap=yes", out)
        self.assertIn("progressed=8", self.run_tool(busy=True))

    def test_all_cpus_cannot_count_a_missing_or_swapped_thread(self):
        tree(self.a, 0, first=0)
        tree(self.b, 1, first=0)
        task(self.b, 1, 32, "xnu-cpu", 2, 3, "3")
        task(self.b, 1, 33, "xnu-cpu", 2, 2, "2")
        self.run_tool(False)
        tree(self.b, 1, first=0)
        (self.b / "proc/32/task/32/stat").unlink()
        self.run_tool(False)

    def test_all_cpus_parked_or_zero_run(self):
        tree(self.a, 0, first=0)
        tree(self.b, 1, first=0)
        task(self.b, 0, 31, "xnu-cpu", 2, 1, "1")
        self.assertIn("progressed=7", self.run_tool())
        put(self.b, "sys/module/xnu/parameters/park_secondaries", 1)
        self.run_tool(False)

    def test_busybox(self):
        self.assertIn("binding=4,5,6,7", self.run_tool(busy=True))

    def test_missing_schedstat_is_not_zero(self):
        (self.b / "proc/40/task/40/schedstat").unlink()
        put(self.b, "proc/sys/kernel/sched_schedstats", 0)
        output = self.run_tool()
        self.assertIn("ticks=4 run_ns=NA wait_ns=NA slices=NA", output)
        self.assertNotIn("wait_ns=1200", output)

    def test_affinity_mismatch_even_when_last_cpu_correct(self):
        put(self.b, "proc/37/task/37/status", "Cpus_allowed_list:\t4-7")
        self.assertIn("allowed=7->4-7", self.run_tool(False))

    def test_affinity_must_be_distinct(self):
        task(self.b, 1, 36, "xnu-cpu", 2, 5, "5")
        self.run_tool(False)

    def test_parked_or_offline(self):
        put(self.b, "sys/module/xnu/parameters/park_secondaries", 1)
        self.run_tool(False)
        put(self.b, "sys/module/xnu/parameters/park_secondaries", 0)
        put(self.b, "sys/devices/system/cpu/online", "0-2,4-7")
        self.run_tool(False)

    def test_stale_owner(self):
        put(self.b, BASE+".host.starttime", 1)
        self.assertIn("host-identity", self.run_tool(False))

    def test_skip_old_session(self):
        old = BASE[:-3]+"195"
        for root in self.a, self.b:
            put(root, old+".boot-id", BOOT)
            put(root, old+".insmod.pid", 30)
            put(root, old+".insmod.starttime", 55)
        self.assertIn("binding=4,5,6,7", self.run_tool())

    def test_native_pid_must_identify_consumer(self):
        (self.b / "proc/60/cmdline").write_bytes(
            f"display-bridge\0/{LIVE}/display.sock\0".encode())
        self.assertIn("native-identity", self.run_tool(False))

    def test_legacy_host_not_accepted(self):
        (self.b / "proc/40/cmdline").write_bytes(f"{KIT}/bin/xm2v-hostcall\0".encode())
        self.assertIn("host-identity", self.run_tool(False))

    def test_wrong_gpu_executable(self):
        path = self.b / "proc/40/exe"
        path.unlink()
        path.symlink_to("/tmp/other/bin/yudi-gpu")
        self.assertIn("host-identity", self.run_tool(False))

    def test_legacy_firmware_root(self):
        put(self.b, "sys/module/firmware_class/parameters/path",
            KIT.replace("yudi-native", "yudi-macos") + "/firmware")
        self.assertIn("reason=firmware", self.run_tool(False))

    def test_busybox_missing_stats(self):
        (self.a / "proc/40/task/40/schedstat").unlink()
        (self.b / "proc/sys/kernel/sched_schedstats").unlink()
        self.assertIn("run_ns=NA wait_ns=NA slices=NA", self.run_tool(busy=True))

    def test_thread_reuse(self):
        path = self.b / "proc/40/task/71/stat"
        path.write_text(path.read_text().replace(" 171 ", " 818 "))
        output = self.run_tool()
        self.assertNotIn("tid=71 ", output)
        self.assertIn("new_tasks=1 gone_tasks=1", output)


if __name__ == "__main__":
    unittest.main()
