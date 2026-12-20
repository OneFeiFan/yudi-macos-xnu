#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare native grid results. Relate sampled M2V GPU work to the public waits."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median

CASES = [(name, batch) for name in ("loop1", "loop64", "cond32") for batch in (1, 4)]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def metrics(log):
    rows = {}
    for line in log.splitlines():
        m = re.search(r'\bRESULT (\w+) batch=(\d+) (.*)', line)
        if not m:
            continue
        key = (m[1], int(m[2]))
        record = {k: float(v) for k, v in re.findall(r"(\w+)=([\d.]+)", m[3])}
        require(key not in rows and record["n"] % key[1] == 0 and record["ms"] >= 5000,
                "incomplete or duplicate result")
        require(abs(1000 * record["n"] / record["ms"] - record["fps"]) < .02, "frame count")
        timestamp = re.match(r'^\[\s*(\d+\.\d+)\]', line)
        if timestamp:
            record["end_s"] = float(timestamp[1])
        rows[key] = record
    require(list(rows) == CASES and "FAIL" not in log, "invalid workload")
    pixels = [tuple(map(int,m)) for m in re.findall(r'CHECK slot=(\d+) coverage=(\d+) lit=(\d+)', log)]
    require(len(pixels) == 12 and all(i == j % 4 and 256000 < area < 614400 and 100 < lit <= area
                                      for j, (i, area, lit) in enumerate(pixels)), "pixel check")
    return rows, pixels


def trace(path, pid):
    prefix = f"pid={pid} "
    gpu, host, clocks = {}, {}, []
    events = defaultdict(dict)
    for line in path.open(errors='replace'):
        if prefix not in line or line.count("m2v_") != 1:
            continue
        kind, _, fields = line.partition(" ")
        if not fields.startswith(prefix):
            continue
        r = {k: int(v) for k, v in re.findall(r'\b(\w+)=(\d+)(?=\s|$)', fields)}
        if kind == 'm2v_gpu' and "RGBA8Unorm,Clear,Store" in fields and r["valid"] == r["encoders"]:
            gpu[r["cb"]] = r
        elif kind == 'm2v_xt10host' and r.get("ok") == 1:
            host[r["uid"]] = r
        elif kind == 'm2v_xt10base':
            clocks.append((r["tick"],r["now"],r["freq"]))
        elif kind == 'm2v_xt10':
            events[r["serial"]][r["event"]] = r
    require(clocks, "missing host clock anchor")
    tick, now, freq = clocks[0]
    require(max(abs((t-tick)*1e6/freq-(us-now)) for t,us,hz in clocks) < 200,
            "clock alignment exceeds 200 us")
    def us(t):
        return (t-tick)*1e6/freq + now
    # A single submitter waits for each batch. Require a unique enclosing
    # commit/notice interval for that handle as well as the host's GPU UID.
    samples = []
    for uid, g in gpu.items():
        if uid not in host:
            continue
        h = host[uid]
        match = [r for r in events.values() if {1,3,5} <= r.keys() and r[1]["cb"] == h["cb"]
                 and us(r[1]["start"]) <= h["begin"] <= us(r[3]["start"])]
        if len(match) != 1:
            continue
        r = match[0]
        submit = g["submit_ns"]/1000
        complete = g["mono_ns"]/1000
        start, end = us(r[5]["start"]), us(r[5]["end"])
        if not start < submit < complete <= end:
            continue
        samples.append(dict(time_s=submit/1e6, batch=g["encoders"], wait_ms=(end-start)/1e3,
                            before_host_commit_ms=(h["begin"]-start)/1e3,
                            before_vk_submit_ms=(submit-start)/1e3,
                            submit_to_completion_ms=(complete-submit)/1e3,
                            gpu_ms=g["gpu_ns"]/1e6, after_completion_ms=(end-complete)/1e3))
    return samples


def summarize(egl, metal, host=None):
    require("GLMARK done" in egl and re.search(r"\bDONE\s*$", metal, re.M), "missing completion marker")
    a, ap = metrics(egl)
    b, bp = metrics(metal)
    differences = [max(abs(x[i]-y[i]) for x,y in zip(ap,bp)) for i in (1,2)]
    require(differences[0] < 512 and differences[1] < 4096, "different grid or shader coverage")
    summary = {"max_coverage_delta":differences[0], "max_lit_delta":differences[1], "cases":[]}
    if host:
        pids = re.findall(r'^gpu_pid=(\d+)', metal, re.M)
        require(len(pids)==1, "capture a unique host worker PID")
        samples = trace(host,int(pids[0]))
    for key in CASES:
        case = dict(scene=key[0],batch=key[1],egl=a[key],metal=b[key])
        if host:
            end = b[key]["end_s"]
            begin = end - b[key]["ms"]/1000
            selected = [r for r in samples if r["batch"]==key[1] and begin+.05 < r["time_s"] < end-.05]
            case["gpu_samples"] = len(selected)
            if selected:
                case["median_batch"] = {k:round(median(s[k] for s in selected),3)
                                        for k in selected[0] if k.endswith("_ms")}
        summary["cases"].append(case)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('egl', type=Path)
    parser.add_argument('metal', type=Path)
    parser.add_argument('--host', type=Path, help="B13 host.log, requires timestamps and gpu_pid in Metal log")
    opts = parser.parse_args()
    print(json.dumps(summarize(opts.egl.read_text(),opts.metal.read_text(),opts.host), indent=2))
