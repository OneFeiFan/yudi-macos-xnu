# SPDX-License-Identifier: MIT
"""Only synthetic clock samples. The fixture replaces date and all file reads."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


DIR = Path(__file__).resolve().parents[1] / "tools/boot-menu"
SID = "12345678-1234-1234-1234-123456789abc-55-999"
BASE = 1798450000
MOCK = """
date() {
    [ "$#" -eq 1 ] && [ "$1" = '+%s %z' ] || exit 21
    echo '1798450000 +0800'
}
uname() { case "$1/$role" in -s/guest) echo Darwin;; -s/host) echo Linux;; *) exit 22;; esac; }
cat() {
    case "$1" in
        /proc/sys/kernel/random/boot_id) echo 12345678-1234-1234-1234-123456789abc;;
        /proc/uptime) echo '10.00 9.00';;
        /proc/55/stat) echo '55 (sh) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 999';;
        /sys/module/xnu/parameters/disk) echo 'fixture';;
        /data/adb/yudi-macos/.recovery-result)
            echo 'format=YUDI_REC1'
            echo 'session=12345678-1234-1234-1234-123456789abc-55'
            echo 'status=presented'
            echo 'step=monitor';;
        *) exit 23;;
    esac
}
"""


def sample(tag="cold", up=100, utc=BASE, guest=None, ref=None):
    def host(n):
        return f"YUDI_CLOCK1 host {tag} {utc} +0000 {SID} {up}.{n} {up}.{n}"
    g = guest if guest is not None else utc
    rows = [host("10"), f"YUDI_CLOCK1 guest {tag} {g} +0800", host("20")]
    if ref is None:
        return rows
    r = f"YUDI_CLOCK1 reference {tag} {ref} -0500"
    return [r, *rows, r]


class Clock(unittest.TestCase):
    def run_case(self, lines, code):
        p = subprocess.run([sys.executable, "-B", DIR / "clock-check.py"],
                           text=True, input="\n".join(lines), capture_output=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertNotIn(SID, p.stdout)
        return json.loads(p.stdout)

    def collect(self, role, mock=MOCK, code=0):
        p = subprocess.run(["/bin/sh", "-s", "--", role, "live"],
                           input=mock + (DIR / "clock-sample.sh").read_text(),
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, code, p.stderr)
        return p.stdout.strip()

    def test_real_sampler_against_fake_endpoint(self):
        h, g, r = [self.collect(role) for role in ("host", "guest", "reference")]
        self.assertEqual(h, f"YUDI_CLOCK1 host live {BASE} +0800 {SID} 10.00 10.00")
        self.run_case([r, h, g, h, r], 0)
        for src, dest in (("presented", "returned"), ("9abc-55", "9abf-55")):
            self.assertFalse(self.collect("host", MOCK.replace(src, dest), 2))

    def test_time_zones_and_eight_hour_gap(self):
        s = 8 * 3600
        obj = self.run_case(sample(ref=BASE) +
                            sample("wake", 100+s, BASE+s, ref=BASE+s), 0)
        self.assertEqual(obj["status"], "consistent")

    def test_shared_wrong_clock_needs_reference(self):
        self.assertEqual(self.run_case(sample(utc=0), 3)["status"], "relative-only")
        obj = self.run_case(sample(utc=0, ref=BASE), 1)["samples"][0]
        self.assertEqual(obj["issues"], ["host-reference-skew", "guest-reference-skew"])

    def test_stalled_guest_with_advancing_host(self):
        obj = self.run_case(sample() + sample("resume", 10900, BASE+10800, BASE), 1)
        self.assertEqual(obj["samples"][1]["issues"], ["guest-host-skew"])

    def test_host_jump_with_guest_following(self):
        obj = self.run_case(sample() + sample("connected", 160, BASE+7200), 1)
        self.assertEqual(obj["samples"][1]["issues"], ["host-utc-step"])

    def test_backdated_files_risk(self):
        obj = self.run_case(sample() + sample("save", 160, BASE+60, BASE-10), 1)
        self.assertIn("guest-time-backwards", obj["samples"][1]["issues"])

    def test_reject_unusable_brackets(self):
        a, g, b = sample()
        for lines in ([], [a, g], [a, b, g], sample()+sample(),
                      [a, g.replace("cold", "wake"), b],
                      [a, g, b.replace(SID, SID+"1")],
                      [a, g, b.replace("100.20", "106.20")],
                      [a, g, b.replace(str(BASE), str(BASE+120))],
                      [a, g.replace("+0800", "CST"), b],
                      sample()+sample("next", 91),
                      sample()+[s.replace(SID, SID+"2") for s in sample("next", 110)]):
            with self.subTest(lines=lines):
                self.assertEqual(self.run_case(lines, 2)["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
