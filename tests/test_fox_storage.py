#!/usr/bin/env python3
"""Offline FILE-1 replay. No sysfs, firmware, guest images or kernel access."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = (ROOT / "tools/boot-menu/storage/preflight.sh").read_text()
PROBE = (ROOT / "tools/device-launch/boot-probe.sh").read_text()
# Exercise production EXIT handling and only the pre-firmware preparation.
STAGE = ("set -eu\nhere=$1\ndisk=$2\ns=$disk.yudi\nr=$s/visible-ab\n"
         + PROBE[PROBE.index("phase=preconditions"):PROBE.index("printf 'BOOT_START")]
         + PROBE[PROBE.index("phase=prepare-input"):PROBE.index("printf '%s' \"$here/firmware\"")])
assert not any(s in STAGE for s in ("insmod", "/sys/", "/proc/", "/data/"))

STAT = r"""
case "$*" in
    "-f -c %a %S "*) printf '%s\n' "$FS" ;;
    "-c %s %b "*) printf '%s\n' "$BACKING" ;;
    "-c %u:%g:%a "*) echo 0:0:700 ;;
    *) exec /usr/bin/stat "$@" ;;
esac
"""
DD = r"""
src= dest= flush=
for a do
    case "$a" in
        if=*) src=${a#if=} ;;
        of=*) dest=${a#of=} ;;
        conv=fsync) flush=1 ;;
    esac
done
test "$flush" = 1
case "$src:$dest" in
    /dev/zero:"$STATE"/.keystore-*) kind=key; src="$LAB/empty" ;;
    "$LAB"/release/guest/yudi-payload.img:"$STATE"/.payload-*) kind=payload ;;
    *) echo 'unexpected write' >&2; exit 98 ;;
esac
case "$FAULT" in
    any-write) exit 95 ;;
    "$kind"-short|"$kind"-space|"$kind"-signal)
        head -c 41 "$src" > "$dest"
        case "$FAULT" in
            *-short) exit 0 ;;
            *-signal) kill -TERM "$PPID"; exit 0 ;;
            *-space) echo 'No space left on device' >&2; exit 1 ;;
        esac ;;
    key-race) test "$kind" != key || printf 'independent-key' > "$STATE/keystore.bin" ;;
esac
exec /usr/bin/dd if="$src" of="$dest" bs=1048576 conv=fsync status=none
"""


class Storage(unittest.TestCase):
    def setUp(self):
        # Keep even the temporary test files inside the ignored project output.
        base = ROOT / "out/rec-storage-1228"
        base.mkdir(exist_ok=True, parents=True)
        lab = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(lab.cleanup)
        self.lab = Path(lab.name)
        self.disk = self.lab / "work"
        self.disk.write_bytes(b"no disk access")
        self.state = self.lab / "work.yudi"
        self.release = self.lab / "release"
        self.image = self.release / "guest/yudi-payload.img"
        self.image.parent.mkdir(parents=True)
        self.image.write_bytes(b"x" * 1025)
        self.payload = self.state / self.image.name
        self.key = self.state / "keystore.bin"
        (self.lab / "empty").write_bytes(bytes(1048576))
        self.power = self.lab / "power"
        self.power.mkdir()
        self.battery("Discharging", "20")
        self.script = PREFLIGHT.replace("/sys/class/power_supply/battery", '"$LAB/power"')
        self.assertNotIn("/sys/", self.script)
        self.stub("stat", STAT)
        self.stub("dd", DD)
        self.stub("fsync", 'test "$1" = "$STATE"\ntest "$FAULT" != sync\n')

    def stub(self, name, code):
        f = self.lab / name
        f.write_text("#!/bin/sh\nset -eu\n" + code)
        f.chmod(0o700)

    def battery(self, status, capacity):
        (self.power / "status").write_text(status + "\n")
        (self.power / "capacity").write_text(capacity + "\n")

    def launch(self, script, expected, **options):
        env = dict(PATH=f"{self.lab}:/usr/bin:/bin", LAB=str(self.lab), STATE=str(self.state),
                   FS="8000 4096", BACKING="1048576 2048", FAULT="")
        env.update(options)
        result = subprocess.run(["/bin/sh", "-s", "--", str(self.release), str(self.disk)],
                                cwd=self.lab, text=True, capture_output=True, timeout=8,
                                input=script, env=env)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertEqual(self.disk.read_bytes(), b"no disk access")
        return result.stdout.strip()

    def check(self, code=0, **opts):
        lines = self.launch(self.script, code, **opts).splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("YUDI_STORAGE1 "))
        return dict(x.split("=", 1) for x in lines[0].split()[1:])

    def stage(self, fault="", code=0):
        result = self.launch(STAGE, code, FAULT=fault)
        self.assertIn(f"BOOT_EXIT phase=prepare-input exit_code={code}", result)
        for prefix in (".keystore-", ".payload-"):
            self.assertFalse([p for p in self.state.glob(prefix + "*")
                              if not p.name.startswith(".payload-previous-")])

    def test_exact_need_sparse_and_unknown(self):
        result = self.check(2, FS="1025 1024")
        self.assertEqual(result["required_kib"], "1026")
        self.assertEqual(result["reason"], "insufficient-space")
        self.assertEqual(self.check(FS="1026 1024")["status"], "warn")
        result = self.check(FS="8388608 4096", BACKING="53687091200 16384")
        self.assertEqual(result["available_kib"], "33554432")
        self.assertEqual(result["sparse_estimate_kib"], "52420608")
        self.assertEqual(result["reason"], "limited-headroom")
        for bad in ("", "None", "-1 4096", "5000 0", "4611686018427387904 4096"):
            self.assertEqual(self.check(FS=bad)["reason"], "storage-unavailable")
        self.assertFalse(self.state.exists())

    def test_actual_discharge_only(self):
        for status, pct, rc, reason in (
            ("Discharging", "0", 3, "critical-battery"),
            ("Discharging", "5", 3, "critical-battery"),
            ("Discharging", "6", 0, "low-battery"),
            ("Discharging", "15", 0, "low-battery"),
            ("Discharging", "16", 0, "none"),
            ("Charging", "1", 0, "none"),
            ("Not charging", "2", 0, "none"),
            ("Discharging", "-1", 0, "power-unavailable"),
            ("Unknown", "0", 0, "power-unavailable"),
        ):
            self.battery(status, pct)
            self.assertEqual(self.check(rc)["reason"], reason)
        self.battery("Discharging", "4")
        self.stub("cat", r"""if [ "$1" = "$LAB/power/status" ] && [ -f "$LAB/status2" ]; then
    echo Charging
else
    : > "$LAB/status2"
    exec /bin/cat "$@"
fi
""")
        self.assertEqual(self.check()["reason"], "power-unavailable")
        (self.power / "capacity").unlink()
        self.assertEqual(self.check()["battery_pct"], "unknown")

    def test_preflight_reuse_never_rewrites(self):
        self.stage()
        self.assertEqual(self.key.read_bytes(), bytes(1048576))
        self.key.write_bytes(b"a" * 1048576)
        before = [(f.stat().st_ino, f.stat().st_mtime_ns) for f in (self.key, self.payload)]
        result = self.check(FS="0 4096")
        self.assertEqual((result["reuse"], result["required_kib"], result["status"]),
                         ("1", "0", "warn"))
        self.stage("any-write")
        self.assertEqual(before, [(f.stat().st_ino, f.stat().st_mtime_ns)
                                  for f in (self.key, self.payload)])
        self.assertEqual(self.key.read_bytes(), b"a" * 1048576)
        self.image.write_bytes(b"z" * 2049)
        self.assertEqual(self.check(2, FS="2 1024")["required_kib"], "3")

    def test_short_write_no_space_signal_retry(self):
        for target in ("payload", "key"):
            for failure in ("short", "space", "signal"):
                self.stage(f"{target}-{failure}", 1)
                self.assertFalse(self.key.exists())
                self.assertEqual(self.payload.exists(), target == "key")
        self.stage()
        self.assertEqual(self.key.read_bytes(), bytes(1048576))
        self.assertEqual(self.payload.read_bytes(), self.image.read_bytes())

    def test_keep_changed_transfer_on_interruption(self):
        self.stage()
        old = self.payload.read_bytes()
        old_ino = self.payload.stat().st_ino
        saved = self.state / (".payload-previous-" + hashlib.sha256(old).hexdigest())
        self.image.write_bytes(b"y" * 2049)
        self.stage("payload-space", 1)
        self.assertEqual(self.payload.read_bytes(), old)
        self.assertFalse(saved.exists())
        self.stage("sync", 1)
        self.assertEqual(self.payload.stat().st_ino, old_ino)
        self.assertEqual(saved.stat().st_ino, old_ino)
        self.stage()
        self.assertEqual(saved.read_bytes(), old)
        self.assertEqual(self.payload.read_bytes(), self.image.read_bytes())

    def test_never_overwrite_unique_file(self):
        self.stage("key-race", 1)
        self.assertEqual(self.check(4)["field"], "keystore")
        self.stage(code=1)
        self.assertEqual(self.key.read_bytes(), b"independent-key")
        self.key.unlink()
        self.key.symlink_to(self.lab / "missing")
        self.assertEqual(self.check(4)["field"], "keystore")
        self.stage(code=1)
        self.assertTrue(self.key.is_symlink())
        self.key.unlink()
        self.stage()
        os.link(self.key, self.state / "input")
        self.assertEqual(self.check(4)["field"], "keystore")
        self.stage(code=1)
        self.assertEqual(self.key.stat().st_size, 1048576)

    def test_no_clobber_conflicting_archive(self):
        self.stage()
        old = self.payload.read_bytes()
        saved = self.state / (".payload-previous-" + hashlib.sha256(old).hexdigest())
        saved.write_bytes(b"independent")
        self.image.write_bytes(b"new")
        self.stage(code=1)
        self.assertEqual(self.payload.read_bytes(), old)
        self.assertEqual(saved.read_bytes(), b"independent")


if __name__ == "__main__":
    unittest.main()
