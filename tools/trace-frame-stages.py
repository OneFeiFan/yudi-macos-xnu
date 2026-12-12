#!/usr/bin/env python3
"""Report KGSL batch intervals from a yudi combo evidence tar, without extracting it."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict, deque
import json
from math import ceil
from pathlib import Path
import re
from statistics import median
import tarfile

BATCH = re.compile(
    r"-(\d+)\s+\[(\d+)\]\s+\S+\s+(\d+\.\d+): adreno_cmdbatch_(submitted|retired):"
    r" ctx=(\d+).*?\bts=(\d+).*?\bflags=(\S+)"
)


def read_member(archive, suffix):
    files = [m for m in archive if m.isfile() and m.name.endswith(suffix)]
    if len(files) != 1:
        raise ValueError(f"Expected one {suffix}, found {len(files)}")
    with archive.extractfile(files[0]) as stream:
        return stream.read().decode("utf-8", "replace")


def intervals(seconds):
    ms = sorted(t * 1000 for t in seconds)
    if not ms:
        return None
    return {"n": len(ms), "median_ms": round(median(ms), 3),
            "p95_ms": round(ms[ceil(len(ms) * .95) - 1], 3)}


def batches(trace, start, end):
    # Pair before clipping. Both timestamps and context IDs can be reused.
    pending = defaultdict(deque)
    groups = defaultdict(list)
    submitted = retired = 0
    for match in BATCH.finditer(trace):
        tid, cpu, when, event, ctx, ts, flags = match.groups()
        key = (ctx, ts)
        time = float(when)
        if event == "submitted":
            pending[key].append((time, int(tid), int(cpu), flags))
            submitted += 1
            continue
        if not pending[key]:
            raise ValueError(f"Retirement without submit {key}")
        begin, tid, cpu, flags = pending[key].popleft()
        if time < begin:
            raise ValueError(f"Negative batch interval {key}")
        retired += 1
        if start <= begin < end and "CTX_SWITCH" not in flags:
            groups[ctx].append((begin, time, tid, cpu))
    if not submitted or submitted != retired:
        raise ValueError(f"Incomplete trace ({submitted} submits, {retired} retires)")
    if not groups:
        raise ValueError("No workload submits in requested interval")
    if submitted != trace.count("adreno_cmdbatch_submitted:") or retired != trace.count("adreno_cmdbatch_retired:"):
        raise ValueError("Unrecognized KGSL trace format")
    return submitted, groups


def trace_health(percpu):
    cpus = re.findall(r"^.+/per_cpu/cpu\d+$", percpu, re.M)
    loss = {}
    for key in ("overrun", "commit overrun", "dropped events"):
        values = re.findall(rf"^{key}:\s*(\d+)$", percpu, re.M)
        if not cpus or len(values) != len(cpus):
            raise ValueError(f"Incomplete per-CPU {key} statistics")
        loss[key] = sum(map(int, values))
    if any(loss.values()):
        raise ValueError(f"Trace loss {loss}")
    return len(cpus)


def report(archive, start, duration):
    def read(suffix):
        return read_member(archive, suffix)

    if start is None:
        pattern = rf"\[\s*([\d.]+)\].*?darwin console: YD_MET {duration} start running"
        times = re.findall(pattern, read("/host-during.log"))
        if not times:
            raise ValueError("No matching page start. Supply --start in Android uptime seconds")
        start = float(times[-1])
    end = start + duration
    samples = [float(row.split()[0]) for row in read("/usage.log").splitlines()[1:] if row.strip()]
    if not samples or start < samples[0] or end > samples[-1] or end <= start:
        raise ValueError("Interval outside this recording")
    frames = []
    for row in read(".frames.csv").splitlines()[1:]:
        if not row:
            continue
        fields = row.split(",")
        t = int(fields[0]) / 1e9
        if start <= t < end:
            frames.append((t, int(fields[1]), fields[2:]))
    if not frames or any(t <= s or j != i + 1 for (s, i, _), (t, j, _) in zip(frames, frames[1:])):
        raise ValueError("No frames or a gap in frame serials/timestamps")
    trace = read("/kgsl.trace")
    total, groups = batches(trace, start, end)
    pids = {name: int(read(f".{name}.pid")) for name in ("host", "bridge")}
    stats = {}
    for ctx, rows in sorted(groups.items(), key=lambda item: -len(item[1])):
        rows.sort()
        gaps = [b[0] - a[1] for a, b in zip(rows, rows[1:])]
        by_tid = Counter(tid for _, _, tid, _ in rows)
        stats[ctx] = {
            "submit_to_retire": intervals(t - s for s, t, _, _ in rows),
            "retire_to_next_submit": intervals(gaps),
            "overlapping": sum(g < 0 for g in gaps),
            "submits_by_main_tid": {role: by_tid[tid] for role, tid in pids.items()},
            "submit_cpu": dict(Counter(cpu for _, _, _, cpu in rows)),
        }
    # This is temporal proximity only. A CSV record has no KGSL batch ID.
    ctx = max(groups, key=lambda c: stats[c]["submits_by_main_tid"]["bridge"])
    bridge = stats[ctx]["submits_by_main_tid"]["bridge"]
    nearby = None
    if bridge > len(groups[ctx]) / 2:
        times = [r[0] for r in groups[ctx]]
        nearby = intervals(t - times[i-1] for t, _, _ in frames if (i := bisect_right(times, t)))
    return {
        "start": start, "duration": duration, "archive_paired": total,
        "checked_cpus": trace_health(read("/percpu.log")),
        "frames": len(frames), "shared_single_copy": sum(f == ["shared", "1", "0"] for _, _, f in frames),
        "bridge_context": ctx if nearby else None, "nearest_bridge_submit_to_csv": nearby,
        "contexts": stats,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--start", type=float, help="Android uptime in seconds, defaults to last matching YD_MET start")
    parser.add_argument("--seconds", type=int, default=90)
    args = parser.parse_args()
    try:
        with tarfile.open(args.archive, "r:*") as source:
            print(json.dumps(report(source, args.start, args.seconds), indent=2))
    except (OSError, tarfile.TarError, ValueError) as exc:
        parser.error(str(exc))
