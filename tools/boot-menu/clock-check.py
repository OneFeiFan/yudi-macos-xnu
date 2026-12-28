#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compare ordered, offline YUDI_CLOCK1 samples. No network or clock calls."""
import argparse
from dataclasses import dataclass
import json
import re
import sys

# A skew is reported only when the entire uncertainty interval exceeds 2 s.
TOLERANCE_MS = 2000
WINDOW_MS = 5000
SESSION = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-[1-9][0-9]{0,9}-[0-9]{1,20}"


@dataclass(frozen=True)
class Sample:
    role: str
    tag: str
    epoch: int
    zone: str
    session: str = ""
    lo: int = 0
    hi: int = 0


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def uptime_ms(s):
    require(re.fullmatch(r"[0-9]{1,12}\.[0-9]{2}", s), "uptime")
    return int(s.replace(".", "")) * 10


def parse(line):
    parts = line.split()
    require(len(parts) in (5, 8) and parts[0] == "YUDI_CLOCK1", "record")
    _, role, tag, epoch, zone, *extra = parts
    require(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", tag), "tag")
    require(re.fullmatch(r"[0-9]{1,12}", epoch), "epoch")
    require(re.fullmatch(r"[+-](?:0[0-9]|1[0-4])[0-5][0-9]", zone), "utc-offset")
    if role == "host":
        require(len(extra) == 3 and re.fullmatch(SESSION, extra[0]), "session")
        lo, hi = map(uptime_ms, extra[1:])
        # /proc/uptime truncates to centiseconds.
        require(0 <= hi - lo <= 500, "host-read-delay")
        return Sample(role, tag, int(epoch), zone, extra[0], lo, hi + 10)
    require(not extra and role in ("reference", "guest"), "role")
    return Sample(role, tag, int(epoch), zone)


def outside(bounds):
    return bounds[0] > TOLERANCE_MS or bounds[1] < -TOLERANCE_MS


def skew(point, first, last):
    # The point was sampled somewhere inside the surrounding UTC reads.
    return [(point.epoch - last.epoch - 1) * 1000,
            (point.epoch - first.epoch + 1) * 1000]


def progress(first, last):
    # Elapsed UTC minus elapsed Linux BOOTTIME. Each date truncates to seconds.
    delta = (last.epoch - first.epoch) * 1000
    return [delta - (last.hi - first.lo) - 1000,
            delta - (last.lo - first.hi) + 1000]


def check(lines):
    results, seen = [], set()
    last_host = last_guest = None
    rows = iter(parse(line) for line in lines if line.strip())
    for first in rows:
        ref = first.role == "reference"
        ordered = [first]
        expected = ["host", "guest", "host"]
        if ref:
            expected = ["reference"] + expected + ["reference"]
        for _ in expected[1:]:
            item = next(rows, None)
            require(item is not None, "incomplete")
            ordered.append(item)
        require([p.role for p in ordered] == expected, "order")
        require(all(p.tag == first.tag for p in ordered) and first.tag not in seen, "tag-order")
        seen.add(first.tag)
        a, g, b = ordered[1:-1] if ref else ordered
        require(a.session == b.session, "changed-session")
        require(a.hi - 10 <= b.lo and b.hi - a.lo <= WINDOW_MS, "window")
        require(b.epoch >= a.epoch and not outside(progress(a, b)), "unstable-host")
        issues = []
        row = dict(tag=g.tag, host_zone=a.zone, guest_zone=g.zone,
                   guest_minus_host_ms=skew(g, a, b), independent_reference=ref)
        if outside(row["guest_minus_host_ms"]):
            issues.append("guest-host-skew")
        if ref:
            end = ordered[-1]
            span = (end.epoch - first.epoch) * 1000
            require(0 <= span <= WINDOW_MS and span + 1000 >= b.lo - a.hi, "reference-window")
            for name, sample in (("host", a), ("guest", g)):
                bounds = skew(sample, first, end)
                row[name + "_minus_reference_ms"] = bounds
                if outside(bounds):
                    issues.append(name + "-reference-skew")
        if last_host:
            require(a.session == last_host.session, "changed-session")
            require(a.lo >= last_host.hi - 10, "backwards-uptime")
            row["host_progress_error_ms"] = progress(last_host, a)
            if outside(row["host_progress_error_ms"]):
                issues.append("host-utc-step")
            if a.epoch < last_host.epoch:
                issues.append("host-time-backwards")
            if g.epoch < last_guest.epoch:
                issues.append("guest-time-backwards")
        row["issues"] = issues
        results.append(row)
        last_host, last_guest = b, g
    require(results, "empty")
    status = "consistent" if all(r["independent_reference"] for r in results) else "relative-only"
    if any(r["issues"] for r in results):
        status = "attention"
    return dict(status=status, samples=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", nargs="?", type=argparse.FileType("r"), default=sys.stdin)
    args = parser.parse_args()
    try:
        result = check(args.records)
    except (ValueError, OSError) as error:
        print(json.dumps(dict(status="incomplete", reason=str(error))))
        return 2
    print(json.dumps(result, sort_keys=True))
    return {"consistent": 0, "attention": 1, "relative-only": 3}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
