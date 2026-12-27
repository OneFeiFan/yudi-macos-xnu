"""Exercise the actual launch and release scripts with a disposable Android fixture."""
import hashlib
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / "tools/boot-menu"
prepare = runpy.run_path(str(MENU / "prepare.py"))


def compile_fixture(path, code):
    sp.run(["c++", "-std=c++14", "-Wall", "-Wextra", "-Werror", "-I", MENU,
            "-x", "c++", "-", "-o", path], text=True, input=code, check=True)


class FoxBoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.writer = Path(cls.temp.name) / "writer"
        compile_fixture(cls.writer, r'''
#include "yudi-once.hpp"
int main(int argc, char** argv) {
    return argc == 5 && yudi::stage(argv[1], argv[2], argv[3], argv[4], 1800000000) ? 0 : 1;
}''')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = t = Path(tmp.name)
        self.mod = mod = t / "module"
        self.r = r = t / "runtime"
        self.flag = r / ".fox-next"
        self.log = r / ".fox-result"
        self.env = dict(os.environ, TEST=str(t), PATH=str(t) + os.pathsep + os.environ["PATH"])
        mod.mkdir()
        r.mkdir(mode=0o700)
        self.disk = t / "work.img"
        self.disk.write_bytes(bytes(512))
        self.proc = proc = t / "proc"
        (proc / "sys/kernel/random").mkdir(parents=True)
        self.boot = "ae67546a-2aac-48c8-b24a-b21075611097"
        (proc / "sys/kernel/random/boot_id").write_text(self.boot + "\n")
        (proc / "me").mkdir()
        (proc / "me/cgroup").write_text("1:cpu:/system\n2:cpuset:/\n")
        self.tag = "zero-diag-fox-" + self.boot
        for k in ("reserve_mb", "mapped_carve_size", "carve_mb"):
            (proc / k).write_text("0\n")
        (proc / "cmdline").write_text("androidboot.slot_suffix=_a\n")
        (proc / "stat").write_text("".join(f"cpu{i} 0 1\n" for i in range(8)))
        (proc / "meminfo").write_text("MemTotal: 8388608 kB\nMemFree: 6291456 kB\n")
        (proc / "uptime").write_text("48.01 233.01\n")
        binding = runpy.run_path(str(ROOT / "tests/test_candidate_binding.py"))["Binding"]()
        binding.setUp()
        self.addCleanup(binding.doCleanups)
        binding.extents()
        binding.bind(size=512)
        src = binding.root
        probe = src / "boot-probe.sh"
        launch = src / "start.sh"
        sums = src / "sha256.installed"

        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()
        before, old = digest(probe), digest(sums)
        body = probe.read_text().replace("/proc /sys/module/fki/parameters", f"{proc} {proc}")
        body = body.replace("/proc/sys/kernel/random/boot_id", str(proc / "sys/kernel/random/boot_id"))
        body = body.replace("/sys/module/xnu", str(t / "xnu")).replace("/data/local/tmp/xnu", str(t))
        body = body.replace("/data/local/tmp/repro/new.img", str(self.disk))
        body = body.replace("1 167 512", f"1 {self.disk.stat().st_ino} 512")
        self.assertIn("phase=scanout-provider", body)
        probe.write_text(body.split("phase=scanout-provider")[0] + "echo unexpected-load; exit 99\n")
        disk_meta = src / "WORK-DISK"
        old_disk = digest(disk_meta)
        disk_meta.write_text(str(self.disk) + "\n")
        # Keep start-main's validation and ordering. Substitute the Android
        # endpoints and stop before any actual worker, module or app invocation.
        main = src / "start-main.sh"
        old_main = digest(main)
        main.write_text(self.desktop_fixture(main.read_text()))
        sums.write_text(sums.read_text().replace(before, digest(probe))
                        .replace(old_disk, digest(disk_meta)).replace(old_main, digest(main)))
        launch.write_text(launch.read_text().replace(old, digest(sums))
                          .replace("/data/local/tmp/repro/new.img", str(self.disk))
                          .replace("/system/bin/sh", "/bin/sh")
                          .replace("/proc/sys/kernel/random/boot_id", str(proc / "sys/kernel/random/boot_id"))
                          .replace("0:0:700", f"{os.getuid()}:{os.getgid()}:700"))
        self.sha = sha = digest(launch)
        self.release = r / "releases" / ("kit-" + sha[:16])
        self.release.parent.mkdir()
        src.rename(self.release)
        self.config = r / "active.conf"
        self.config.write_text(f"revision=kit-{sha[:16]}\nlauncher_sha256={sha}\n")
        self.config.chmod(0o600)
        for name in ("service.sh", "host.sh", "frames.sh"):
            s = (MENU / name).read_text().replace("/data/adb/modules/yudi.macos.launcher", str(mod))
            s = s.replace("/data/adb/yudi-macos", str(r)).replace("/system/bin/sh", "/bin/sh")
            s = s.replace("0:0:", f"{os.getuid()}:{os.getgid()}:").replace('"$(id -u)" = 0', '1 = 1')
            s = s.replace("/dev/kgsl-3d0", "/dev/null").replace("/dev/dma_heap/system", "/dev/null")
            s = s.replace("/sys/module/xnu", str(t / "xnu")).replace("/proc/", str(proc)+"/")
            s = s.replace("/sys/module/firmware_class", str(t / "firmware_class"))
            (mod / name).write_text(s)
            (mod / name).chmod(0o755)
        script = (ROOT / "magisk/launch.sh").read_text()
        script = script.replace("/data/adb/yudi-macos", str(r)).replace('"$owner" = 0', '1 = 1')
        script = script.replace("/sys/module/xnu", str(t / "xnu")).replace("/system/bin/sh", "/bin/sh")
        script = script.replace("/proc/$$/cgroup", str(proc / "me/cgroup"))
        script = script.replace("/dev/cpuset/", str(t / "cpuset")+"/").replace("/dev/cpuctl/", str(t / "cpu")+"/")
        script = script.replace("/system/bin/setsid", str(t / "no-setsid"))
        (mod / "launch.sh").write_text(script)
        commands = {
            "date": 'echo "${NOW:-1800000030}"',
            "sync": ":",
            "seq": """if [ "$*" = "1 60" ]; then
    echo 1
    if [ "${FAULT:-}" = delayed ]; then echo 2; fi
else /usr/bin/seq "$@"; fi""",
            "sleep": """if [ "${FAULT:-}" = delayed ] && [ -e "$TEST/flush" ]; then
    echo '110,21,shared,1,0' >> "$(cat "$TEST/flush")"
    echo flushed >> "$TEST/flushed"
else echo "301.01 0" > "$TEST/proc/uptime"; fi""",
            "dumpsys": 'echo "SurfaceView com.anland.consumer/MainActivity"',
            "insmod": "exit 77",
            "am": '''case "$1" in
start|force-stop) exit 0;;
get-current-user) echo "${USER_NO:-0}";;
get-started-user-state) echo "${USER_STATE:-RUNNING_UNLOCKED}";;
*) exit 10;; esac''',
            "service": '[ "$2" = "${MISSING:-none}" ] || echo "Service $2: found"',
            "pm": 'test "$*" = "path --user 0 com.anland.consumer" && echo "${APK:-package:/test.apk}"',
            "getprop": '''case "$1" in
ro.product.device) echo yudi;;
ro.boot.slot_suffix) echo "${SLOT:-_a}";;
ro.bootmode) echo "${BOOT:-normal}";;
ro.boot.mode) echo "${EXPLICIT:-}";;
sys.boot_completed) echo "${COMPLETE:-0}";;
ro.sys.safemode) echo "${SAFE:-0}";;
esac'''}
        for name, code in commands.items():
            (t / name).write_text("#!/bin/sh\n" + code + "\n")
            (t / name).chmod(0o755)

    def desktop_fixture(self, script):
        t = self.tmp
        # An in-process replacement for launch() creates only the workers'
        # observable files in the fixture. Do not run commands passed to it.
        stub = r"""
launch() {
    role=$1
    case "$role" in
        kernel|watch|pool) id=$$ ;;
        host) id=701; exe=bin/xm2v-hostcall ;;
        insmod) id=702; exe=modules/xnu.ko ;;
        bridge) id=703; exe=bin/display-bridge ;;
        *) exit 76 ;;
    esac
    echo "$id" > "$base.$role.pid"
    case "$role" in kernel|watch|pool) return 0 ;; esac
    echo 6738 > "$base.$role.starttime"
    mkdir -p "$TEST/proc/$id"
    printf '%s (test worker) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 6738 0\n' "$id" > "$TEST/proc/$id/stat"
    printf 'loader\000%s\000' "$here/$exe" > "$TEST/proc/$id/cmdline"
    case "$role" in
        host)
            echo 'M2V multi-session endpoint ready' > "$base.host.log"
            echo "mapped $here/lib/libxnu_m2v.so" > "$TEST/proc/$id/maps" ;;
        insmod)
            mkdir -p "$TEST/xnu/parameters" "$TEST/firmware_class/parameters"
            echo "$YUDI_WORK_DISK" > "$TEST/xnu/parameters/disk"
            echo "$here/firmware" > "$TEST/firmware_class/parameters/path" ;;
        bridge)
            echo 'source=shared snapshot=0 host_uploads=0 presented=21' > "$base.bridge.log"
            printf '100,20,shared,1,0\n110,21,shared,1,0\n' > "$base.frames.csv"
            case "${FAULT:-ok}" in
                stale) echo old > "$base.boot-id" ;;
                reused) echo 10 > "$base.bridge.starttime" ;;
                upload) echo '110,21,shared,1,1' > "$base.frames.csv" ;;
                frozen) echo '110,21,shared,1,0' > "$base.frames.csv" ;;
                absent) : > "$base.frames.csv" ;;
                delayed) echo '100,20,shared,1,0' > "$base.frames.csv"
                         echo "$base.frames.csv" > "$TEST/flush" ;;
                mismatch) echo 'source=shared snapshot=0 host_uploads=0 presented=41' > "$base.bridge.log" ;;
                wrong-lib) echo "mapped $here/lib/libxnu_m2v.so.old" > "$TEST/proc/701/maps" ;;
                wrong-disk) echo wrong > "$TEST/xnu/parameters/disk" ;;
                exit) touch "$base.exit-trigger" ;;
            esac ;;
    esac
}
"""
        script = script[:script.index("launch() {")] + stub + script[script.index("start_host() {"):]
        # Only a fake OS can pass this point. Tracing, module loading, am,
        # kernel logging and /proc process lifetime are fixture endpoints.
        script = script[:script.index("stage=trace\n")] + """
trace=$TEST/trace
echo "$boot" > "$base.boot-id"
echo 43 > "$base.start"
""" + script[script.index("# Built-in FKI"):]
        script = script[:script.index("if [ ! -d /sys/module/yudi_dma16")] + r"""
test "$tag" = "zero-diag-fox-$boot"
printf '%s %s\n' "$tag" "$mode" >> "$TEST/started"
if [ "${FAIL_START:-0}" != 0 ]; then exit "$FAIL_START"; fi
""" + script[script.index('record "event=disk_identity'):]
        script = script.replace("kill -0", "true").replace("kill -TERM", "true")
        script = script.replace("/sys/class/misc/xnu-hostcall/dev", "/dev/null")
        script = script.replace("/sys/class/misc/xnufb/dev", "/dev/null")
        script = script.replace("/sys/module/xnu", str(t / "xnu")).replace("/dev/dma_heap/system", "/dev/null")
        script = script.replace("$TEST/proc/", "/proc/").replace("/proc/", str(self.proc)+"/")
        script = script.replace("set -eu", 'set -eu\ntest ! -e "/proc/$$/fd/9" || exit 82\nboot=$(cat "$TEST/proc/sys/kernel/random/boot_id")', 1)
        return script

    def stage(self, choice="desktop", slot="_a", ok=True):
        result = sp.run([self.writer, self.r, self.mod, choice, slot])
        self.assertEqual(result.returncode == 0, ok)
        self.assertEqual(self.flag.exists(), ok)

    def consume(self, ok=True, **values):
        result = sp.run(["sh", self.mod / "service.sh"], timeout=10, env=dict(self.env, **values))
        self.assertFalse(self.flag.exists())
        log = self.log.read_text() if self.log.exists() else ""
        self.assertEqual(result.returncode == 0, ok, log)
        return log

    def test_probe_and_one_shot(self):
        self.assertFalse(self.consume())
        self.stage("probe")
        report = self.consume()
        self.assertIn("FKI_BUDGET", report)
        self.assertIn("mode=probe step=checked status=0", report)
        self.assertFalse((self.tmp / "started").exists())
        self.stage()
        workers = [sp.Popen(["sh", self.mod / "service.sh"], env=self.env) for _ in range(2)]
        self.assertEqual([p.wait(timeout=10) for p in workers], [0, 0], self.log.read_text())
        self.assertIn("step=shared status=0", self.consume())
        self.assertIn("YUDI_SHARED_FRAME session=" + self.tag + " serial=21", self.log.read_text())
        self.assertEqual((self.tmp / "started").read_text(), f"{self.tag} observe\n")

    def test_status_precedes_frame_flush(self):
        self.stage()
        log = self.consume(FAULT="delayed")
        self.assertEqual((self.tmp / "flushed").read_text().splitlines(), ["flushed"])
        self.assertIn(f"YUDI_SHARED_FRAME session={self.tag} serial=21", log)
        self.assertEqual(log.count("YUDI_BOOT mode="), 1)
        self.assertEqual((self.tmp / "started").read_text().splitlines(), [f"{self.tag} observe"])

    def test_no_success_from_fork_or_old_evidence(self):
        for fault in ("stale", "reused", "wrong-lib", "wrong-disk", "exit",
                      "frozen", "absent", "mismatch", "upload"):
            with self.subTest(fault=fault):
                # Model different reboots, never retry one on the same session.
                self.boot = hashlib.sha256(fault.encode()).hexdigest()[:32]
                (self.proc / "sys/kernel/random/boot_id").write_text(self.boot + "\n")
                (self.proc / "uptime").write_text("48.1 0\n")
                self.stage()
                result = self.consume(False, FAULT=fault)
                self.assertIn("step=" + ("frames" if fault in ("frozen","absent","mismatch","upload")
                                          else "identity"), result)
                self.assertNotIn("YUDI_SHARED_FRAME ", result)
                self.assertEqual(self.consume(), result)
                (self.tmp / "xnu/parameters/disk").unlink()
                (self.tmp / "xnu/parameters").rmdir()
                (self.tmp / "xnu").rmdir()

    def test_failure_is_consumed(self):
        self.stage()
        self.assertIn("step=launch status=12", self.consume(False, FAIL_START="12"))
        self.consume()
        self.assertEqual(len((self.tmp / "started").read_text().splitlines()), 1)

    def test_default_mode_needs_a_completed_boot(self):
        for env in (dict(BOOT="unknown", COMPLETE="0"), dict(BOOT="recovery", COMPLETE="1"),
                    dict(BOOT="unknown", EXPLICIT="charger", COMPLETE="1")):
            self.stage()
            self.consume(False, **env)
            (self.proc / "uptime").write_text("60.0 0\n")
        self.assertFalse((self.tmp / "started").exists())
        self.stage()
        result = self.consume(BOOT="unknown", COMPLETE="1")
        self.assertIn("step=shared status=0", result)
        self.assertEqual((self.tmp / "started").read_text(), f"{self.tag} observe\n")

    def test_no_unattended_fallback(self):
        for env in [dict(NOW="1800000301"), dict(NOW="1799999999"), dict(BOOT="charger"),
                    dict(SAFE="1"), dict(USER_NO="10"), dict(USER_STATE="RUNNING_LOCKED"),
                    dict(SLOT="_b"), dict(MISSING="SurfaceFlinger"), dict(APK="not installed")]:
            with self.subTest(env=env):
                (self.proc / "uptime").write_text("32.4 0\n")
                self.stage()
                self.consume(False, **env)
                self.consume()
        self.assertFalse((self.tmp / "started").exists())

    def test_unsafe_record_and_pair(self):
        self.stage("bad", ok=False)
        self.stage(slot="other", ok=False)
        self.config.chmod(0o644)
        self.stage(ok=False)
        self.config.chmod(0o600)
        (self.mod / "disable").touch()
        self.stage(ok=False)
        (self.mod / "disable").unlink()
        for trigger in (self.r / ".upgrade-pending", self.tmp / "xnu"):
            self.stage()
            trigger.touch() if trigger.name != "xnu" else trigger.mkdir()
            self.consume(False)
            trigger.unlink() if trigger.is_file() else trigger.rmdir()
        self.stage()
        self.flag.write_bytes(self.flag.read_bytes() + b"extra\n")
        self.consume(False)
        self.stage()
        saved = self.config.read_text()
        self.config.write_text(saved.replace(self.sha, "a"*64))
        self.consume(False)
        self.config.write_text(saved)
        self.stage()
        self.disk.write_bytes(b"short")
        self.assertIn("work disk identity", self.consume(False))
        self.stage()
        (self.proc / "cmdline").write_text("mem=8G\n")
        self.assertIn("limited Linux RAM", self.consume(False))
        self.stage()
        (self.release / "start.sh").write_text("exit 0\n")
        self.assertIn("SHA-256 mismatch", self.consume(False))
        self.assertFalse((self.tmp / "started").exists())

    def test_experimental_package_only(self):
        base, opt = self.tmp / "original.zip", self.tmp / "fox.zip"
        prepare["module"](base, opt)
        with zipfile.ZipFile(base) as a, zipfile.ZipFile(opt) as b:
            self.assertEqual(set(b.namelist()) - set(a.namelist()), {"host.sh", "service.sh", "frames.sh"})
            for name in a.namelist():
                if name != "module.prop":
                    self.assertEqual(a.read(name), b.read(name))

    @unittest.skipUnless(os.getenv("YUDI_FOX_SOURCE"), "optional pinned OrangeFox git input")
    def test_pinned_recovery_dispatch(self):
        dest = self.tmp / "fox"
        prepare["replay"](Path(os.environ["YUDI_FOX_SOURCE"]), dest, prepare["source_patch"]())
        source = (dest / "gui/action.cpp").read_text()
        method = source[source.index("int GUIAction::reboot("):source.index("int GUIAction::home(")]
        method = method.replace("/data/adb/yudi-macos", str(self.r)).replace(
            "/data/adb/modules/yudi.macos.launcher", str(self.mod))
        method = method.replace("geteuid()", "0").replace("sync();", "").replace("time(nullptr)", "1800000000")
        code = r'''
#include "yudi-once.hpp"
int state, errors;
std::string target;
struct GUIAction { int simulate; int reboot(std::string); };
struct DataManager {
    static int GetIntValue(std::string key) {return key == "tw_reboot_system";}
    static std::string GetStrValue(std::string) {return "main";}
    static void SetValue(std::string k, int v) {if (k=="tw_gui_done") state=v;}
    static void SetValue(std::string k,std::string v) {if (k=="tw_reboot_arg") target=v;}
};
struct {bool Is_Mounted_By_Path(std::string) {return true;}} PartitionManager;
#define TW_ACTION_BUSY "tw_busy"
namespace android { namespace base {
std::string GetProperty(std::string k,std::string) {return k=="ro.product.device"?"yudi":"_a";}
}}
void gui_changePage(std::string) {}
void gui_err(std::string) {++errors;}
''' + method + r'''
int main() {
    GUIAction a{1};
    if (!a.reboot("yudi-desktop") || state || errors!=1) return 1;
    a.simulate=0;
    if (a.reboot("recovery") || !state || target!="recovery") return 2;
    state=0;
    return a.reboot("yudi-probe") || !state || target!="system";
}'''
        compile_fixture(self.tmp / "driver", code)
        sp.run([self.tmp / "driver"], check=True)
        self.assertIn("mode=probe step=checked", self.consume())
