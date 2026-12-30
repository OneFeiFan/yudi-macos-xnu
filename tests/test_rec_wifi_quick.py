#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1]/"tools/boot-menu/wifi/native/quick-check.py"
spec = importlib.util.spec_from_file_location("quick", SCRIPT)
quick = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quick)
GUARD = "same_selected_open_network=1"
PROOF = "only_profile=1 same_open_network=1 active_native_pinned=1"
OK = "[101.20] APPLE80211_IOC_WCL_BSS_INFO GOOD:0:0x0"
TAG = "fki: darwin console: Y4_CHECK "


class Quick(unittest.TestCase):
    def attempt(self, *extra):
        case = quick.Join("100.00")
        for line in (GUARD, PROOF, OK, *extra):
            case.feed(line)
        return case.result()

    def flow(self, a, b, c, d, *extra):
        return self.attempt(
            "[103.0] "+TAG+"valid=0 route_en2=0 router=0",
            "xnu0 t=97.000 request=0 reply=0 drops=0",
            f"xnu0 t=140.000 request={b} reply={c} drops=0",
            f"[133.1] {TAG}request count={a} drops=0",
            f"[133.2] {TAG}reply count={d} drops=0", *extra)

    def test_boundaries(self):
        for i, name in enumerate(("guest_request_unseen", "between_en2_and_xnu0",
                                  "virtual_dhcp_reply_unseen", "between_xnu0_and_en2",
                                  "both_directions_seen")):
            self.assertEqual(self.flow(*(int(k<i) for k in range(4)))["check"], name)

    def test_uncertain(self):
        for event in ("xnu0 t=99.000 request=1 reply=0 drops=0",
                      "xnu0 t=102.000 request=0 reply=0 drops=1",
                      "[125.0] YudiWifi: port retired rx_step=1"):
            self.assertEqual(self.flow(1, 1, 1, 0, event)["check"], "insufficient")
        self.assertEqual(self.flow(0, 1, 0, 0)["check"], "inconsistent")
        self.assertEqual(self.attempt("pre_click_uptime=200.00")["state"], "incomplete")
        self.assertEqual(self.attempt("[104.0] "+TAG+"valid=0 route_en2=0 router=0")["check"], "insufficient")
        self.assertEqual(self.attempt("[98.0] YudiWifi: join refused")["state"], "incomplete")

    def test_route_is_not_pass(self):
        snapshot = "valid=1 route_en2=1 router=1"
        self.assertEqual(self.attempt("[120.0] "+TAG+snapshot)["state"], "route_seen")
        self.assertEqual(self.attempt("[100.3] "+TAG+snapshot)["state"], "incomplete")
        self.assertEqual(self.attempt("[121.0] "+TAG+"valid=1 route_en2=0 router=1")["state"], "incomplete")
        self.assertEqual(self.attempt("[121.0] "+TAG+"en2_ipv4_valid=1",
                                      "[122.0] "+TAG+"en2_router=1",
                                      "[122.0] fki: darwin console: Y4_OTHER default_iface=en2")["state"],
                         "incomplete")

    def test_timing_and_separation(self):
        out = self.attempt("[113.1] "+TAG+"en2_has_ip=0",
                           "[161.231] YudiWifi: fault code=5 line=3465 detail=-528335870",
                           "[166.232] APPLE80211_IOC_WCL_LEAVE_NETWORK FAIL")
        self.assertEqual(out["fault_after_bss_s"], 60.031)
        self.assertEqual(out["leave_after_bss_s"], 65.032)
        self.assertEqual(out["state"], "no_usable_ipv4_observed")
        self.assertEqual(self.attempt("[108.0] XNU panic:")["state"], "panic")


    def test_incremental_reader(self):
        # Use the exact reader body on a split line without a device or a join.
        watcher = SCRIPT.with_name("join-watch.sh").read_text()
        reader = watcher[watcher.index('pos=$(stat'):]
        fake = r"""
set -eu
log=$1
live(){ :; }
cut(){ echo 100.00; }
sleep(){
    case "$i" in
        1) printf '[99.0] YudiWifi: join refused\n[100.10] private text\n[100.25] YudiWifi: join sta' >>"$log";;
        2) printf 'ge=previous-bsd\n[100.59] YudiWifi: join refused rc=0xe00002d8\n' >>"$log";;
        *) exit 7;;
    esac
}
"""
        with tempfile.NamedTemporaryFile() as log:
            observed = subprocess.check_output(["sh", "-c", fake+reader, "check", log.name],
                                               timeout=4, text=True)
        self.assertEqual(observed.splitlines(), [
            "pre_click_uptime=100.00", "[100.250000] YudiWifi: join stage=previous-bsd",
            "[100.590000] YudiWifi: join refused"])

    def test_live_early_stop(self):
        with subprocess.Popen([sys.executable, "-IB", str(SCRIPT), "--live"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
            try:
                proc.stdin.write(GUARD+"\npre_click_uptime=100.00\n"
                                 "[100.3] YudiWifi: join stage=previous-bsd\n"
                                 "[100.59] YudiWifi: join refused rc=0xe00002d8\n")
                proc.stdin.flush()
                self.assertEqual(proc.wait(timeout=3), 0)  # producer has not closed stdin
                text = proc.stdout.read()
                self.assertIn("join_refused", text)
                self.assertIn("previous_bsd", text)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    unittest.main()
