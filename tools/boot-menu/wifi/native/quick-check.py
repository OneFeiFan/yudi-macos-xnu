#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Summarize a single REC native join from sanitized log lines, without device I/O."""
import argparse
import json
import re
import sys
from pathlib import Path


class Join:
    def __init__(self, start):
        self.start = start
        self.associated = self.refused = self.fault = self.left = None
        self.proof = self.guard = False
        self.guest = {}
        self.host = []
        self.lost = self.ambiguous = False
        self.tag = None
        self.panicked = self.previous_bsd = False
        self.valid_at = self.invalid_at = None
        self.samples = {}

    def feed(self, raw):
        # Restrict output to booleans, counts and elapsed times, even for malformed input.
        line = raw.strip()
        if line == "same_selected_open_network=1":
            self.guard = True
        if line == "only_profile=1 same_open_network=1 active_native_pinned=1":
            self.proof = True
        if line.startswith("pre_click_uptime="):
            self.ambiguous |= line != "pre_click_uptime=" + self.start
        host = re.fullmatch(r"xnu0 t=(\d+\.\d+) request=(\d+) reply=(\d+) drops=(\d+)(?: finished)?", line)
        if host:
            self.host.append((float(host[1]), int(host[2]), int(host[3])))
            self.lost |= int(host[4]) != 0
            return
        event = re.match(r"^\[\s*(\d+\.\d+)\]\s+(.*)", line)
        if not event:
            return
        t, msg = float(event[1]), event[2]
        if t < float(self.start):
            return
        if "XNU panic:" in msg or "Kernel panic -" in msg:
            self.panicked = True
        if "YudiWifi: join stage=previous-bsd" in msg:
            self.previous_bsd = True
        if "YudiWifi: join refused" in msg or "APPLE80211_IOC_WCL_ASSOCIATE FAIL:" in msg:
            self.refused = min(t, self.refused or t)
        if "APPLE80211_IOC_WCL_BSS_INFO GOOD:" in msg:
            self.associated = min(t, self.associated or t)
        if "YudiWifi: fault code=5 line=3465 detail=-528335870" in msg:
            self.fault = min(t, self.fault or t)
        if "APPLE80211_IOC_WCL_LEAVE_NETWORK" in msg or "YudiWifi: port retired" in msg:
            self.left = min(t, self.left or t)
        m = re.search(r"darwin console: (Y4_[A-Z0-9_]+|YUDI_DHCP) (.+)", msg)
        if not m:
            return
        value = m[2]
        count = re.fullmatch(r"(request|reply) count=(\d+) drops=(\d+)", value)
        if count:
            self.ambiguous |= self.tag not in (None, m[1])
            self.tag = m[1]
            self.lost |= int(count[3]) != 0
            self.guest[count[1]] = (int(count[2]), t)
        # Older samples have one marker per snapshot. Never combine different snapshots.
        snap = self.samples.setdefault(m[1], set())
        if value in ("en2_ipv4_valid=1", "default_iface=en2", "en2_router=1"):
            snap.add(value)
        if len(snap) == 3 or value == "valid=1 route_en2=1 router=1":
            self.valid_at = max(self.valid_at or t, t)
        if value in ("en2_ipv4_valid=0", "en2_has_ip=0") or value.startswith("valid=0 "):
            self.invalid_at = max(self.invalid_at or t, t)

    def boundary(self):
        if self.lost or set(self.guest) != {"request", "reply"}:
            return "insufficient"
        begin = float(self.start)
        end = min(pair[1] for pair in self.guest.values())
        ordered = sorted(self.host)
        prior = [row for row in ordered if row[0] <= begin]
        later = [row for row in ordered if row[0] >= end]
        if not prior or not later or end <= begin or (self.left and self.left < end):
            return "insufficient"
        if any(x[1] > y[1] or x[2] > y[2] for x, y in zip(ordered, ordered[1:])):
            return "insufficient"
        # Require an idle pre-click interval. Counters start before the click.
        if prior[-1][1:] != (0, 0) or (self.left and later[0][0] >= self.left):
            return "insufficient"
        req, rep = later[0][1:]
        sent, received = self.guest["request"][0], self.guest["reply"][0]
        if not sent:
            return "guest_request_unseen" if not (received or req or rep) else "inconsistent"
        if not req:
            return "between_en2_and_xnu0" if not (rep or received) else "inconsistent"
        if not rep:
            return "virtual_dhcp_reply_unseen" if not received else "inconsistent"
        if not received:
            return "between_xnu0_and_en2"
        return "both_directions_seen"

    def result(self):
        out = {"state": "incomplete"}
        if self.panicked:
            return {"state": "panic"}
        if self.ambiguous or not self.guard:
            return out
        if self.refused and (self.associated is None or self.refused < self.associated):
            out.update(state="join_refused", seconds_from_preclick=round(self.refused-float(self.start), 3))
            if self.previous_bsd:
                out["reason"] = "previous_bsd"
            return out
        if self.associated is None or not self.proof:
            return out
        if self.fault and self.fault >= self.associated:
            out["fault_after_bss_s"] = round(self.fault-self.associated, 3)
        if self.left and self.left >= self.associated:
            out["leave_after_bss_s"] = round(self.left-self.associated, 3)
        if self.valid_at is not None and self.associated <= self.valid_at <= (self.left or float("inf")):
            out["state"] = "route_seen"  # Internet and stability still require verification.
        elif self.invalid_at is not None and self.associated <= self.invalid_at <= (self.left or float("inf")):
            out.update(state="no_usable_ipv4_observed", check=self.boundary())
        if self.left:
            out["disconnected"] = True
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("logs", nargs="*", type=Path, help="one attempt, pre-click log first, or stdin")
    p.add_argument("--live", action="store_true", help="emit immediately on definitive join refusal or panic")
    args = p.parse_args()
    attempt = None
    guard = False
    for path in args.logs or [None]:
        f = path.open(encoding="utf-8-sig") if path else sys.stdin
        try:
            for line in f:
                if attempt is None:
                    hit = re.fullmatch(r"pre_click_uptime=(\d+\.\d+)", line.strip())
                    if hit:
                        attempt = Join(hit[1])
                        attempt.guard = guard
                    else:
                        if line.strip() == "same_selected_open_network=1":
                            guard = True
                        continue
                attempt.feed(line)
                if args.live and attempt.result()["state"] in ("join_refused", "panic"):
                    print(json.dumps(attempt.result()), flush=True)
                    return
        finally:
            if path:
                f.close()
    print(json.dumps(attempt.result() if attempt else {"state": "incomplete"}, sort_keys=True))


if __name__ == "__main__":
    main()
