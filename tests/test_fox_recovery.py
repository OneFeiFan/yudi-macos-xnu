"""An isolated recovery boots the bound shell flow. No real device or driver calls."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import unittest

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / "tools/boot-menu"


class Recovery(unittest.TestCase):
    def setUp(self):
        template = runpy.run_path(str(Path(__file__).with_name("test_fox_boot.py")))["FoxBoot"]

        class RecoveryOS(template):
            def desktop_fixture(self, script):
                script = super().desktop_fixture(script)
                return (script.replace('/tmp/yudi-recovery-live', str(self.tmp / 'live'))
                        .replace('test "$tag" = "zero-diag-fox-$boot"',
                                 'test "$recovery" = 1 && test "$YUDI_RECOVERY_SOCKET" = "$TEST/live/display.sock" || exit 77'))

        self.f = f = RecoveryOS()
        f.setUp()
        self.addCleanup(f.doCleanups)
        t = f.tmp
        (t / "tracing/instances").mkdir(parents=True)
        (t / "firmware_class/parameters").mkdir(parents=True)
        (t / "firmware_class/parameters/path").write_text("/lib/firmware\n")
        (f.mod / "yudi-frames.sh").write_bytes((f.mod / "frames.sh").read_bytes())
        (f.mod / "yudi-launch.sh").write_bytes((f.mod / "launch.sh").read_bytes())
        self.power = t / "sim-battery"
        self.power.mkdir()
        storage = (MENU / "storage/preflight.sh").read_text().replace(
            "/sys/class/power_supply/battery", str(self.power))
        (f.mod / "yudi-storage.sh").write_text(storage)
        # All filesystem and executable substitutions are test-only. No
        # switches in the installed script can change device or runtime paths.
        script = (MENU / "yudi-recovery.sh").read_text()
        for key, value in (
            ('"$(id -u)" = 0', "1 = 1"), ("0:0:700", f"{os.getuid()}:{os.getgid()}:700"),
            ("/data/adb/yudi-macos", f.r), ("/tmp/yudi-recovery-live", t / "live"),
            ("bin=/system/bin", f"bin={f.mod}"), ("/sys/module/", str(t)+"/"),
            ("/sys/kernel/tracing", t / "tracing"), ("/proc/", str(f.proc)+"/"),
            ("/dev/kgsl-3d0", "/dev/null"), ("/dev/dma_heap/system", "/dev/null"),
            ("/dev/input/event*", "/dev/null"), ("/dev/dri/card*", "/dev/null"),
            ("/dev/kmsg", "/dev/null"), ('kill -TERM "$pid"', 'echo "terminated $pid"'),
            ("rmmod ", "false "), ("mount -t", "false -t"), ("umount ", "false ")):
            script = script.replace(key, str(value))
        script = script.replace('0:0:600:1', f'{os.getuid()}:{os.getgid()}:600:1')
        self.record = f.r / '.recovery-result'
        self.control = f.mod / "yudi-recovery.sh"
        self.control.write_text(script)
        self.tool(t / "getprop", '''case "$1" in
ro.product.device) echo yudi;;
ro.boot.slot_suffix) echo _a;;
init.svc.recovery) echo "${SVC:-running}";;
twrp.user.0.decrypt) echo "${UNLOCK:-1}";;
*) exit 32;;
esac''')
        for tool in ("dumpsys", "pm", "am", "service", "insmod", "rmmod", "mount", "umount"):
            self.tool(t / tool, 'echo "unsafe fixture action" >> "$TEST/unsafe"; exit 74')
        self.tool(t / "sleep", "exec /bin/sleep 0.04")
        self.tool(f.mod / "yudi-native-display", r'''import os, socket, sys, time, signal
from pathlib import Path
with socket.socket(socket.AF_UNIX) as s:
    if os.getenv("NATIVE") == "blocked":
        sys.exit(17)
    s.bind(sys.argv[1])
    s.listen(1)
    print("YUDI_NATIVE_READY",flush=True)
    end = time.monotonic()+8
    root=Path(os.environ["TEST"])
    while time.monotonic()<end:
        if (root/"started").exists():
            if os.getenv("NATIVE") == "lost":
                sys.exit(19)
            print("YUDI_NATIVE_FLIP serial=1 slot=0 done_ns=99 fenced=1",flush=True)
            if os.getenv("NATIVE") != "clear-only":
                print("YUDI_NATIVE_FLIP serial=2 slot=1 done_ns=111 fenced=0",flush=True)
            break
        time.sleep(.01)
    while time.monotonic()<end:
        if any(root.glob("work.img.yudi/visible-ab/*.shared.log")):
            time.sleep(.25)
            print("YUDI_NATIVE_STOP_REQUEST",flush=True)
            break
        time.sleep(.01)
    time.sleep(.8)
''', "#!/usr/bin/env python3")
        self.tool(f.mod / "yudi-stop.sh", r'''set -eu
test "$2" = "$TEST/work.img"
test -f "$TEST/live/native.pid"
test -S "$TEST/live/display.sock"
if [ "${NATIVE:-}" = "lost" ]; then test -f "$TEST/live/stop"; fi
test "$(cat "$TEST/xnu/parameters/disk")" = "$2"
echo stop >> "$TEST/stops"
rm "$TEST/xnu/parameters/disk" "$TEST/proc/702/stat"
rmdir "$TEST/xnu/parameters" "$TEST/xnu"
''')
        self.addCleanup(lambda: self.assertFalse((t / "unsafe").exists()))

    @staticmethod
    def tool(path, code, head="#!/bin/sh"):
        path.write_text(head+"\n"+code+"\n")
        path.chmod(0o755)

    def call(self, mode, ok=True, **env):
        result = sp.run(["sh", self.control, mode], timeout=15, capture_output=True, text=True,
                        env=dict(self.f.env, **env))
        text = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, text)
        self.assertFalse((self.f.tmp / "live").exists(), text)
        return text

    def assert_record(self, step, status, reason):
        import re
        sha = (self.f.r / "active.conf").read_text().split("launcher_sha256=")[1].strip()
        self.assertFalse(self.record.is_symlink())
        self.assertEqual(self.record.stat().st_mode & 0o7777, 0o600)
        self.assertEqual(self.record.stat().st_nlink, 1)
        self.assertLessEqual(self.record.stat().st_size, 320)
        self.assertRegex(self.record.read_text(),
                         rf"\Aformat=YUDI_REC1\nlauncher_sha256={re.escape(sha)}\n"
                         rf"session={re.escape(self.f.boot)}-[1-9][0-9]{{0,8}}\n"
                         rf"step={step}\nstatus={status}\nreason={reason}\n\Z")
        self.assertEqual(list(self.f.r.glob(".recovery-result.*")), [])

    def test_untrusted_result_never_redirects_write(self):
        target = self.f.tmp / "untouched"
        target.write_text("private")
        target.chmod(0o600)
        for kind in ("symbolic", "hard", "fifo"):
            with self.subTest(kind=kind):
                if kind == "symbolic":
                    self.record.symlink_to(target)
                elif kind == "hard":
                    os.link(target, self.record)
                else:
                    os.mkfifo(self.record)
                inode = self.record.lstat().st_ino
                output = self.call("run", False, NATIVE="blocked")
                self.assertIn("YUDI_RECOVERY_RESULT_UNAVAILABLE", output)
                self.assertIn("native-exited", output)
                self.assertEqual(self.record.lstat().st_ino, inode)
                self.assertEqual(target.read_text(), "private")
                self.record.unlink()

    def test_abort_before_first_frame(self):
        self.control.write_text(self.control.read_text().replace(
            'step=native\npublish running none', 'step=native\npublish running none\nkill -TERM $$'))
        self.assertIn("interrupted", self.call("run", False))
        self.assert_record("native", "failed", "interrupted")
        saved = self.record.read_bytes()
        self.call("check")
        self.assertEqual(self.record.read_bytes(), saved)

    def test_bad_cleanup_is_not_a_clean_return(self):
        self.control.write_text(self.control.read_text().replace(
            'rmdir "$work" || rc=1', 'rmdir "$work"; rc=1'))
        self.assertIn("YUDI_RECOVERY_RETURN status=1", self.call("run", False))
        self.assert_record("cleanup", "failed", "cleanup")

    def test_check_is_readonly_and_requires_recovery(self):
        t = self.f.tmp
        initial = set(t.rglob("*"))
        self.assertIn("YUDI_RECOVERY_CHECKED", self.call("check"))
        self.assertEqual(initial, set(t.rglob("*")))
        self.assertIn("recovery-or-decryption", self.call("run", False, UNLOCK="0"))
        self.assertIn("recovery-or-decryption", self.call("run", False, SVC="stopped"))
        self.f.flag.touch()
        self.assertIn("pending-operation", self.call("check", False))
        self.assertFalse((t / "started").exists())

    def test_critical_battery_blocks_before_handoff(self):
        (self.power / "status").write_text("Discharging\n")
        (self.power / "capacity").write_text("4\n")
        self.assertIn("reason=battery", self.call("check", False))
        self.assertFalse(self.record.exists())
        self.assertIn("reason=battery", self.call("run", False))
        self.assert_record("selection", "failed", "battery")
        self.assertFalse((self.f.tmp / "started").exists())
        (self.power / "status").write_text("Charging\n")
        self.assertIn("YUDI_RECOVERY_CHECKED", self.call("check"))
        self.assert_record("selection", "failed", "battery")

    def test_no_start_without_native_socket(self):
        self.assertIn("native-exited", self.call("run", False, NATIVE="blocked"))
        self.assert_record("native", "failed", "native-exited")
        self.assertFalse((self.f.tmp / "started").exists())
        self.assertFalse((self.f.tmp / "stops").exists())

    def test_recovery_to_shared_and_return(self):
        result = self.call("run")
        self.assertIn("YUDI_RECOVERY_PRESENTED", result)
        self.assertIn("boottime_ns=110 done_ns=111", result)
        self.assertIn("YUDI_RECOVERY_RETURN status=0", result)
        self.assert_record("return", "returned", "none")
        t = self.f.tmp
        self.assertEqual((t / "stops").read_text().splitlines(), ["stop"])
        self.assertEqual((t / "firmware_class/parameters/path").read_text(), "/lib/firmware\n")
        tag, mode = (t / "started").read_text().split()
        self.assertTrue(tag.startswith("zero-diag-recovery-"))
        self.assertEqual(mode,"observe")
        logs = t / "work.img.yudi/visible-ab"
        self.assertIn("event=native_consumer_ready", (logs / f"{tag}.launcher.status").read_text())
        self.assertIn("YUDI_SHARED_FRAME", (logs / f"{tag}.shared.log").read_text())

    def test_recovery_does_not_replace_the_shared_kernel(self):
        import struct
        check = runpy.run_path(str(MENU / "check-ramdisk.py"))["check_image"]
        image = self.f.tmp / "recovery.img"
        header = bytearray(8192)
        struct.pack_into("<8sIIII16xI", header, 0, b"ANDROID!", 0, 1400, 0, 1584, 4)
        header[4096:4100] = bytes.fromhex("02214c18")
        header[-64:-60] = b"AVBf"
        image.write_bytes(header)
        check(image)
        for pos, val in ((8, 4), (12, 8000), (40, 3), (4096, 0), (8128, 0)):
            invalid = header.copy()
            struct.pack_into("<I", invalid, pos, val)
            image.write_bytes(invalid)
            with self.assertRaises(ValueError):
                check(image)

    def test_unpacked_ramdisk_checks_payload_not_build_directory(self):
        import hashlib
        check = runpy.run_path(str(MENU / "check-ramdisk.py"))
        root = self.f.tmp / "recovery"
        kit = self.f.tmp / "kit"
        kit.mkdir()
        bin_dir = root / "system/bin"
        bin_dir.mkdir(parents=True)
        self.tool(bin_dir / "toybox", "exit 1")
        for command in check["COMMANDS"]:
            (bin_dir / command).symlink_to("toybox")
        sums = []
        for name in check["OVERLAY"]:
            path = bin_dir / name
            self.tool(path, "echo " + name)
            sums.append(hashlib.sha256(path.read_bytes()).hexdigest()+"  "+check["PREFIX"]+name)
        (kit / "SHA256SUMS").write_text("\n".join(sums)+"\n")
        self.tool(bin_dir / "recovery", "yudiHost /system/bin/yudi-recovery.sh tw_yudi_automated")
        (root / "system/lib64").mkdir()
        (root / "system/lib64/libminuitwrp.so").write_text("yudi_display_handoff yudi_touch_ready drmDropMaster")
        (root / "init.recovery.service.rc").write_text("service recovery /system/bin/recovery")
        (root / "twres/pages").mkdir(parents=True)
        (root / "twres/pages/reboot.xml").write_text(
            '<pages><page name="reboot"><listbox><listitem><action function="overlay"/><action function="page">yudi_native</action>'
            '</listitem></listbox></page><page name="yudi_native"><slider><action function="yudiHost">'
            'start</action></slider></page></pages>')
        (root / "twres/languages").mkdir()
        for lang in ("zh_CN", "en"):
            (root / f"twres/languages/{lang}.xml").write_text("".join(
                f'<string name="yudi_{key}">test</string>' for key in ("native", "rescue", "swipe", "blocked", "failed")))
        verify = check["check"]
        self.assertEqual(verify(kit, root), [])
        manifest = kit / "SHA256SUMS"
        saved = manifest.read_text()
        manifest.write_text(saved + "0" * 64 + "  idle-mtp.patch\n")
        self.assertEqual(verify(kit, root), ["missing idle MTP handoff in recovery"])
        with (bin_dir / "recovery").open("a") as f:
            f.write("YUDI_RECOVERY_MTP= restore-failed paused unchanged /sys/class/power_supply/usb/present")
        self.assertEqual(verify(kit, root), ["missing idle MTP handoff in recovery"])
        with (bin_dir / "recovery").open("a") as f:
            f.write("/sys/class/power_supply/usb/online /sys/class/typec/port0-partner "
                    "/sys/class/usb_role/a600000.ssusb-role-switch/role")
        self.assertEqual(verify(kit, root), [])
        manifest.write_text(saved)
        menu = root / "twres/pages/reboot.xml"
        correct = menu.read_text()
        menu.write_text(correct.replace('<action function="overlay"/>', ''))
        self.assertEqual(verify(kit, root), ["independent boot confirmation obscured by reboot overlay"])
        menu.write_text(correct)
        for applet in ("mktemp", "mv", "dd"):
            (bin_dir / applet).unlink()
            self.assertEqual(verify(kit, root), ["missing or unexpected link: system/bin/" + applet])
            (bin_dir / applet).symlink_to("toybox")
        (bin_dir / "sh").unlink()
        (bin_dir / "yudi-native-display").write_bytes(b"")
        (bin_dir / "yudi-stop.sh").write_text("stale")
        (root / "twres/languages/zh_CN.xml").write_text("stock")
        self.assertEqual(len(verify(kit, root)), 4)

    def test_return_after_consumer_loss_requires_operator_stop(self):
        import time
        t = self.f.tmp
        with sp.Popen(["sh", self.control, "run"], stdout=sp.PIPE, stderr=sp.STDOUT,
                      text=True, env=dict(self.f.env, NATIVE="lost")) as proc:
            try:
                started = time.monotonic()
                # Wait for the actual controller notice, independent of how
                # long the release checks and launcher take.
                import selectors
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    report = b""
                    while b"YUDI_RECOVERY_LOST_DISPLAY " not in report:
                        self.assertTrue(selector.select(max(0, 10-(time.monotonic()-started))), report)
                        chunk = os.read(proc.stdout.fileno(), 4096)
                        self.assertTrue(chunk, report)
                        report += chunk
                self.assertTrue((t / "xnu/parameters/disk").is_file())
                self.assertFalse((t / "stops").exists())
                self.assert_record("monitor", "failed", "display-lost")
                (t / "live/stop").touch()
                out, _ = proc.communicate(timeout=6)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("incomplete-session", out)
                self.assert_record("monitor", "failed", "display-lost")
                self.assertNotIn("YUDI_RECOVERY_PRESENTED", report.decode()+out)
                self.assertFalse((t / "live").exists())
                self.assertEqual((t / "stops").read_text().splitlines(), ["stop"])
            finally:
                if proc.poll() is None:
                    if (t / "live").is_dir():
                        (t / "live/stop").touch()
                    proc.kill()

    def test_clear_before_shared_frame_is_not_a_desktop(self):
        result = self.call("run", False, NATIVE="clear-only")
        self.assertNotIn("YUDI_RECOVERY_PRESENTED", result)
        self.assertIn("incomplete-session", result)
        self.assert_record("monitor", "failed", "incomplete-session")
        logs = self.f.tmp / "work.img.yudi/visible-ab"
        self.assertIn("boottime_ns=110", next(logs.glob("*.shared.log")).read_text())
        self.assertEqual((self.f.tmp / "stops").read_text().splitlines(), ["stop"])

    def test_bad_frame_keeps_exit_path(self):
        result = self.call("run", False, FAULT="mismatch")
        self.assertNotIn("YUDI_RECOVERY_PRESENTED", result)
        self.assertIn("incomplete-session", result)
        self.assertEqual((self.f.tmp / "stops").read_text().splitlines(), ["stop"])
