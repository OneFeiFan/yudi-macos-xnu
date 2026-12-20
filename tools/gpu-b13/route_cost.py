#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Attribute host request costs and KGSL residency without treating either as FPS.

Examples from a directory of paired normal runs:
  python3 route_cost.py preview-host.log --kgsl preview-kgsl.txt --pid 30409 --ctx 32
  python3 route_cost.py evidence.tgz --row segment-240/row.json

Counter deltas use complete samples strictly inside a window. No extrapolation,
no assumption of non-overlap. KGSL coverage is one lifetime on the trace clock.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import json
from pathlib import Path
import re
import tarfile


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


@contextmanager
def host_lines(path):
    if path.name.endswith((".tgz", ".tar.gz")):
        with tarfile.open(path, "r|gz") as ar:
            for member in ar:
                if member.isfile() and re.fullmatch(r"(?:\./)?yudi-combo-ring-[^/]+/host\.log", member.name):
                    yield ar.extractfile(member)
                    return
        raise ValueError("no combo host.log in archive")
    with path.open("rb") as f:
        yield f


def counters(lines, start=0, end=float("inf"), pid=None):
    rows = defaultdict(list)
    seen = Counter()
    malformed = 0
    query = re.compile(rb"m2v_query pid=(\d+) mono_us=(\d+) op=(\w+) requests=(\d+) local=(\d+) wait_us=(\d+)")
    for line in lines:
        if b"m2v_query " not in line:
            continue
        match = query.fullmatch(line.strip())
        if not match:
            malformed += 1
            continue
        owner, us, name, n, local, wait = match.groups()
        owner, us = int(owner), int(us)
        if not start <= us / 1e6 < end or (pid is not None and owner != pid):
            continue
        seen[owner] += 1
        rows[owner, name.decode()].append((us, int(n), int(local), int(wait)))
    require(seen, "no matching query samples")
    costs = []
    for (owner, op), samples in rows.items():
        if any(any(a > b for a, b in zip(before, after)) for before, after in zip(samples, samples[1:])):
            raise ValueError(f"counter reset or overlapping lifetimes {owner=} {op=}")
        previous = samples[0] if start or end != float("inf") else (None, 0, 0, 0)
        last = samples[-1]
        if previous[0] is not None and last[0] == previous[0]:
            continue
        costs.append(dict(pid=owner, op=op, snapshots=len(samples), baseline_us=previous[0],
                          last_us=last[0], requests=last[1]-previous[1],
                          local=last[2]-previous[2], request_ms=(last[3]-previous[3])/1000))
    require(costs, "no complete counter intervals")
    return dict(baseline="in-window" if start or end != float("inf") else "process start",
                dropped_query_lines=malformed,
                counters=sorted(costs, key=lambda c: (-c["request_ms"], c["pid"], c["op"])))


def coverage(lines, pid, ctx):
    """Use ftrace timestamps only, never subtract unrelated clock domains."""
    pat = re.compile(r"-(\d+)\s+\[\d+\]\s+\S+\s+(\d+)\.(\d+):\s+(\w+):\s+(.*)")
    phases = ("kgsl_issueibcmds", "adreno_cmdbatch_submitted", "adreno_cmdbatch_retired")
    active = found = False
    rows = defaultdict(list)
    for raw in lines:
        require("LOST" not in raw, "trace lost records")
        m = pat.search(raw)
        if not m:
            continue
        tid, sec, frac, event, rest = m.groups()
        if event not in phases and event not in ("kgsl_context_create", "kgsl_context_destroy"):
            continue
        args = dict(re.findall(r"\b(\w+)=([^,\s]+)", rest))
        if args.get("ctx") != str(ctx):
            continue
        if event == "kgsl_context_create":
            active = int(tid) == pid
            if active:
                require(not found, "ambiguous repeated worker/context lifetime")
                found = True
            continue
        if event == "kgsl_context_destroy":
            active = False
            continue
        if not active:
            continue
        require(args.get("result", "0") == "0" and args.get("recovery", "none") == "none",
                "failed submission or recovery")
        key = int(args["ts"])
        require(phases.index(event) == len(rows[key]), f"missing or duplicate event for {key}")
        rows[key].append(int(sec)*10**9 + int(frac[:9].ljust(9, "0")))
    require(found and rows, "missing worker lifetime or no submissions")
    require(min(rows) == 1 and max(rows) == len(rows), "non-contiguous sequence")
    require(all(len(v) == 3 and v[0] <= v[1] <= v[2] for v in rows.values()), "incomplete issue-submit-retire")
    def timeline(events):
        edges = sorted(events)
        first = end = edges[0][0]
        busy = 0
        for issue, _, retire in edges:
            busy += max(0, retire - max(issue, end))
            end = max(end, retire)
        span = end-first
        return dict(span_ms=round(span/1e6, 4), outstanding_ms=round(busy/1e6, 4),
                    no_request_ms=round((span-busy)/1e6, 4), count=len(edges))
    result = dict(pid=pid, ctx=ctx, all_records=timeline(rows.values()))
    if len(rows) > 1:
        result["excluding_first_submission"] = timeline(v for k, v in rows.items() if k != 1)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--ctx", type=int)
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--kgsl", type=Path)
    where.add_argument("--row", type=Path)
    args = parser.parse_args()
    if args.kgsl and (args.pid is None or args.ctx is None):
        parser.error("supply --pid and --ctx for KGSL lifetime")
    if args.ctx is not None and not args.kgsl:
        parser.error("--ctx requires --kgsl")
    start, end = 0, float("inf")
    if args.row:
        window = json.loads(args.row.read_text())
        start, end = window["start_s"], window["end_s"]
        require(0 <= start < end, "invalid time window")
    with host_lines(args.host) as stream:
        result = counters(stream, start, end, args.pid)
    if args.row:
        result["window_s"] = [start, end]
        result["bridge_fps"] = window["frames"]["observed_unique_fps"]
        result["android_all_cpu_pct"] = window["cpu"]["android_pct"]
    if args.kgsl:
        with args.kgsl.open(errors="replace") as stream:
            result["kgsl"] = coverage(stream, args.pid, args.ctx)
    result["limits"] = ("Counters may overlap, snapshots can lag, missing lines are excluded. "
                        "KGSL outstanding spans include queue and retire delays, not pure GPU time. "
                        "Gaps include all other work, not an Android scheduling estimate.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
